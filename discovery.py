"""3Track v3.3 시장 동적 발굴(Discovery).

고정 관심종목만 보던 v3.2를 전 시장 동적 스크리닝으로 넓힌다.

- 코인 : 바이비트 선물 tickers(전체) → 막히면 OKX SWAP tickers(전체)에서
         24시간 거래대금 $5M 이상 USDT 무기한 선물을 전부 발굴(관심종목은 거래대금과 무관하게 항상 포함)
- 미장 : Yahoo Finance predefined screeners 5종(most_actives·day_gainers·day_losers·
         small_cap_gainers·undervalued_growth_stocks) + config/watchlist.json + 코어 시드(config/us_core_seed.json)
         → 일봉 6개월 차트로 20일 평균 달러 거래대금 $100M 이상(또는 최근 1일 $100M 이상)만 통과
- 국장 : config/krx_universe.json (138+ — KOSPI+KOSDAQ 252종, 18개 섹터)
         + Naver 모바일 시세 랭킹(시총 상위·급등 상위, 양 시장) 동적 추가(막히면 정적 풀만으로 자동 폴백)
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import sources
from sources import FetchError, _f

DEFAULT_CRYPTO_MIN_TURNOVER = 5_000_000.0
DEFAULT_US_MIN_DOLLAR_VOL = 100_000_000.0
DEFAULT_SCREENERS = [
    "most_actives",
    "day_gainers",
    "day_losers",
    "small_cap_gainers",
    "undervalued_growth_stocks",
]
NAVER_DYNAMIC_KINDS = ("marketValue", "up")

_ETF_NAME_RE = re.compile(
    r"(KODEX|TIGER|ACE |RISE|PLUS |HANARO|KBSTAR|SOL |TIMEFOLIO|히어로즈|마이티|ETN|레버리지|인버스|커버드콜|합성)"
)
_PREF_NAME_RE = re.compile(r"(우B?C?|2우B|3우B|우\(전환\))$|우$")
# 미장 스크리너에 섞이는 when-issued·워런트·유닛 티커 제외 (예: KBR-WI)
_US_SKIP_RE = re.compile(r"-(WI|WS|WT|W|U|R)$")


# ─────────────────────────── 코인 ───────────────────────────

def discover_crypto(min_turnover=DEFAULT_CRYPTO_MIN_TURNOVER, log=None):
    """전체 선물 tickers에서 24h 거래대금 >= min_turnover USDT 무기한 선물을 발굴한다.

    반환: {"source": "bybit"|"okx"|None, "items": [정규화 ticker…], "total_tickers": int, "above": int}
    """
    log = log if log is not None else []
    out = {"source": None, "items": [], "total_tickers": 0, "above": 0, "min_turnover_usd": float(min_turnover)}
    source = None
    tickers = None
    try:
        tickers = sources.fetch_bybit_tickers(log)
        source = "bybit"
    except FetchError as ex:
        log.append(f"바이비트 선물 API 사용 불가({ex}) → OKX SWAP으로 대체합니다")
        try:
            tickers = sources.fetch_okx_swap_tickers(log)
            source = "okx"
        except FetchError as ex2:
            log.append(f"OKX SWAP tickers도 실패: {ex2}")
            return out
    out["source"] = source
    out["total_tickers"] = len(tickers or [])
    eligible = [t for t in (tickers or []) if (t.get("turnover24h") or 0.0) >= float(min_turnover)]
    eligible.sort(key=lambda t: t.get("turnover24h") or 0.0, reverse=True)
    out["above"] = len(eligible)
    out["items"] = eligible
    return out


def pick_crypto_fast_set(items, watch_symbols, top_n):
    """fast 모드용: 관심종목 + (상위 거래대금·변동성) 상위 top_n 종목.

    top_n <= 0 이면 items(=$5M+ 전체)를 그대로 쓴다.
    """
    watch = set(watch_symbols or [])
    if not top_n or int(top_n) <= 0:
        return list(items)
    n = int(top_n)
    by_turn = sorted(items, key=lambda t: t.get("turnover24h") or 0.0, reverse=True)[: max(1, n // 2)]
    by_move = sorted(
        items, key=lambda t: abs(t.get("change24h_pct") or 0.0), reverse=True
    )[: max(1, n // 2 + n % 2)]
    picked, seen = [], set()
    for t in by_turn + by_move + [t for t in items if t["symbol"] in watch]:
        if t["symbol"] in seen:
            continue
        seen.add(t["symbol"])
        picked.append(t)
    return picked


# ─────────────────────────── 미장 ───────────────────────────

def _quote_liq_estimate(q, min_dv):
    """스크리너 quote만으로 '확실히 유동성 미달'인지 추정 → (est_dollar_vol, definitely_below)."""
    if not isinstance(q, dict):
        return None, False
    price = _f(q.get("regularMarketPrice"))
    vols = [
        _f(q.get("averageDailyVolume10Day")),
        _f(q.get("regularMarketVolume")),
        _f(q.get("averageDailyVolume3Month")),
    ]
    vols = [v for v in vols if v and v > 0]
    if not price or price <= 0 or not vols:
        return None, False
    est = price * max(vols)
    return est, est < min_dv


def discover_us(cache, settings, watchlist_entries, seed_path, log=None):
    """Yahoo predefined screeners + 코어 시드 + 관심종목을 합쳐 미장 후보 풀을 만든다.

    반환:
      {"items": [{"symbol","name","sources":[…],"quote":q|None,"est_dollar_vol":…,"prefilter_excluded":bool}],
       "screeners_ok": [...], "screeners_failed": {id: err}, "screener_symbols": n,
       "seed_count": n, "watchlist_count": n, "prefilter_excluded": n}
    """
    log = log if log is not None else []
    min_dv = float(settings.get("us_min_dollar_vol_usd", DEFAULT_US_MIN_DOLLAR_VOL))
    screener_ids = settings.get("us_screener_ids") or DEFAULT_SCREENERS
    items = {}
    ok, failed = [], {}
    screener_symbols = 0

    def ensure(sym, name=None):
        it = items.get(sym)
        if it is None:
            it = {"symbol": sym, "name": name or sym, "sources": [], "quote": None, "est_dollar_vol": None, "prefilter_excluded": False}
            items[sym] = it
        elif name and (not it.get("name") or it["name"] == sym):
            it["name"] = name
        return it

    for sid in screener_ids:
        try:
            quotes = sources.fetch_yahoo_screener(sid, log, count=100)
        except FetchError as ex:
            failed[sid] = str(ex)
            log.append(f"Yahoo 스크리너 '{sid}' 실패: {ex}")
            continue
        ok.append(sid)
        for q in quotes or []:
            sym = str(q.get("symbol") or "").strip().upper()
            if not sym or _US_SKIP_RE.search(sym):
                continue
            qt = q.get("quoteType")
            if qt not in (None, "EQUITY"):
                continue
            name = q.get("displayName") or q.get("shortName") or q.get("longName") or sym
            it = ensure(sym, name)
            tok = f"screener:{sid}"
            if tok not in it["sources"]:
                it["sources"].append(tok)
            if it.get("quote") is None:
                it["quote"] = q
            screener_symbols += 1

    seed_count = 0
    try:
        seed = json.loads(Path(seed_path).read_text(encoding="utf-8"))
        for group in (seed.get("groups") or {}).values():
            for sym in group or []:
                sym = str(sym).strip().upper()
                if not sym:
                    continue
                it = ensure(sym, sym)
                if "seed" not in it["sources"]:
                    it["sources"].append("seed")
                seed_count += 1
    except Exception as e:  # noqa: BLE001
        log.append(f"미장 코어 시드 파일을 읽지 못했습니다: {e}")

    watch_count = 0
    for e in watchlist_entries or []:
        sym = e["symbol"]
        it = ensure(sym, e.get("name") or sym)
        if "watchlist" not in it["sources"]:
            it["sources"].append("watchlist")
        watch_count += 1

    prefiltered = 0
    for it in items.values():
        srcs = it["sources"]
        # 관심종목·시드는 quote 정보가 없거나 신뢰도가 낮아 사전 제외하지 않고 차트로 정확히 판정
        if "watchlist" in srcs or "seed" in srcs:
            continue
        est, below = _quote_liq_estimate(it.get("quote"), min_dv)
        it["est_dollar_vol"] = est
        if below:
            it["prefilter_excluded"] = True
            prefiltered += 1

    # quote는 결과에 싣지 않는다 (latest.json 절약)
    out_items = []
    for it in items.values():
        out_items.append(
            {
                "symbol": it["symbol"],
                "name": it["name"],
                "sources": it["sources"],
                "est_dollar_vol": it["est_dollar_vol"],
                "prefilter_excluded": it["prefilter_excluded"],
            }
        )
    out_items.sort(key=lambda x: x["symbol"])
    return {
        "items": out_items,
        "screeners_ok": ok,
        "screeners_failed": failed,
        "screener_symbols": screener_symbols,
        "seed_count": seed_count,
        "watchlist_count": watch_count,
        "prefilter_excluded": prefiltered,
        "min_dollar_vol_usd": min_dv,
    }


def dollar_volume_stats(snap, lookback=20):
    """완료 일봉에서 (20일 평균 달러 거래대금, 최근 1일 달러 거래대금) 계산."""
    bars = snap.get("completed") or []
    if not bars:
        return None, None
    window = bars[-int(lookback):]
    dv20 = sum(b["close"] * b["volume"] for b in window) / float(len(window))
    last = bars[-1]["close"] * bars[-1]["volume"]
    return dv20, last


def liquid_ok(snap, min_dv):
    """20일 평균 달러 거래대금 >= min_dv 또는 최근 1일 >= min_dv 인지."""
    dv20, last = dollar_volume_stats(snap)
    if dv20 is None:
        return False, None, None
    return (dv20 >= float(min_dv) or last >= float(min_dv)), dv20, last


# ─────────────────────────── 국장 ───────────────────────────

def _naver_to_krx(row):
    """Naver 랭킹 1행 → {symbol, name} 또는 None."""
    code = str(row.get("itemCode") or "").strip()
    name = str(row.get("stockName") or "").strip()
    if not re.fullmatch(r"\d{6}", code) or not name:
        return None
    if code[-1] != "0":  # 우선주 등(코드 끝 5·7·9) 제외
        return None
    if _PREF_NAME_RE.search(name) or _ETF_NAME_RE.search(name):
        return None
    if (row.get("stockEndType") or "stock") != "stock":
        return None
    ext = ((row.get("stockExchangeType") or {}).get("code") or "").upper()
    if ext not in ("KS", "KQ"):
        ext = "KS" if str(row.get("sosok")) == "0" else "KQ"
    return {"symbol": f"{code}.{ext}", "name": name}


def discover_krx(universe_path, watchlist_entries, settings, log=None):
    """정적 유니버스(config/krx_universe.json) + Naver 동적 랭킹을 합친 국장 후보 풀."""
    log = log if log is not None else []
    items = {}
    static_count = 0

    def ensure(sym, name=None, sector=None):
        it = items.get(sym)
        if it is None:
            it = {"symbol": sym, "name": name or sym, "sector": sector or "", "sources": []}
            items[sym] = it
        else:
            if name and (not it.get("name") or it["name"] == sym):
                it["name"] = name
            if sector and not it.get("sector"):
                it["sector"] = sector
        return it

    try:
        raw = json.loads(Path(universe_path).read_text(encoding="utf-8"))
        for sector, rows in (raw.get("sectors") or {}).items():
            for r in rows or []:
                sym = str(r.get("symbol") or "").strip().upper()
                if not sym:
                    continue
                it = ensure(sym, r.get("name") or sym, sector)
                if "krx_universe" not in it["sources"]:
                    it["sources"].append("krx_universe")
                static_count += 1
    except Exception as e:  # noqa: BLE001
        log.append(f"국장 유니버스 파일을 읽지 못했습니다: {e}")

    for e in watchlist_entries or []:
        it = ensure(e["symbol"], e.get("name") or e["symbol"])
        if "watchlist" not in it["sources"]:
            it["sources"].append("watchlist")

    naver_ok = False
    naver_error = None
    naver_added = 0
    naver_fetched = 0
    if settings.get("naver_krx_dynamic", True):
        n_mv = int(settings.get("naver_marketvalue_n", 30) or 0)
        n_up = int(settings.get("naver_gainers_n", 30) or 0)
        pages = {
            "marketValue": n_mv,
            "up": n_up,
        }
        for kind in NAVER_DYNAMIC_KINDS:
            size = pages[kind]
            if size <= 0:
                continue
            for market in ("KOSPI", "KOSDAQ"):
                try:
                    rows = sources.fetch_naver_rank(kind, market, page=1, page_size=size)
                    naver_ok = True
                except FetchError as ex:
                    naver_error = str(ex)
                    log.append(f"Naver {kind}/{market} 랭킹 실패(정적 유니버스로 계속): {ex}")
                    continue
                for r in rows:
                    kr = _naver_to_krx(r)
                    if not kr:
                        continue
                    naver_fetched += 1
                    it = ensure(kr["symbol"], kr["name"])
                    tok = f"naver:{kind}"
                    if tok not in it["sources"]:
                        if "krx_universe" not in it["sources"] and "watchlist" not in it["sources"]:
                            naver_added += 1
                        it["sources"].append(tok)

    out_items = sorted(items.values(), key=lambda x: x["symbol"])
    return {
        "items": out_items,
        "static_pool": static_count,
        "naver_ok": naver_ok,
        "naver_error": naver_error,
        "naver_fetched": naver_fetched,
        "naver_added": naver_added,
        "total": len(out_items),
    }
