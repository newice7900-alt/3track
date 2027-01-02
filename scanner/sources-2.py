"""3Track v3.3 데이터 소스.

- 코인: 바이비트 선물 공개 API(키 불필요) → 막히면(지역 차단·오류) OKX SWAP 공개 API로 자동 대체
  · 종목 목록(tickers)으로 $5M+ 유동성 유니버스를 동적으로 발굴한다
- 국장: Yahoo Finance 차트 API(일봉 6개월) + Naver 모바일 시세 랭킹(시총 상위·급등 상위, 동적 발굴용)
- 미장: Yahoo Finance 차트 API + Yahoo predefined screeners(동적 발굴용)

모든 요청은 재시도 + 간격 조절(pacing)을 거치고, 선택적으로 짧은 디스크 캐시를 쓴다.
무료 Yahoo 시세는 최대 약 15분 지연될 수 있고, 외인·기관 수급·블록딜 뉴스는 무료 API에 없다.
"""
from __future__ import annotations

import concurrent.futures as _cf
import hashlib
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover
    ZoneInfo = None

UA_BROWSER = "Mozilla/5.0"
UA_APP = "3TrackScout/3.3 (personal market scanner)"


class FetchError(Exception):
    pass


def _f(x):
    try:
        v = float(x)
        return v if v == v else None  # NaN 방지
    except Exception:
        return None


# ─────────────────────────── HTTP・캐시 ───────────────────────────

_last_yahoo_call = [0.0]
_yahoo_lock = threading.Lock()
YAHOO_MIN_INTERVAL = 0.35  # 요청 간 최소 간격(초) — 차단 방지

_last_okx_call = [0.0]
_okx_lock = threading.Lock()
OKX_MIN_INTERVAL = 0.06  # OKX 공개 candles 한도(40회/2초) 아래로 유지


def _pacer(state, lock, interval):
    with lock:
        wait = interval - (time.time() - state[0])
        if wait > 0:
            time.sleep(wait)
        state[0] = time.time()


def _pace_yahoo():
    _pacer(_last_yahoo_call, _yahoo_lock, YAHOO_MIN_INTERVAL)


def _pace_okx():
    _pacer(_last_okx_call, _okx_lock, OKX_MIN_INTERVAL)


def _http_json(url, headers=None, timeout=15, retries=2, backoff=1.2):
    last = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(
                url,
                headers=headers or {"Accept": "application/json", "User-Agent": UA_APP},
            )
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read(4_000_000)
            return json.loads(raw)
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read(200).decode("utf-8", "replace")
            except Exception:
                pass
            last = (f"HTTP {e.code} " + " ".join(body.split())[:120]).strip()
        except Exception as e:  # noqa: BLE001
            last = str(e)
        if attempt < retries:
            time.sleep(backoff * (attempt + 1))
    raise FetchError(last or "unknown error")


class Cache:
    """아주 가벼운 TTL 캐시(메모리 + 선택적 디스크). Actions 새 러너에서는 그냥 지나간다."""

    def __init__(self, directory=None, ttl=240):
        self.dir = Path(directory) if directory else None
        self.ttl = float(ttl)
        self.mem = {}

    def _path(self, key):
        h = hashlib.sha1(key.encode("utf-8")).hexdigest()[:20]
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in key)[:32]
        return self.dir / f"{safe}_{h}.json"

    def get(self, key):
        now = time.time()
        hit = self.mem.get(key)
        if hit and now - hit[0] < self.ttl:
            return hit[1]
        if self.dir:
            p = self._path(key)
            try:
                if p.exists() and now - p.stat().st_mtime < self.ttl:
                    data = json.loads(p.read_text(encoding="utf-8"))
                    self.mem[key] = (now, data)
                    return data
            except Exception:
                pass
        return None

    def put(self, key, value):
        self.mem[key] = (time.time(), value)
        if self.dir:
            try:
                self.dir.mkdir(parents=True, exist_ok=True)
                p = self._path(key)
                tmp = p.with_suffix(".tmp")
                tmp.write_text(json.dumps(value), encoding="utf-8")
                os.replace(tmp, p)
            except Exception:
                pass


# ─────────────────────────── 코인: 바이비트 ───────────────────────────

BYBIT_BASE = "https://api.bybit.com"


def _bybit_kline(symbol, interval, limit):
    url = (
        f"{BYBIT_BASE}/v5/market/kline?category=linear&symbol={urllib.parse.quote(symbol)}"
        f"&interval={interval}&limit={limit}"
    )
    d = _http_json(url, headers={"Accept": "application/json", "User-Agent": UA_APP}, timeout=15, retries=2)
    if d.get("retCode") != 0:
        raise FetchError(f"bybit kline {symbol}: {d.get('retMsg')}")
    rows = (d.get("result") or {}).get("list") or []
    bars = []
    for r in reversed(rows):  # 바이비트는 최신봉부터 준다 → 시간순으로 뒤집기
        ts = int(r[0])
        bars.append(
            {
                "ts": ts,
                "date": datetime.fromtimestamp(ts / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d"),
                "open": float(r[1]),
                "high": float(r[2]),
                "low": float(r[3]),
                "close": float(r[4]),
                "volume": float(r[5]),
                "turnover": _f(r[6]) if len(r) > 6 else None,
                "confirm": "0",  # 바이비트는 완료 여부 필드를 주지 않음 → 마지막 봉은 형성 중으로 본다
            }
        )
    return bars


def fetch_bybit_tickers(log=None):
    """바이비트 선물(linear) 전체 tickers → USDT 무기한 선물 목록(정규화). 실패하면 FetchError."""
    url = f"{BYBIT_BASE}/v5/market/tickers?category=linear"
    d = _http_json(url, headers={"Accept": "application/json", "User-Agent": UA_APP}, timeout=15, retries=1)
    if d.get("retCode") != 0:
        raise FetchError(f"bybit tickers: {d.get('retMsg')}")
    rows = (d.get("result") or {}).get("list") or []
    out = []
    for tk in rows:
        sym = str(tk.get("symbol") or "")
        # USDT 무기한 선물만 (USDC 페어·만기 선물 'BTC-27MAR26' 제외)
        if not sym.endswith("USDT") or "-" in sym:
            continue
        pct = _f(tk.get("price24hPcnt"))
        out.append(
            {
                "symbol": sym,
                "name": sym[: -len("USDT")],
                "price": _f(tk.get("lastPrice")),
                "turnover24h": _f(tk.get("turnover24h")) or 0.0,
                "change24h_pct": (pct * 100.0) if pct is not None else None,
                "funding_rate": _f(tk.get("fundingRate")),
                "source": "bybit",
                "inst": sym,
            }
        )
    if not out:
        raise FetchError("bybit tickers: 빈 응답")
    return out


def fetch_bybit_crypto(entries, log, tmap=None, workers=4):
    """바이비트 선물(linear) 공개 API로 코인 스냅샷을 만든다. 실패하면 FetchError.

    tmap: symbol → ticker dict (discovery가 이미 받아 둔 tickers). 없으면 새로 받는다.
    """
    if tmap is None:
        tmap = {t["symbol"]: t for t in fetch_bybit_tickers(log)}
    out, missing = {}, []

    def one(e):
        sym = e["symbol"]
        tk = tmap.get(sym)
        if not tk:
            return sym, None, "missing"
        try:
            daily = _bybit_kline(sym, "D", 200)
            k4 = _bybit_kline(sym, "240", 100)
            k1 = _bybit_kline(sym, "60", 100)
        except FetchError as ex:
            return sym, None, f"바이비트 {sym} 조회 실패: {ex}"
        price = tk.get("price") or (daily[-1]["close"] if daily else None)
        if not price:
            return sym, None, None
        return sym, {
            "symbol": sym,
            "price": price,
            "daily": daily,
            "k4": k4,
            "k1": k1,
            "funding_rate": tk.get("funding_rate"),
            "turnover24h": tk.get("turnover24h"),
            "change24h_pct": tk.get("change24h_pct"),
            "source": "bybit",
        }, None

    with _cf.ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        for sym, snap, err in ex.map(one, entries):
            if snap:
                out[sym] = snap
            elif err == "missing":
                missing.append(sym)
            elif err:
                log.append(err)
    if missing:
        log.append("바이비트 선물 목록에 없는 종목: " + ", ".join(missing))
    if not out:
        raise FetchError("바이비트: 조회된 코인이 없음")
    return out


# ─────────────────────────── 코인: OKX 대체 ───────────────────────────

OKX_BASE = "https://www.okx.com"


def okx_inst_id(symbol):
    s = (symbol or "").upper()
    if "-" in s:
        return s
    for q in ("USDT", "USDC", "USD"):
        if s.endswith(q):
            return s[: -len(q)] + "-" + q
    return s


def okx_swap_inst_id(symbol):
    """'BTCUSDT' → 'BTC-USDT-SWAP'."""
    s = (symbol or "").upper()
    if s.endswith("-SWAP"):
        return s
    if "-" in s:
        return s + "-SWAP"
    for q in ("USDT", "USDC", "USD"):
        if s.endswith(q):
            return s[: -len(q)] + "-" + q + "-SWAP"
    return s + "-USDT-SWAP"


def _okx_funding_rate(inst_id):
    _pace_okx()
    url = f"{OKX_BASE}/api/v5/public/funding-rate?instId={urllib.parse.quote(inst_id)}"
    try:
        d = _http_json(url, headers={"Accept": "application/json", "User-Agent": UA_APP}, timeout=10, retries=1)
        if str(d.get("code")) == "0" and (d.get("data") or []):
            return _f(d["data"][0].get("fundingRate"))
    except Exception:
        pass
    return None

def _okx_candles(inst_id, bar, limit):
    _pace_okx()
    url = (
        f"{OKX_BASE}/api/v5/market/candles?instId={urllib.parse.quote(inst_id)}"
        f"&bar={bar}&limit={limit}"
    )
    d = _http_json(url, headers={"Accept": "application/json", "User-Agent": UA_APP}, timeout=15, retries=2)
    if str(d.get("code")) != "0":
        raise FetchError(f"okx candles {inst_id}: {d.get('msg')}")
    rows = d.get("data") or []
    bars = []
    for r in reversed(rows):  # OKX도 최신봉부터 준다
        ts = int(r[0])
        bars.append(
            {
                "ts": ts,
                "date": datetime.fromtimestamp(ts / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d"),
                "open": float(r[1]),
                "high": float(r[2]),
                "low": float(r[3]),
                "close": float(r[4]),
                "volume": float(r[5]),
                "turnover": _f(r[7]) if len(r) > 7 else None,
                "confirm": str(r[8]) if len(r) > 8 else "0",
            }
        )
    return bars


def fetch_okx_swap_tickers(log=None):
    """OKX SWAP 전체 tickers → USDT 무기한 선물 목록(정규화). 실패하면 FetchError."""
    url = f"{OKX_BASE}/api/v5/market/tickers?instType=SWAP"
    d = _http_json(url, headers={"Accept": "application/json", "User-Agent": UA_APP}, timeout=15, retries=1)
    if str(d.get("code")) != "0":
        raise FetchError(f"okx tickers: {d.get('msg')}")
    out = []
    for tk in d.get("data") or []:
        inst = str(tk.get("instId") or "")
        if not inst.endswith("-USDT-SWAP"):
            continue
        base = inst[: -len("-USDT-SWAP")]
        last = _f(tk.get("last")) or 0.0
        vol_ccy = _f(tk.get("volCcy24h")) or 0.0  # 기초자산 수량
        open24 = _f(tk.get("open24h"))
        symbol = base.replace("-", "") + "USDT"
        out.append(
            {
                "symbol": symbol,
                "name": base,
                "price": last,
                "turnover24h": vol_ccy * last if last else 0.0,
                "change24h_pct": ((last / open24 - 1.0) * 100.0) if open24 else None,
                "funding_rate": None,  # OKX tickers에는 펀딩비 없음(종목별 별도 API)
                "source": "okx",
                "inst": inst,
            }
        )
    if not out:
        raise FetchError("okx tickers: 빈 응답")
    return out


def fetch_okx_crypto(entries, log, tmap=None, workers=4):
    """OKX SWAP(무기한 선물) 공개 API로 코인 스냅샷을 만든다(바이비트가 지역 차단 등으로 막힐 때 대체).

    tmap: instId → ticker dict. 없으면 SWAP tickers를 새로 받는다.
    """
    if tmap is None:
        tmap = {t["inst"]: t for t in fetch_okx_swap_tickers(log)}
    out, missing = {}, []

    def one(e):
        sym = e["symbol"]
        inst = e.get("okx") or okx_swap_inst_id(sym)
        tk = tmap.get(inst)
        if not tk:
            return sym, None, "missing:" + inst
        try:
            daily = _okx_candles(inst, "1D", 200)
            k4 = _okx_candles(inst, "4H", 100)
            k1 = _okx_candles(inst, "1H", 100)
        except FetchError as ex:
            return sym, None, f"OKX {inst} 조회 실패: {ex}"
        fr = _okx_funding_rate(inst)
        price = tk.get("price") or (daily[-1]["close"] if daily else None)
        if not price:
            return sym, None, None
        return sym, {
            "symbol": sym,
            "price": price,
            "daily": daily,
            "k4": k4,
            "k1": k1,
            "funding_rate": fr,
            "turnover24h": tk.get("turnover24h"),
            "change24h_pct": tk.get("change24h_pct"),
            "source": "okx",
        }, None

    with _cf.ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        for sym, snap, err in ex.map(one, entries):
            if snap:
                out[sym] = snap
            elif err == "missing" or (err and err.startswith("missing:")):
                missing.append(err.split(":", 1)[1] if ":" in (err or "") else sym)
            elif err:
                log.append(err)
    if missing:
        log.append("OKX SWAP 목록에 없는 종목: " + ", ".join(missing))
    if not out:
        raise FetchError("OKX: 조회된 코인이 없음")
    return out


# ─────────────────────────── 주식: Yahoo Finance ───────────────────────────

def _exchange_tz(tzname, gmtoffset):
    if tzname and ZoneInfo is not None:
        try:
            return ZoneInfo(tzname)
        except Exception:
            pass
    try:
        return timezone(timedelta(seconds=int(gmtoffset or 0)))
    except Exception:
        return timezone.utc


def _yahoo_raw(symbol, cache, ttl):
    key = "yahoo:" + symbol
    if cache:
        hit = cache.get(key)
        if hit is not None:
            return hit
    q = urllib.parse.quote(symbol, safe="")
    errs = []
    for host in ("query1.finance.yahoo.com", "query2.finance.yahoo.com"):
        for attempt in range(2):
            _pace_yahoo()
            try:
                url = f"https://{host}/v8/finance/chart/{q}?interval=1d&range=6mo&includePrePost=false"
                d = _http_json(
                    url,
                    headers={"Accept": "application/json", "Accept-Encoding": "identity", "User-Agent": UA_BROWSER},
                    timeout=15,
                    retries=0,
                )
                res = (d.get("chart") or {}).get("result")
                if not res:
                    raise FetchError(str((d.get("chart") or {}).get("error") or "빈 응답"))
                raw = res[0]
                if cache:
                    cache.put(key, raw)
                return raw
            except Exception as e:  # noqa: BLE001
                errs.append(f"{host}: {e}")
                time.sleep(0.8 * (attempt + 1))
    raise FetchError(f"Yahoo {symbol}: {errs[-1] if errs else '실패'}")


def fetch_yahoo_stock(entry, cache=None, cache_ttl=240):
    """Yahoo 일봉 6개월 → 완료봉/형성 중 봉 분리 + 휴장·장 상태 판정."""
    symbol = entry["symbol"]
    raw = _yahoo_raw(symbol, cache, cache_ttl)
    meta = raw.get("meta") or {}
    ts_list = raw.get("timestamp") or []
    quote = ((raw.get("indicators") or {}).get("quote") or [{}])[0]
    tz = _exchange_tz(meta.get("exchangeTimezoneName"), meta.get("gmtoffset"))
    now = datetime.now(timezone.utc)
    now_local = now.astimezone(tz)
    today = now_local.strftime("%Y-%m-%d")

    bars = []
    for i, t in enumerate(ts_list):
        try:
            o, h, l, c = quote["open"][i], quote["high"][i], quote["low"][i], quote["close"][i]
            v = quote["volume"][i]
        except Exception:
            continue
        if None in (o, h, l, c) or o is None or c is None or o <= 0 or c <= 0:
            continue
        bars.append(
            {
                "ts": int(t),
                "date": datetime.fromtimestamp(int(t), tz=timezone.utc).astimezone(tz).strftime("%Y-%m-%d"),
                "open": float(o),
                "high": float(h),
                "low": float(l),
                "close": float(c),
                "volume": float(v) if v is not None else 0.0,
                "confirm": "1",
            }
        )
    if len(bars) < 25:
        raise FetchError(f"Yahoo {symbol}: 일봉이 부족합니다({len(bars)}봉)")

    ctp = meta.get("currentTradingPeriod") or {}
    reg = ctp.get("regular") or {}
    pre = ctp.get("pre") or {}
    post = ctp.get("post") or {}
    now_ts = now.timestamp()
    reg_start, reg_end = reg.get("start"), reg.get("end")
    pre_start = pre.get("start")
    post_end = post.get("end")

    last_date = bars[-1]["date"]
    forming_flag = bool(reg_end) and last_date == today and now_ts < reg_end
    if forming_flag:
        completed, forming = bars[:-1], dict(bars[-1])
    else:
        completed, forming = bars, None

    price = _f(meta.get("regularMarketPrice")) or bars[-1]["close"]
    if forming is not None:
        forming["high"] = max(forming["high"], price)
        forming["low"] = min(forming["low"], price)
        forming["close"] = price

    # 장 상태: open / pre / preopen / after / closed / weekend / holiday
    if forming_flag:
        if reg_start and reg_end and reg_start <= now_ts <= reg_end:
            status = "open"
        elif pre_start and reg_start and pre_start <= now_ts < reg_start:
            status = "pre"
        else:
            status = "open"
    elif last_date == today:
        status = "closed"
    elif now_local.weekday() >= 5:
        status = "weekend"
    elif pre_start and reg_start and pre_start <= now_ts < reg_start:
        status = "pre"
    elif reg_start and now_ts < reg_start:
        status = "preopen"
    elif post_end and reg_end and reg_end < now_ts <= post_end:
        status = "after"
    else:
        status = "holiday"

    series = completed + ([forming] if forming else [])
    prev_close = series[-2]["close"] if len(series) >= 2 else None
    change_pct = ((price / prev_close - 1.0) * 100.0) if prev_close else None

    return {
        "symbol": symbol,
        "price": price,
        "completed": completed,
        "forming": forming,
        "change_pct": change_pct,
        "status": status,
        "asof": last_date,
        "today": today,
        "currency": meta.get("currency"),
        "name_hint": meta.get("shortName") or meta.get("longName"),
    }


def fetch_yahoo_screener(scr_id, log=None, count=100, timeout=20):
    """Yahoo predefined screener(most_actives·day_gainers 등)의 quotes 목록. 실패하면 FetchError."""
    errs = []
    for host in ("query1.finance.yahoo.com", "query2.finance.yahoo.com"):
        _pace_yahoo()
        try:
            url = (
                f"https://{host}/v1/finance/screener/predefined/saved"
                f"?scrIds={urllib.parse.quote(scr_id)}&count={int(count)}"
            )
            d = _http_json(
                url,
                headers={"Accept": "application/json", "Accept-Encoding": "identity", "User-Agent": UA_BROWSER},
                timeout=timeout,
                retries=0,
            )
            res = (d.get("finance") or {}).get("result") or []
            if res and res[0].get("quotes") is not None:
                return res[0]["quotes"]
            errs.append(f"{host}: 빈 응답")
        except Exception as e:  # noqa: BLE001
            errs.append(f"{host}: {e}")
    raise FetchError(f"Yahoo screener {scr_id}: {errs[-1] if errs else '실패'}")


# ─────────────────────────── 국장: Naver 모바일 랭킹(동적 발굴) ───────────────────────────

NAVER_BASE = "https://m.stock.naver.com"
NAVER_MARKETS = {"KOSPI": "KS", "KOSDAQ": "KQ"}


def fetch_naver_rank(kind, market, page=1, page_size=30, timeout=15):
    """Naver 모바일 시세 랭킹(kind: marketValue·up·down / market: KOSPI·KOSDAQ). 실패하면 FetchError."""
    url = f"{NAVER_BASE}/api/stocks/{kind}/{market}?page={int(page)}&pageSize={int(page_size)}"
    d = _http_json(
        url,
        headers={"Accept": "application/json", "User-Agent": UA_BROWSER},
        timeout=timeout,
        retries=1,
    )
    rows = d.get("stocks") if isinstance(d, dict) else None
    if rows is None:
        raise FetchError(f"naver {kind}/{market}: 빈 응답")
    return rows
