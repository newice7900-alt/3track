#!/usr/bin/env python3
"""3Track v3.3 독립 스캐너 + 텔레그램 알림 봇 (전 시장 동적 스크리닝).

- 코인 : 바이비트 선물 공개 API(우선) → 막히면 OKX SWAP 공개 API로 자동 대체
         전체 tickers에서 24h 거래대금 $5M+ USDT 무기한 선물을 동적으로 발굴
- 국장 : config/krx_universe.json(138+ · 252종) + Naver 시총·급등 랭킹 동적 추가 → Yahoo 일봉 6개월
- 미장 : Yahoo predefined screeners 5종 + 코어 시드 + 관심종목 → 달러 거래대금 $100M+ 필터 → Yahoo 일봉
- 모드 : --mode fast (15분 크론) = 관심종목 + 코인 $5M+ 전부
         --mode full (매시 크론)   = 전 시장 동적 스크리닝 (기본값)
- 결과 : web/data/latest.json (PWA가 읽는다) · full 모드면 web/data/latest_full.json도 함께
- 중복 알림 방지 : state/alerted.json (기본 쿨다운 12시간) · 회차당 알림 상한 max_alerts_per_run
- 알림 : 텔레그램 Bot API (TELEGRAM_BOT_TOKEN · TELEGRAM_CHAT_ID 환경변수)

사용 예:
  python3 scanner/scan.py --mode full --dry-run   # 발송 없이 전 시장 동적 스캔 테스트(latest.json 작성)
  python3 scanner/scan.py --mode fast --dry-run   # 15분 크론용 빠른 스캔 테스트
  python3 scanner/scan.py --mode full             # 실제 발송(전 시장)
  python3 scanner/scan.py --force                 # 쿨다운 무시하고 강제 발송
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import discovery  # noqa: E402
import indicators as ind  # noqa: E402
import sources  # noqa: E402
from sources import Cache, FetchError  # noqa: E402

KST = timezone(timedelta(hours=9))
VERSION = "3.3"
STATE_MAX_AGE_DAYS = 30

MARKET_LABELS = {"crypto": "코인", "krx": "국장", "us": "미장"}
MARKET_DOTS = {"krx": "🔵", "us": "🟣", "crypto": "🟡"}
CANDIDATE_STATUSES = ("aplus", "pass", "live", "coin_long", "coin_short")
EVENT_ORDER = {"TOUCH": 0, "BROKEN": 1, "SQUEEZE": 2, "BREAK": 3, "APLUS": 4, "LIVE": 5}

DEFAULT_SETTINGS = {
    "max_spike_age": 20,
    "spike_pct_krx": 5.0,
    "spike_pct_us": 4.0,
    "bb_len": 20,
    "bb_mult": 2.0,
    "rsi_len": 14,
    "coin_swing_len": 24,
    "sl_invalidate_pct": 5.0,
    "cooldown_hours": 24,
    "once_per_key": True,
    "touch_band_pct": 1.0,
    "extreme_fr_abs": 0.001,  # |FR| >= 0.10% (스퀴즈/과열 경고 및 비관심 잡코인 진입알림 억제)
    "squeeze_enabled": True,  # ⚡ 숏 스퀴즈/매집 초동 별도 알림
    "squeeze_fr_max": -0.0005,  # 펀딩비 <= -0.05%
    "squeeze_vol_mult": 5.0,    # 최근 완료 1H 거래대금 >= 직전 평균의 5배
    "squeeze_chg_min": 3.0,     # 해당 1H 양봉 상승률 >= +3.0%
    "alert_core_only": True,  # True면 TOUCH/BREAK/BROKEN만 즉시 알림 (APLUS 대기·LIVE 잠정은 웹앱에서만 표시)
    "default_preset": "7/3.5",
    "presets": {
        "7/3.5": {"tp_pct": 7.0, "sl_pct": 3.5},
        "10/5": {"tp_pct": 10.0, "sl_pct": 5.0},
    },
    # 시장별 맞춤 익절/손절 비율 (전부 손익비 1:2)
    "market_presets": {
        "krx": {
            "4/2": {"tp_pct": 4.0, "sl_pct": 2.0},
            "7/3.5": {"tp_pct": 7.0, "sl_pct": 3.5},
        },
        "us": {
            "5/2.5": {"tp_pct": 5.0, "sl_pct": 2.5},
            "8/4": {"tp_pct": 8.0, "sl_pct": 4.0},
        },
        "crypto": {
            "7/3.5": {"tp_pct": 7.0, "sl_pct": 3.5},
            "10/5": {"tp_pct": 10.0, "sl_pct": 5.0},
        },
    },
    "cache_ttl_sec": 240,
    # ── v3.3 동적 발굴 설정 ──
    "crypto_min_turnover_usd": 5000000,
    "us_min_dollar_vol_usd": 100000000,
    "fast_crypto_top_n": 0,  # 0 = fast 모드에서도 $5M+ 코인 전부 (관심종목은 항상 포함)
    "us_screener_ids": [
        "most_actives",
        "day_gainers",
        "day_losers",
        "small_cap_gainers",
        "undervalued_growth_stocks",
    ],
    "naver_krx_dynamic": True,
    "naver_marketvalue_n": 30,
    "naver_gainers_n": 30,
    "max_alerts_per_run": 5,
}

STOCK_LABELS = {
    "aplus": "⭐ BB하단 A+",
    "pass": "✅ 롱 통과",
    "blocked": "⛔ 중단위 패스",
    "broken": "💀 기준봉 깨짐",
    "waiting": "⏳ 기준봉 대기",
    "live": "⚡ 장중 잠정",
    "nodata": "⚠️ 데이터 없음",
}
CRYPTO_LABELS = {
    "coin_long": "👍 롱 순방향",
    "coin_short": "👍 숏 순방향",
    "coin_against": "⚠️ 역추세 주의",
    "nodata": "⚠️ 데이터 없음",
}

KO_MARKET_STATUS = {
    "open": "장중 · {asof} 실시간 기준",
    "pre": "장 시작 전 · 최근 거래일 {asof} 종가 기준",
    "preopen": "장 시작 전 · 최근 거래일 {asof} 종가 기준",
    "after": "장 마감 후 · {asof} 종가 기준",
    "closed": "장 마감 · {asof} 종가 기준",
    "weekend": "주말 휴장 · 최근 거래일 {asof} 종가 기준",
    "holiday": "휴장일(추정) · 최근 거래일 {asof} 종가 기준",
    "unknown": "시세 데이터 없음",
}


# ─────────────────────────── 작은 도우미 ───────────────────────────

def _r(x, nd=4):
    if x is None:
        return None
    try:
        v = float(x)
    except Exception:
        return None
    if v != v:  # NaN
        return None
    return round(v, nd)


def short_md(date_str):
    """'2026-12-29' → '12/29'."""
    if not date_str or len(date_str) < 10:
        return str(date_str or "")
    return f"{date_str[5:7]}/{date_str[8:10]}"


def fmt_price(v, market, unit=True):
    """시장별 가격 표기(알림 · 콘솔용)."""
    if v is None:
        return "—"
    if market == "krx":
        return f"{v:,.0f}원" if unit else f"{v:,.0f}"
    if market == "us":
        return f"${v:,.2f}" if unit else f"{v:,.2f}"
    a = abs(v)
    if a >= 1000:
        s = f"{v:,.0f}"
    elif a >= 100:
        s = f"{v:,.1f}"
    elif a >= 1:
        s = f"{v:,.2f}"
    else:
        s = f"{v:.4f}"
    return f"${s}" if unit else s


def write_json(path, obj, compact=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    if compact:
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    else:
        text = json.dumps(obj, ensure_ascii=False, indent=2)
    tmp.write_text(text + "\n", encoding="utf-8")
    os.replace(tmp, path)


# ─────────────────────────── 설정 · 상태 ───────────────────────────

def load_config(path):
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    settings = dict(DEFAULT_SETTINGS)
    settings.update(raw.get("settings") or {})
    if not isinstance(settings.get("presets"), dict) or not settings["presets"]:
        settings["presets"] = DEFAULT_SETTINGS["presets"]
    if settings.get("default_preset") not in settings["presets"]:
        settings["default_preset"] = next(iter(settings["presets"]))

    entries = []
    for market in ("crypto", "krx", "us"):
        for item in raw.get(market) or []:
            if not isinstance(item, dict) or not item.get("symbol"):
                continue
            e = dict(item)
            e["symbol"] = str(e["symbol"]).strip()
            e["market"] = market
            e["name"] = str(e.get("name") or e["symbol"]).strip()
            e["alert"] = e.get("alert", True) is not False
            e["note"] = str(e.get("note") or "").strip()
            entries.append(e)
    return settings, entries


def load_state(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    items = data.get("items") if isinstance(data.get("items"), dict) else {}
    return {"version": 1, "items": items}


# ─────────────────────────── 평가: 주식(국장·미장) ───────────────────────────

def nodata_row(entry, reason):
    market = entry["market"]
    label = (STOCK_LABELS if market != "crypto" else CRYPTO_LABELS)["nodata"]
    return {
        "symbol": entry["symbol"],
        "name": entry.get("name") or entry["symbol"],
        "market": market,
        "market_label": MARKET_LABELS[market],
        "currency": "KRW" if market == "krx" else "USD",
        "price": None,
        "change_pct": None,
        "ote": None,
        "ote_kind": "none",
        "direction": None,
        "gap_pct": None,
        "status": "nodata",
        "status_label": label,
        "badges": [{"t": label, "k": "blocked"}],
        "bb_mid": None,
        "bb_lower": None,
        "bb_upper": None,
        "rsi": None,
        "v515": None,
        "wave_contraction": None,
        "energy": None,
        "breakout": False,
        "breakout_date": None,
        "in_zone": False,
        "tp_sl": {},
        "alert": entry.get("alert", True) is not False,
        "note": entry.get("note") or "",
        "spike_date": None,
        "spike_age": None,
        "spike": None,
        "swing_date": None,
        "ote_1h": None,
        "funding_rate": None,
        "turnover24h": None,
        "asof": None,
        "market_status": None,
        "stale": False,
        "watchlist": bool(entry.get("watchlist")),
        "via": entry.get("via") or "",
        "sector": entry.get("sector") or "",
        "liq_usd": None,
        "error": reason,
    }


def _energy_and_badges(row, settings, wc, v515, rsi_v):
    energy = None
    if wc and wc.get("contracted") and v515 is not None:
        energy = "up" if v515 >= 0 else "down"
    if energy == "up":
        row["badges"].append({"t": "👍 에너지 응축", "k": "up"})
    elif energy == "down":
        row["badges"].append({"t": "⚠️ 거래량 감소", "k": "down"})
    if rsi_v is not None:
        if rsi_v <= 25:
            row["badges"].append({"t": f"RSI {rsi_v:.1f} 과매도", "k": "rsi_low"})
        elif rsi_v >= 75:
            row["badges"].append({"t": f"RSI {rsi_v:.1f} 과열", "k": "rsi_high"})
    return energy


def eval_stock(entry, snap, settings):
    market = entry["market"]
    symbol = entry["symbol"]
    name = entry.get("name") or symbol
    bars = snap["completed"]
    forming = snap.get("forming")
    price = float(snap["price"])

    closes = [b["close"] for b in bars] + ([price] if forming else [])
    bb = ind.bollinger(closes, int(settings["bb_len"]), float(settings["bb_mult"]))
    rsi_v = ind.rsi(closes, int(settings["rsi_len"]))
    vols = [b["volume"] for b in bars]
    v515 = ind.volume_ratio_5_15(vols)
    wc = ind.wave_contraction([b["high"] for b in bars], [b["low"] for b in bars])

    spike_pct = float(settings["spike_pct_krx"] if market == "krx" else settings["spike_pct_us"])
    sp = ind.find_last_spike(bars, spike_pct) if len(bars) >= 2 else None

    # 장중 실시간 잠정 기준봉 (오늘 봉이 조건을 돌파 중일 때)
    live = False
    live_ote = None
    if forming and bars:
        prev_c = bars[-1]["close"]
        chg_today = ((price / prev_c - 1.0) * 100.0) if prev_c > 0 else 0.0
        live = price >= forming["open"] and chg_today >= spike_pct
        if live:
            hi, lo = forming["high"], forming["low"]
            live_ote = hi - ind.OTE_RATIO * (hi - lo)

    max_age = int(settings["max_spike_age"])
    sl_inv = float(settings["sl_invalidate_pct"])
    age = None
    broken = False
    spike_out = None
    if sp:
        age = (len(bars) - 1 - sp["index"]) + (1 if forming else 0)
        broken = price < sp["low"] or price < sp["ote"] * (1.0 - sl_inv / 100.0)
        spike_out = {
            "date": sp["date"],
            "chg_pct": _r(sp["chg_pct"], 2),
            "ote": _r(sp["ote"], 6),
            "low": _r(sp["low"], 6),
            "high": _r(sp["high"], 6),
        }
    valid = bool(sp) and age is not None and age <= max_age and not broken

    ote = None
    ote_kind = "none"
    status = "waiting"
    spike_date = sp["date"] if sp else None
    if valid:
        ote = sp["ote"]
        ote_kind = "confirmed"
        if bb is None:
            status = "blocked"
        elif ote <= bb["lower"] * 1.03:
            status = "aplus"
        elif ote <= bb["mid"]:
            status = "pass"
        else:
            status = "blocked"
    else:
        if live:
            status = "live"
            ote = live_ote
            ote_kind = "live"
            spike_date = forming["date"] if forming else snap.get("today")
        elif broken:
            status = "broken"
        else:
            status = "waiting"

    gap_pct = ((price / ote - 1.0) * 100.0) if ote else None

    bo = ind.check_breakout(bars, 2.0, -35.0) if len(bars) >= 21 else None

    liq_usd = None
    if market == "us":
        dv20, _last = discovery.dollar_volume_stats(snap)
        if dv20 is not None:
            liq_usd = int(round(dv20))

    row = {
        "symbol": symbol,
        "name": name,
        "market": market,
        "market_label": MARKET_LABELS[market],
        "currency": snap.get("currency") or ("KRW" if market == "krx" else "USD"),
        "price": _r(price, 6),
        "change_pct": _r(snap.get("change_pct"), 2),
        "ote": _r(ote, 6),
        "ote_kind": ote_kind,
        "direction": "LONG",
        "gap_pct": _r(gap_pct, 2),
        "status": status,
        "status_label": STOCK_LABELS[status],
        "badges": [{"t": STOCK_LABELS[status], "k": status}],
        "bb_mid": _r(bb["mid"], 6) if bb else None,
        "bb_lower": _r(bb["lower"], 6) if bb else None,
        "bb_upper": _r(bb["upper"], 6) if bb else None,
        "rsi": _r(rsi_v, 2),
        "v515": _r(v515, 2),
        "wave_contraction": bool(wc["contracted"]) if wc else None,
        "energy": None,
        "breakout": bool(bo),
        "breakout_date": bo["date"] if bo else None,
        "in_zone": False,
        "tp_sl": {},
        "alert": entry.get("alert", True) is not False,
        "note": entry.get("note") or "",
        "spike_date": spike_date,
        "spike_age": int(age) if age is not None else None,
        "spike": spike_out,
        "swing_date": None,
        "ote_1h": None,
        "funding_rate": None,
        "turnover24h": None,
        "asof": snap.get("asof"),
        "market_status": snap.get("status"),
        "stale": False,
        "watchlist": bool(entry.get("watchlist")),
        "via": entry.get("via") or "",
        "sector": entry.get("sector") or "",
        "liq_usd": liq_usd,
    }
    if bo:
        row["badges"].append({"t": "▲ 서진시스템형 돌파", "k": "breakout"})
    row["energy"] = _energy_and_badges(row, settings, wc, v515, rsi_v)

    if ote:
        band = float(settings["touch_band_pct"]) / 100.0
        slf = sl_inv / 100.0
        day_bar = forming or (bars[-1] if bars else None)
        range_has = bool(day_bar) and (day_bar["low"] <= ote <= day_bar["high"])
        zone_price = ote * (1.0 - slf) <= price <= ote * (1.0 + band)
        row["in_zone"] = bool(range_has or zone_price) and status in ("aplus", "pass", "live")
        for pname, p in get_market_presets(market, settings).items():
            row["tp_sl"][pname] = {
                "tp": _r(ote * (1.0 + float(p["tp_pct"]) / 100.0), 4),
                "sl": _r(ote * (1.0 - float(p["sl_pct"]) / 100.0), 4),
            }
    return row


# ─────────────────────────── 평가: 코인 ───────────────────────────

def eval_crypto(entry, snap, settings):
    symbol = entry["symbol"]
    name = entry.get("name") or symbol
    daily = snap.get("daily") or []
    if len(daily) < 25:
        return nodata_row(entry, "일봉 데이터가 부족합니다")
    price = float(snap["price"])

    if str(daily[-1].get("confirm", "0")) == "1":
        d_completed, forming = daily, None
    else:
        d_completed, forming = daily[:-1], daily[-1]

    if forming:
        closes = [b["close"] for b in d_completed] + [price]
    else:
        closes = [b["close"] for b in d_completed]
        if closes:
            closes[-1] = price
    bb = ind.bollinger(closes, int(settings["bb_len"]), float(settings["bb_mult"]))
    rsi_v = ind.rsi(closes, int(settings["rsi_len"]))
    vols = [b["volume"] for b in d_completed]
    v515 = ind.volume_ratio_5_15(vols)
    wc = ind.wave_contraction([b["high"] for b in d_completed], [b["low"] for b in d_completed])

    swing_len = int(settings["coin_swing_len"])
    sw4 = ind.swing_ote(snap.get("k4") or [], swing_len)
    sw1 = ind.swing_ote(snap.get("k1") or [], swing_len)
    if not sw4 and sw1:
        sw4 = sw1

    if not sw4:
        row = nodata_row(entry, "스윙 데이터가 부족합니다")
        row["price"] = _r(price, 6)
        return row

    direction = sw4["direction"]
    ote = sw4["ote"]
    swing_date = sw4["ref_date"]
    coin_pass = bool(bb) and ((direction == "LONG" and price >= bb["mid"]) or (direction == "SHORT" and price <= bb["mid"]))
    status = ("coin_long" if direction == "LONG" else "coin_short") if coin_pass else "coin_against"
    status_label = CRYPTO_LABELS[status]
    gap_pct = (price / ote - 1.0) * 100.0

    bo = ind.check_breakout(d_completed, 1.5, -25.0) if len(d_completed) >= 21 else None

    row = {
        "symbol": symbol,
        "name": name,
        "market": "crypto",
        "market_label": MARKET_LABELS["crypto"],
        "currency": "USD",
        "price": _r(price, 6),
        "change_pct": _r(snap.get("change24h_pct"), 2),
        "ote": _r(ote, 6),
        "ote_kind": "swing4h",
        "direction": direction,
        "gap_pct": _r(gap_pct, 2),
        "status": status,
        "status_label": status_label,
        "badges": [{"t": status_label, "k": status}],
        "bb_mid": _r(bb["mid"], 6) if bb else None,
        "bb_lower": _r(bb["lower"], 6) if bb else None,
        "bb_upper": _r(bb["upper"], 6) if bb else None,
        "rsi": _r(rsi_v, 2),
        "v515": _r(v515, 2),
        "wave_contraction": bool(wc["contracted"]) if wc else None,
        "energy": None,
        "breakout": bool(bo),
        "breakout_date": bo["date"] if bo else None,
        "in_zone": False,
        "tp_sl": {},
        "alert": entry.get("alert", True) is not False,
        "note": entry.get("note") or "",
        "spike_date": None,
        "spike_age": None,
        "spike": None,
        "swing_date": swing_date,
        "swing_hi": _r(sw4["s_hi"], 6),
        "swing_lo": _r(sw4["s_lo"], 6),
        "ote_1h": _r(sw1["ote"], 6) if sw1 else None,
        "ote_1h_dir": sw1["direction"] if sw1 else None,
        "funding_rate": _r(snap.get("funding_rate"), 8),
        "turnover24h": _r(snap.get("turnover24h"), 2),
        "asof": daily[-1]["date"] if daily else None,
        "market_status": "open",
        "stale": False,
        "watchlist": bool(entry.get("watchlist")),
        "via": entry.get("via") or "",
        "sector": "",
        "liq_usd": None,
    }
    # 숏 스퀴즈 / 매집 초동 (별도 시그널: 극단 음수 FR + 1H 거래대금 폭발 + 양봉 상승)
    sq_info = None
    if bool(settings.get("squeeze_enabled", True)):
        k1_bars = snap.get("k1") or []
        k1_done = [b for b in k1_bars if str(b.get("confirm", "1")) == "1"]
        if len(k1_done) < 12 and len(k1_bars) >= 13:
            k1_done = k1_bars[:-1]
        fr_raw = snap.get("funding_rate")
        turn24 = snap.get("turnover24h")
        min_turn = float(settings.get("crypto_min_turnover_usd", 5000000))
        if (
            len(k1_done) >= 12
            and fr_raw is not None
            and float(fr_raw) <= float(settings.get("squeeze_fr_max", -0.0005))
            and turn24 is not None
            and float(turn24) >= min_turn
        ):
            sig = k1_done[-1]
            prev = k1_done[-13:-1]
            sig_to = sig.get("turnover")
            if sig_to is None:
                sig_to = float(sig["volume"]) * float(sig["close"])
            prev_tos = [
                (b.get("turnover") if b.get("turnover") is not None else float(b["volume"]) * float(b["close"]))
                for b in prev
            ]
            avg_to = (sum(prev_tos) / len(prev_tos)) if prev_tos else 0.0
            vol_mult = (float(sig_to) / avg_to) if avg_to > 0 else 0.0
            sig_open = float(sig["open"])
            sig_chg = ((float(sig["close"]) / sig_open - 1.0) * 100.0) if sig_open > 0 else 0.0
            if vol_mult >= float(settings.get("squeeze_vol_mult", 5.0)) and sig_chg >= float(settings.get("squeeze_chg_min", 3.0)):
                sig_dt = datetime.fromtimestamp(int(sig["ts"]) / 1000.0, tz=KST)
                sq_info = {
                    "key_date": sig_dt.strftime("%Y-%m-%dT%H"),
                    "kst": sig_dt.strftime("%m/%d %H:%M"),
                    "vol_mult": _r(vol_mult, 1),
                    "chg_pct": _r(sig_chg, 2),
                    "turnover": _r(sig_to, 0),
                    "close": _r(sig["close"], 6),
                    "low": _r(sig["low"], 6),
                }
    row["squeeze"] = sq_info
    if sq_info:
        row["badges"].append({"t": "⚡ 스퀴즈 초동", "k": "squeeze"})
    if bo:
        row["badges"].append({"t": "▲ 코인 안착", "k": "breakout"})
    fr_val = snap.get("funding_rate")
    extreme_fr = float(settings.get("extreme_fr_abs", 0.001))
    if fr_val is not None and abs(float(fr_val)) >= extreme_fr:
        row["badges"].append({"t": f"⚠️ 극단 FR {float(fr_val) * 100.0:+.2f}%", "k": "fr_extreme"})
    row["energy"] = _energy_and_badges(row, settings, wc, v515, rsi_v)

    band = float(settings["touch_band_pct"]) / 100.0
    slf = float(settings["sl_invalidate_pct"]) / 100.0
    if direction == "LONG":
        zone_price = ote * (1.0 - slf) <= price <= ote * (1.0 + band)
    else:
        zone_price = ote * (1.0 - band) <= price <= ote * (1.0 + slf)
    # 일봉 과거 터치(range_has) 제외: 현재가가 실제로 0.705 진입권 안에 있을 때만 알림(뒷북 알림 방지)
    row["in_zone"] = bool(zone_price) and coin_pass
    for pname, p in get_market_presets("crypto", settings).items():
        tp_pct = float(p["tp_pct"]) / 100.0
        sl_pct = float(p["sl_pct"]) / 100.0
        if direction == "SHORT":
            tp_price = ote * (1.0 - tp_pct)
            sl_price = ote * (1.0 + sl_pct)
        else:
            tp_price = ote * (1.0 + tp_pct)
            sl_price = ote * (1.0 - sl_pct)
        row["tp_sl"][pname] = {
            "tp": _r(tp_price, 4),
            "sl": _r(sl_price, 4),
        }
    return row


# ─────────────────────────── 알림 트리거 · 메시지 ───────────────────────────

def get_market_presets(market, settings):
    """시장별 익절/손절 프리셋(손익비 1:2): 국장 4/2·7/3.5, 미장 5/2.5·8/4, 코인 7/3.5·10/5."""
    mp = settings.get("market_presets") or {}
    return mp.get(market) or settings.get("presets") or {}


def collect_triggers(row, settings, prior_keys=None):
    """이번 스캔에서 알림을 보낼 사건 목록."""
    out = []
    if not row.get("alert", True):
        return out
    if row.get("status") == "nodata":
        return out
    sym = row["symbol"]
    market = row["market"]
    status = row["status"]
    side = row.get("direction") or "LONG"
    core_only = bool(settings.get("alert_core_only", True))
    extreme_fr = float(settings.get("extreme_fr_abs", 0.001))
    fr = row.get("funding_rate")
    is_extreme_fr = (market == "crypto" and fr is not None and abs(float(fr)) >= extreme_fr)
    prior_keys = prior_keys or set()

    # 0) 기준봉 이탈 / 무효화 경고 (관심종목이거나 직전에 TOUCH 알림을 보낸 종목만)
    if market != "crypto" and status == "broken" and row.get("spike_date"):
        sp_date = row["spike_date"]
        touch_key = f"{sym}|{sp_date}|LONG|TOUCH"
        if row.get("watchlist") or touch_key in prior_keys:
            out.append(
                {
                    "key": f"{sym}|{sp_date}|LONG|BROKEN",
                    "event": "BROKEN",
                    "symbol": sym,
                    "title": "💀 기준봉 이탈(무효화 경고)",
                }
            )
        return out

    if not row.get("ote"):
        return out

    # 1) 화살표 돌파 (서진시스템형 / 코인 안착)
    if row.get("breakout") and row.get("breakout_date"):
        out.append(
            {
                "key": f"{sym}|{row['breakout_date']}|{side}|BREAK",
                "event": "BREAK",
                "symbol": sym,
                "title": "▲ 코인 안착" if market == "crypto" else "▲ 서진시스템형 돌파",
            }
        )

    # 1.5) ⚡ 코인 숏 스퀴즈 / 매집 초동 (극단 음수 FR 예외 허용 · 0.705 본 알림과 분리)
    if market == "crypto" and row.get("squeeze"):
        sq = row["squeeze"]
        out.append(
            {
                "key": f"{sym}|{sq['key_date']}|LONG|SQUEEZE",
                "event": "SQUEEZE",
                "symbol": sym,
                "title": "⚡ 스퀴즈/매집 초동",
            }
        )

    # 2) 0.705 진입권 · A+ 후보 · 장중 잠정
    if market == "crypto":
        ref = row.get("swing_date") or row.get("asof") or ""
        min_turn = float(settings.get("crypto_min_turnover_usd", 5000000))
        turn = row.get("turnover24h")
        is_low_liq = (turn is not None and float(turn) < min_turn)
        if status in ("coin_long", "coin_short") and row.get("in_zone"):
            # 비관심 잡코인 + 저유동성($5M 미만) 또는 극단 FR(±0.10%↑)은 즉시 알림 억제
            if (is_low_liq or is_extreme_fr) and not row.get("watchlist"):
                return out
            out.append(
                {
                    "key": f"{sym}|{ref}|{side}|TOUCH",
                    "event": "TOUCH",
                    "symbol": sym,
                    "title": "0.705 진입권",
                }
            )
    else:
        ref = row.get("spike_date") or ""
        if status in ("aplus", "pass") and row.get("in_zone"):
            title = "⭐ BB하단 A+ · 🟢 0.705 진입권" if status == "aplus" else "🟢 0.705 진입권"
            out.append({"key": f"{sym}|{ref}|LONG|TOUCH", "event": "TOUCH", "symbol": sym, "title": title})
        elif status == "aplus" and not core_only:
            out.append({"key": f"{sym}|{ref}|LONG|APLUS", "event": "APLUS", "symbol": sym, "title": "⭐ BB하단 A+ 후보"})
        elif status == "live" and row.get("spike_date") and not core_only:
            out.append({"key": f"{sym}|{row['spike_date']}|LONG|LIVE", "event": "LIVE", "symbol": sym, "title": "⚡ 장중 잠정 기준봉"})
    return out


def build_alert_message(row, trig, settings):
    market = row["market"]
    name = row["name"]
    ote = row.get("ote")
    dot = MARKET_DOTS.get(market, "🔵")
    market_ko = {"krx": "국장", "us": "미장", "crypto": "코인"}.get(market, market)
    is_short = (market == "crypto" and row.get("direction") == "SHORT")
    dir_ko = "숏" if is_short else "롱"
    import html as _html
    esc = lambda v: _html.escape(str(v), quote=False)
    lines = [f"<b>{dot} {market_ko} · {esc(trig['title'])} · {esc(name)}</b>"]
    if trig.get("event") == "SQUEEZE":
        sq = row.get("squeeze") or {}
        fr_txt = f"{row['funding_rate'] * 100.0:+.3f}%" if row.get("funding_rate") is not None else "—"
        to_m = (float(sq["turnover"]) / 1e6) if sq.get("turnover") is not None else 0.0
        turn_m = (float(row["turnover24h"]) / 1e6) if row.get("turnover24h") is not None else 0.0
        lines.append(
            f"🔴 <b>현재가</b> <code>{esc(fmt_price(row['price'], market))}</code> | "
            f"<b>포착봉</b> {esc(sq.get('kst', '—'))} ({sq.get('chg_pct', 0):+.1f}%)"
        )
        lines.append(
            f"🟡 <b>거래대금</b> <code>{sq.get('vol_mult', 0):.1f}배</code> 폭발 (${to_m:.2f}M / 24H ${turn_m:.1f}M)"
        )
        lines.append(f"🟣 <b>펀딩비</b> <code>{esc(fr_txt)}</code> (숏 쏠림 과열 · 스퀴즈 주의)")
        if sq.get("low") is not None:
            lines.append(f"🟢 <b>포착봉 저가</b> <code>{esc(fmt_price(sq['low'], market))}</code> (이탈 시 무효화 기준)")
        lines.append("※ 0.705 눌림과 별도인 고변동성 초동 신호 · 추격 금지/소액 분할 원칙 · 분석 알림(투자권유 아님)")
        return "\n".join(lines)

    if trig.get("event") == "BROKEN":
        sp = row.get("spike") or {}
        low_txt = fmt_price(sp.get("low"), market) if sp.get("low") is not None else "—"
        lines.append(
            f"🔴 <b>현재가</b> <code>{esc(fmt_price(row['price'], market))}</code> | "
            f"기준봉 저가 <code>{esc(low_txt)}</code>"
        )
        lines.append("기준봉 저가(무효화선) 이탈 — 신규 진입 금지 · 보유 시 손절 규칙 재확인")
        return "\n".join(lines)

    lines.append(
        f"🔴 <b>현재가</b> <code>{esc(fmt_price(row['price'], market))}</code> | "
        f"🟢 <b>진입가(0.705)</b> <code>{esc(fmt_price(ote, market))}</code>"
    )

    bits = []
    if row.get("gap_pct") is not None:
        bits.append(f"진입가 대비 {row['gap_pct']:+.1f}%")
    bits.append(f"방향 {dir_ko} 순방향" if row["status"] in ("coin_long", "coin_short") else esc(row["status_label"]))
    lines.append(" · ".join(bits))

    for idx, (pname, p) in enumerate(get_market_presets(market, settings).items()):
        t = (row.get("tp_sl") or {}).get(pname)
        if t:
            step = f"{idx + 1}차 익절"
            tp_s = esc(fmt_price(t["tp"], market))
            sl_s = esc(fmt_price(t["sl"], market))
            if is_short:
                lines.append(
                    f"🟢 <b>{step}(-{float(p['tp_pct']):g}%)</b> <code>{tp_s}</code> / "
                    f"🔴 <b>손절(+{float(p['sl_pct']):g}%)</b> <code>{sl_s}</code>"
                )
            else:
                lines.append(
                    f"🟢 <b>{step}(+{float(p['tp_pct']):g}%)</b> <code>{tp_s}</code> / "
                    f"🔴 <b>손절(-{float(p['sl_pct']):g}%)</b> <code>{sl_s}</code>"
                )

    warns = []
    extreme_fr = float(settings.get("extreme_fr_abs", 0.001))
    if market == "crypto" and row.get("funding_rate") is not None and abs(float(row["funding_rate"])) >= extreme_fr:
        warns.append(f"극단 펀딩비 {row['funding_rate'] * 100.0:+.3f}%(스퀴즈/과열 주의)")
    if row.get("v515") is not None and row["v515"] < 0:
        warns.append(f"거래량 감소({row['v515']:+.1f}%)")
    if warns:
        lines.append("주의(진입 보류 체크): " + " · ".join(warns))

    ctx = []
    if market == "crypto":
        if row.get("ote_1h") is not None and row.get("ote_1h_dir"):
            d1 = "롱" if row.get("ote_1h_dir") == "LONG" else "숏"
            if d1 == dir_ko:
                lines.append(f"🟢 <b>방향 확인</b> 4시간·1시간 일치 ({dir_ko})")
            else:
                lines.append(f"⚠️ <b>방향 확인</b> 4시간 {dir_ko} · 1시간 {d1} 엇갈림 (보류 권장)")
        ctx.append(f"4시간 {int(settings['coin_swing_len'])}봉 {dir_ko} 스윙")
        if row.get("swing_date"):
            ctx.append(f"기준일 {short_md(row['swing_date'])}")
        if row.get("ote_1h") is not None:
            d1 = "롱" if row.get("ote_1h_dir") == "LONG" else "숏"
            ctx.append(f"1시간 진입가 {fmt_price(row['ote_1h'], market)}({d1})")
        if row.get("v515") is not None:
            ctx.append(f"5/15일 거래량 {row['v515']:+.1f}%")
        if row.get("funding_rate") is not None:
            ctx.append(f"펀딩비 {row['funding_rate'] * 100.0:+.4f}%")
    else:
        sp = row.get("spike")
        if sp:
            ctx.append(f"기준봉 {short_md(sp['date'])} ({sp['chg_pct']:+.1f}%)")
        if row.get("spike_age") is not None:
            ctx.append(f"경과 D+{row['spike_age']}")
        if row.get("v515") is not None:
            ctx.append(f"5/15일 거래량 {row['v515']:+.1f}%")
        if row.get("sector"):
            ctx.append(row["sector"])
    if ctx:
        lines.append("참고: " + " · ".join(ctx))
    if row.get("note"):
        lines.append(f"주의 메모: {row['note']}")
    event_hint = {
        "crypto": "체결 전 15분 추세 전환 · 언락/펀딩비 확인",
        "krx": "체결 전 외인·기관 양매도 패스 확인",
        "us": "체결 전 주요 지표(CPI/FOMC) · 실적 일정 확인",
    }.get(market, "체결 전 수급·이벤트 확인")
    lines.append(f"{event_hint} · 분석 알림(투자권유 아님)")
    return "\n".join(lines)


def send_telegram(token, chat_id, text, timeout=15, parse_mode="HTML"):
    """텔레그램 sendMessage. 성공하면 (True, None), 실패하면 (False, 오류문)."""
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    body_obj = {"chat_id": chat_id, "text": text, "disable_web_page_preview": True}
    if parse_mode:
        body_obj["parse_mode"] = parse_mode
    payload = json.dumps(body_obj).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read())
        if not d.get("ok"):
            return False, f"telegram: {str(d.get('description'))[:150]}"
        return True, None
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read(300).decode("utf-8", "replace")
        except Exception:
            pass
        msg = f"telegram HTTP {e.code}: {body[:150]}"
    except Exception as e:  # noqa: BLE001
        msg = f"telegram error: {e}"
    return False, msg.replace(token, "***")


# ─────────────────────────── 시장 상태 요약 ───────────────────────────

def stock_market_meta(market, snaps):
    if not snaps:
        return {"label": MARKET_LABELS[market], "status": "unknown", "asof": None, "note": KO_MARKET_STATUS["unknown"]}
    # 가장 흔한 (상태, 기준일) 사용
    counts = {}
    for s in snaps:
        k = (s.get("status") or "unknown", s.get("asof"))
        counts[k] = counts.get(k, 0) + 1
    (status, asof), _ = max(counts.items(), key=lambda kv: kv[1])
    note = KO_MARKET_STATUS.get(status, KO_MARKET_STATUS["unknown"]).format(asof=short_md(asof or ""))
    return {"label": MARKET_LABELS[market], "status": status, "asof": asof, "note": note}


def crypto_market_meta(rows, crypto_source, settings, scan_meta=None):
    asof = None
    for r in rows:
        if r.get("market") == "crypto" and r.get("asof"):
            asof = r["asof"]
            break
    src = {"bybit": "바이비트 선물", "okx": "OKX SWAP(바이비트 차단 시 자동 대체)"}.get(crypto_source or "", "시세 없음")
    note = f"24시간 거래 · 4H {int(settings['coin_swing_len'])}봉 스윙 0.705 · 시세: {src}"
    if scan_meta:
        note += f" · ${scan_meta.get('min_turnover_usd', 0) / 1e6:g}M+ {scan_meta.get('above_min_turnover', 0)}종 중 {scan_meta.get('selected', 0)}종 스캔"
    return {
        "label": MARKET_LABELS["crypto"],
        "status": "open",
        "asof": asof,
        "note": note,
    }


def _watch_entry(e, via=None):
    d = {
        "symbol": e["symbol"],
        "name": e.get("name") or e["symbol"],
        "market": e["market"],
        "alert": e.get("alert", True) is not False,
        "note": e.get("note") or "",
        "watchlist": True,
        "via": via or "watchlist",
        "sector": e.get("sector") or "",
    }
    if e.get("okx"):
        d["okx"] = e["okx"]
    return d


GUIDE_TEXT = (
    "<b>[3Track 알림방 안내] 4시간봉 메인 · 1시간봉 교차 확인 기준</b>\n\n"
    "<b>■ 4시간봉을 메인으로 보는 이유</b>\n"
    "• 잔흔들림이 적음: 1시간봉은 뉴스·꼬리 스윕에도 방향이 자주 바뀌지만, 4시간봉은 큰 자금이 민 진짜 파동만 남음\n"
    "• 손익비가 맞음: +7% / +10% 목표폭은 4시간봉 스윙 크기에 적합\n"
    "• 뇌동매매 방지: 불필요한 잦은 진입을 걸러 줌\n\n"
    "<b>■ 1시간봉을 같이 보는 이유</b>\n"
    "• 방향 일치 체크: 4시간봉·1시간봉 방향이 같으면 신뢰도 상승, 엇갈리면 보류 (예: 4H 롱 · 1H 숏)\n"
    "• 진입 타이밍: 4시간봉은 큰 지도, 실제 주문은 1시간·15분봉 반전(15분 추세 전환) 확인 후 진입\n\n"
    "※ 본 알림은 4시간봉 기준이며, 하단 참고 줄의 1시간 진입가와 함께 교차 확인해 주세요. (투자권유 아님)"
)


# ─────────────────────────── 메인 ───────────────────────────

def main(argv=None):
    ap = argparse.ArgumentParser(description="3Track v3.3 전 시장 동적 스캔 + 텔레그램 알림")
    ap.add_argument("--mode", choices=("fast", "full"), default="full",
                    help="fast: 15분 크론(관심종목 + 코인 $5M+ 전부) / full: 전 시장 동적 스크리닝(기본)")
    ap.add_argument("--send-guide", action="store_true",
                    help="3track 알림방에 4시간봉/1시간봉 기준 안내문 1회 발송 후 종료")
    ap.add_argument("--config", default=None, help="관심 종목 설정 (기본: config/watchlist.json)")
    ap.add_argument("--out", default=None, help="웹앱 데이터 출력 (기본: web/data/latest.json)")
    ap.add_argument("--state", default=None, help="중복 알림 상태 (기본: state/alerted.json)")
    ap.add_argument("--dry-run", action="store_true", help="텔레그램 발송·상태 저장 없이 테스트 (latest.json은 작성)")
    ap.add_argument("--force", action="store_true", help="쿨다운(중복 방지) 무시하고 강제 발송")
    ap.add_argument("--no-cache", action="store_true", help="디스크 캐시 사용 안 함")
    ap.add_argument("--cache-dir", default=None, help="캐시 폴더 (기본: state/cache)")
    args = ap.parse_args(argv)

    if args.send_guide:
        if args.dry_run:
            print(GUIDE_TEXT)
            return 0
        token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
        if not token or not chat_id:
            print("[3Track] TELEGRAM_BOT_TOKEN 또는 TELEGRAM_CHAT_ID 환경변수가 없습니다.", file=sys.stderr)
            return 2
        ok, err = send_telegram(token, chat_id, GUIDE_TEXT)
        if not ok:
            print(f"[3Track] 안내문 발송 실패: {err}", file=sys.stderr)
            return 1
        print("[3Track] 4시간봉/1시간봉 기준 안내문 발송 완료")
        return 0

    root = Path(__file__).resolve().parent.parent
    cfg_path = Path(args.config) if args.config else root / "config" / "watchlist.json"
    out_path = Path(args.out) if args.out else root / "web" / "data" / "latest.json"
    full_out_path = root / "web" / "data" / "latest_full.json"
    state_path = Path(args.state) if args.state else root / "state" / "alerted.json"
    cache_dir = Path(args.cache_dir) if args.cache_dir else root / "state" / "cache"
    krx_universe_path = root / "config" / "krx_universe.json"
    us_seed_path = root / "config" / "us_core_seed.json"

    try:
        settings, entries = load_config(cfg_path)
    except Exception as e:  # noqa: BLE001
        print(f"[3Track] 설정 파일을 읽지 못했습니다: {cfg_path} ({e})", file=sys.stderr)
        return 2

    mode = args.mode
    cache = None if args.no_cache else Cache(cache_dir, ttl=float(settings.get("cache_ttl_sec", 240)))
    now_utc = datetime.now(timezone.utc)
    now_kst = now_utc.astimezone(KST)
    start_kst = now_kst.strftime("%Y-%m-%d %H:%M KST")
    now_ts = now_utc.timestamp()
    t_start = time.time()
    warnings = []
    rows = []

    crypto_watch = [e for e in entries if e["market"] == "crypto"]
    krx_watch = [e for e in entries if e["market"] == "krx"]
    us_watch = [e for e in entries if e["market"] == "us"]
    watch_by_sym = {e["symbol"]: e for e in entries}

    # ── 1) 코인: 동적 발굴($5M+) ──
    crypto_disc = discovery.discover_crypto(min_turnover=settings.get("crypto_min_turnover_usd", 5_000_000), log=warnings)
    crypto_source = crypto_disc["source"]
    crypto_meta = {
        "source": crypto_source,
        "total_tickers": crypto_disc["total_tickers"],
        "above_min_turnover": crypto_disc["above"],
        "min_turnover_usd": crypto_disc["min_turnover_usd"],
        "selected": 0,
        "watchlist": len(crypto_watch),
        "mode_pick": "all" if int(settings.get("fast_crypto_top_n", 0) or 0) <= 0 or mode == "full" else "top_movers",
    }
    crypto_entries = []
    if crypto_source:
        items = crypto_disc["items"]
        if mode == "fast":
            picked = discovery.pick_crypto_fast_set(
                items, [e["symbol"] for e in crypto_watch], int(settings.get("fast_crypto_top_n", 0) or 0)
            )
        else:
            picked = list(items)
        by_sym = {t["symbol"]: t for t in picked}
        all_by_sym = {t["symbol"]: t for t in items}
        # 관심종목은 거래대금과 무관하게 항상 포함
        for e in crypto_watch:
            sym = e["symbol"]
            if sym not in by_sym:
                by_sym[sym] = all_by_sym.get(sym) or {
                    "symbol": sym,
                    "name": e.get("name") or sym,
                    "turnover24h": None,
                    "change24h_pct": None,
                    "funding_rate": None,
                    "inst": None,
                }
        for sym, t in by_sym.items():
            we = watch_by_sym.get(sym)
            is_watch = we is not None
            crypto_entries.append(
                {
                    "symbol": sym,
                    "name": (we.get("name") if we else None) or t.get("name") or sym,
                    "market": "crypto",
                    "alert": (we.get("alert", True) if we else True) is not False,
                    "note": (we.get("note") or "") if we else "",
                    "watchlist": is_watch,
                    "via": "watchlist" if is_watch else "crypto:$5M+",
                    "sector": "",
                    "okx": (t.get("inst") if crypto_source == "okx" and t.get("inst") else None),
                }
            )
        crypto_meta["selected"] = len(crypto_entries)

    # ── 2) 국장·미장: 동적 발굴(full) / 관심종목(fast) ──
    if mode == "full":
        krx_disc = discovery.discover_krx(krx_universe_path, krx_watch, settings, warnings)
        krx_items = krx_disc["items"]
    else:
        krx_disc = {"items": [], "static_pool": 0, "naver_ok": False, "naver_error": None, "naver_fetched": 0, "naver_added": 0}
        krx_items = [{"symbol": e["symbol"], "name": e["name"], "sector": "", "sources": ["watchlist"]} for e in krx_watch]
    krx_entries = []
    for it in krx_items:
        sym = it["symbol"]
        we = watch_by_sym.get(sym)
        is_watch = we is not None
        krx_entries.append(
            {
                "symbol": sym,
                "name": (we.get("name") if we else None) or it.get("name") or sym,
                "market": "krx",
                "alert": (we.get("alert", True) if we else True) is not False,
                "note": (we.get("note") or "") if we else "",
                "watchlist": is_watch,
                "via": "watchlist" if is_watch else "+".join(s for s in (it.get("sources") or []) if s != "watchlist"),
                "sector": it.get("sector") or "",
            }
        )

    if mode == "full":
        us_disc = discovery.discover_us(cache, settings, us_watch, us_seed_path, warnings)
        us_items = us_disc["items"]
    else:
        us_disc = {"items": [], "screeners_ok": [], "screeners_failed": {}, "screener_symbols": 0, "seed_count": 0,
                   "watchlist_count": len(us_watch), "prefilter_excluded": 0, "min_dollar_vol_usd": float(settings.get("us_min_dollar_vol_usd", 100_000_000))}
        us_items = [{"symbol": e["symbol"], "name": e["name"], "sources": ["watchlist"], "est_dollar_vol": None, "prefilter_excluded": False} for e in us_watch]
    us_entries = []
    us_prefiltered = 0
    for it in us_items:
        if it.get("prefilter_excluded"):
            us_prefiltered += 1
            continue
        sym = it["symbol"]
        we = watch_by_sym.get(sym)
        is_watch = we is not None
        us_entries.append(
            {
                "symbol": sym,
                "name": (we.get("name") if we else None) or it.get("name") or sym,
                "market": "us",
                "alert": (we.get("alert", True) if we else True) is not False,
                "note": (we.get("note") or "") if we else "",
                "watchlist": is_watch,
                "via": "watchlist" if is_watch else "+".join(s for s in (it.get("sources") or []) if s != "watchlist"),
                "sector": "",
            }
        )

    # ── 3) 코인 시세·지표 ──
    excluded = {"bb_above_mid": 0, "liquidity": 0, "prefilter_liquidity": us_prefiltered, "insufficient": 0, "fetch_failed": 0}
    snaps_by_sym = {}
    if crypto_entries:
        snaps = {}
        if crypto_source == "bybit":
            try:
                snaps = sources.fetch_bybit_crypto(crypto_entries, warnings)
            except FetchError as ex:
                warnings.append(f"바이비트 조회 실패({ex}) → OKX SWAP으로 대체합니다")
                crypto_source = "okx"
                try:
                    snaps = sources.fetch_okx_crypto(crypto_entries, warnings)
                except FetchError as ex2:
                    warnings.append(f"OKX도 실패: {ex2}")
        elif crypto_source == "okx":
            try:
                snaps = sources.fetch_okx_crypto(crypto_entries, warnings)
            except FetchError as ex2:
                warnings.append(f"OKX 조회 실패: {ex2}")
        snaps_by_sym = snaps
        for e in crypto_entries:
            snap = snaps.get(e["symbol"])
            if not snap:
                if e["watchlist"]:
                    rows.append(nodata_row(e, "코인 시세를 가져오지 못했습니다" if not snaps else "이번 조회에서 빠졌습니다"))
                else:
                    excluded["fetch_failed"] += 1
                continue
            row = eval_crypto(e, snap, settings)
            if row.get("status") == "nodata" and not e["watchlist"]:
                excluded["insufficient"] += 1
                continue
            rows.append(row)

    # ── 4) 국장·미장 시세·지표 ──
    stock_snaps = {"krx": [], "us": []}
    stock_ttl = float(settings.get("cache_ttl_sec", 240))
    min_dv = float(settings.get("us_min_dollar_vol_usd", 100_000_000))
    for e in krx_entries + us_entries:
        try:
            snap = sources.fetch_yahoo_stock(e, cache, stock_ttl)
        except FetchError as ex:
            if e["watchlist"]:
                warnings.append(f"{e['symbol']} 조회 실패: {ex}")
                rows.append(nodata_row(e, str(ex)))
            else:
                excluded["fetch_failed"] += 1
                if len([w for w in warnings if "조회 실패" in w]) < 15:
                    warnings.append(f"{e['symbol']} 조회 실패: {str(ex)[:90]}")
            continue
        stock_snaps[e["market"]].append(snap)
        if e["market"] == "us" and not e["watchlist"]:
            ok_liq, _dv20, _last = discovery.liquid_ok(snap, min_dv)
            if not ok_liq:
                excluded["liquidity"] += 1
                continue
        row = eval_stock(e, snap, settings)
        if row.get("status") == "nodata" and not e["watchlist"]:
            excluded["insufficient"] += 1
            continue
        rows.append(row)

    excluded["bb_above_mid"] = sum(1 for r in rows if r.get("status") == "blocked")
    excluded["nodata"] = sum(1 for r in rows if r.get("status") == "nodata")

    markets = {
        "crypto": crypto_market_meta(rows, crypto_source, settings, crypto_meta),
        "krx": stock_market_meta("krx", stock_snaps["krx"]),
        "us": stock_market_meta("us", stock_snaps["us"]),
    }

    # ── 5) 중복 방지 상태 로드 (BROKEN 판정용 prior_keys 포함) ──
    state = load_state(state_path)
    items_state = state["items"]
    cutoff = now_ts - STATE_MAX_AGE_DAYS * 86400
    items_state = {k: v for k, v in items_state.items() if isinstance(v, dict) and float(v.get("ts", 0)) >= cutoff}
    prior_keys = set(items_state.keys())
    cooldown_sec = float(settings["cooldown_hours"]) * 3600.0
    once_per_key = bool(settings.get("once_per_key", True))

    # ── 6) 알림 트리거 ──
    triggers = []
    for row in rows:
        for t in collect_triggers(row, settings, prior_keys=prior_keys):
            msg = build_alert_message(row, t, settings)
            t["message"] = msg
            t["name"] = row["name"]
            t["market"] = row["market"]
            t["market_status"] = row.get("market_status")
            t["watchlist"] = bool(row.get("watchlist"))
            t["status"] = row.get("status")
            t["gap_pct"] = row.get("gap_pct")
            t["suppressed"] = False
            t["deferred"] = False
            t["sent"] = False
            triggers.append(t)

    token = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
    chat_id = (os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
    can_send = bool(token and chat_id)
    send_errors = []
    max_alerts = int(settings.get("max_alerts_per_run", 5) or 0)
    majors = {"BTCUSDT", "ETHUSDT", "SOLUSDT"}

    def _rank(t):
        return (
            EVENT_ORDER.get(t.get("event"), 9),
            0 if t.get("watchlist") else 1,
            0 if t.get("status") == "aplus" else 1,
            0 if t.get("symbol") in majors else 1,
            abs(float(t.get("gap_pct") or 9999.0)),
            0 if t.get("market") != "crypto" else 1,
        )

    priority = sorted(range(len(triggers)), key=lambda i: _rank(triggers[i]))
    previews = []
    to_send = []
    for i in priority:
        t = triggers[i]
        # 국장·미장은 실제 장중("open")일 때만 텔레그램 발송 (주말·휴장일·장 마감 후 차단 · 코인은 24시간 유지)
        if not args.force and t.get("market") in ("krx", "us") and t.get("market_status") != "open":
            t["suppressed"] = True
            previews.append((t, f"휴장/장외({t.get('market_status')}) — 발송 건너뜀"))
            continue
        prev = items_state.get(t["key"])
        already_sent = bool(prev) and not args.force and (once_per_key or (now_ts - float(prev.get("ts", 0))) < cooldown_sec)
        if already_sent:
            t["suppressed"] = True
            previews.append((t, "기발송/쿨다운 중(건너뜀)"))
            continue
        if max_alerts > 0 and len(to_send) >= max_alerts:
            t["deferred"] = True
            previews.append((t, f"회차 상한({max_alerts}건) 보류"))
            continue
        if args.dry_run:
            to_send.append(t)
            previews.append((t, "would-send (dry-run)"))
            continue
        if not can_send:
            previews.append((t, "TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID 없음 — 발송 건너뜀"))
            continue
        to_send.append(t)

    if args.dry_run:
        print(f"\n===== 텔레그램 알림 미리보기 (dry-run · 발송 안 함) — {len(to_send)}건 발송 예정 / 전체 {len(triggers)}건 =====")
        for t, status in previews:
            print(f"\n─── [{status}] key={t['key']} ───")
            print(t["message"])
        if not previews:
            print("(이번 스캔에서 울릴 알림 없음)")
        print("\n===== 미리보기 끝 =====\n")
    else:
        for t in to_send:
            ok, err = send_telegram(token, chat_id, t["message"])
            if ok:
                t["sent"] = True
                items_state[t["key"]] = {
                    "ts": int(now_ts),
                    "iso": now_utc.isoformat(timespec="seconds"),
                    "type": t["event"],
                    "symbol": t["symbol"],
                }
            else:
                send_errors.append(f"{t['symbol']} {t['event']}: {err}")
        if triggers and not can_send:
            warnings.append("TELEGRAM_BOT_TOKEN/TELEGRAM_CHAT_ID 환경변수가 없어 알림을 보내지 않았습니다")
        if send_errors:
            for e in send_errors:
                print(f"[3Track] 알림 발송 실패: {e}", file=sys.stderr)
        # 상태 저장 (dry-run 아닐 때)
        write_json(state_path, {"version": 1, "updated_at": now_utc.isoformat(timespec="seconds"), "items": items_state})

    # ── 7) latest.json ──
    counts = {"crypto": 0, "krx": 0, "us": 0}
    passed = {"crypto": 0, "krx": 0, "us": 0}
    for r in rows:
        m = r["market"]
        counts[m] = counts.get(m, 0) + 1
        if r.get("status") in CANDIDATE_STATUSES:
            passed[m] = passed.get(m, 0) + 1
    elapsed = round(time.time() - t_start, 1)
    sent_n = sum(1 for t in triggers if t.get("sent"))
    sup_n = sum(1 for t in triggers if t.get("suppressed"))
    def_n = sum(1 for t in triggers if t.get("deferred"))

    us_meta = {
        "screeners_ok": us_disc.get("screeners_ok", []),
        "screeners_failed": us_disc.get("screeners_failed", {}),
        "screener_symbols": us_disc.get("screener_symbols", 0),
        "seed_count": us_disc.get("seed_count", 0),
        "watchlist": len(us_watch),
        "candidate_pool": len(us_items),
        "prefilter_excluded": us_prefiltered,
        "liquidity_excluded": excluded["liquidity"],
        "scanned": counts["us"],
        "min_dollar_vol_usd": min_dv,
    }
    krx_meta = {
        "static_pool": krx_disc.get("static_pool", 0),
        "naver_ok": bool(krx_disc.get("naver_ok")),
        "naver_error": krx_disc.get("naver_error"),
        "naver_fetched": krx_disc.get("naver_fetched", 0),
        "naver_added": krx_disc.get("naver_added", 0),
        "candidate_pool": len(krx_entries),
        "scanned": counts["krx"],
    }

    latest = {
        "version": VERSION,
        "generated_at": now_utc.isoformat(timespec="seconds"),
        "generated_at_kst": now_kst.strftime("%Y-%m-%d %H:%M KST"),
        "generated_ts": int(now_ts),
        "mode": mode,
        "crypto_source": crypto_source,
        "settings": settings,
        "markets": markets,
        "scan": {
            "mode": mode,
            "started_at_kst": start_kst,
            "elapsed_sec": elapsed,
            "crypto_source": crypto_source,
            "universe": {
                "crypto": crypto_meta.get("above_min_turnover", 0),
                "krx": len(krx_items),
                "us": len(us_items),
            },
            "scanned": counts,
            "passed": passed,
            "excluded": excluded,
            "triggers": {"total": len(triggers), "sent": sent_n, "suppressed": sup_n, "deferred": def_n},
            "discovery": {"crypto": crypto_meta, "krx": krx_meta, "us": us_meta},
        },
        "watchlist": [
            {"symbol": e["symbol"], "name": e["name"], "market": e["market"], "alert": e["alert"], "note": e["note"]}
            for e in entries
        ],
        "rows": rows,
        "warnings": warnings,
        "triggers": [
            {k: t.get(k) for k in ("key", "event", "symbol", "name", "market", "title", "watchlist", "suppressed", "deferred", "sent")}
            for t in triggers
        ],
    }
    write_json(out_path, latest, compact=True)
    if mode == "full" and args.out is None:
        write_json(full_out_path, latest, compact=True)

    # ── 8) 콘솔 요약 ──
    st = {}
    for r in rows:
        st[r["status"]] = st.get(r["status"], 0) + 1
    print(f"[3Track v{VERSION}] {now_kst.strftime('%Y-%m-%d %H:%M KST')} 스캔 완료 · 모드 {mode.upper()} · {elapsed:.1f}s")
    print(
        f"- 스캔: 코인 {counts.get('crypto', 0)} · 국장 {counts.get('krx', 0)} · 미장 {counts.get('us', 0)} (총 {len(rows)})"
        f" · 후보(통과/A+/순방향) 코인 {passed.get('crypto', 0)} · 국장 {passed.get('krx', 0)} · 미장 {passed.get('us', 0)}"
    )
    print(
        f"- 제외: BB중단 위 {excluded['bb_above_mid']} · 미장 유동성(사전 {excluded['prefilter_liquidity']}·차트 {excluded['liquidity']})"
        f" · 데이터 부족 {excluded['insufficient']} · 조회 실패 {excluded['fetch_failed']}"
    )
    print(
        f"- 발굴: 코인 {crypto_source or '없음'} $5M+ {crypto_meta.get('above_min_turnover', 0)}/{crypto_meta.get('total_tickers', 0)}종 중 {crypto_meta.get('selected', 0)}종"
        f" · 국장 후보 {len(krx_items)}종(정적 {krx_meta['static_pool']} · 네이버 동적 +{krx_meta['naver_added']})"
        f" · 미장 풀 {len(us_items)}종(스크리너 {','.join(us_disc.get('screeners_ok', [])) or '없음'} {us_disc.get('screener_symbols', 0)}건 + 시드 {us_disc.get('seed_count', 0)})"
    )
    if crypto_source:
        print(f"- 코인 시세 출처: {crypto_source}" + (" (바이비트 차단 시 OKX 자동 대체)" if crypto_source == "okx" else ""))
    for m in ("crypto", "krx", "us"):
        if markets[m].get("note"):
            print(f"- {markets[m]['label']}: {markets[m]['note']}")
    print("- 상태: " + " · ".join(f"{k} {v}" for k, v in st.items() if v))
    for r in rows:
        if r.get("status") == "nodata":
            print(f"   ⚠️ {r['name']} — {r.get('error')}")
            continue
        if r.get("ote") and (r.get("status") in CANDIDATE_STATUSES or r.get("status") == "coin_against" or r.get("watchlist")):
            flag = ""
            if r.get("in_zone"):
                flag = " ← 진입권"
            if r.get("breakout"):
                flag += " ▲돌파"
            tag = "★" if r.get("watchlist") else "·"
            dot = MARKET_DOTS.get(r["market"], "🔵")
            mp = get_market_presets(r["market"], settings)
            first_key = next(iter(mp), settings.get("default_preset", "7/3.5"))
            tp1 = (r.get("tp_sl") or {}).get(first_key) or {}
            tp_txt = (
                f" | 1차 익절 {fmt_price(tp1['tp'], r['market'])} / 손절 {fmt_price(tp1['sl'], r['market'])}"
                if tp1.get("tp") is not None and tp1.get("sl") is not None else ""
            )
            print(
                f"   {tag} {dot} {r['name']:<10} | 현재가 {fmt_price(r['price'], r['market']):>12} | 진입가(0.705) {fmt_price(r['ote'], r['market']):>12}"
                f"{tp_txt} | {r['status_label']}{flag}"
            )
    rest = [r for r in rows if r.get("status") in ("waiting", "broken")]
    blocked = [r for r in rows if r.get("status") == "blocked"]
    print(f"- 대기/깨짐 {len(rest)}종 · BB중단 위 제외 {len(blocked)}종" + (
        " — " + ", ".join(f"{r['name']}({r['status_label']})" for r in rest[:20]) + (" …" if len(rest) > 20 else "") if rest else ""))
    print(
        f"- 알림: 트리거 {len(triggers)}건 · 발송 {sent_n}건 · 쿨다운 건너뜀 {sup_n}건 · 회차 상한 보류 {def_n}건"
        + (" · dry-run" if args.dry_run else "")
    )
    for w in warnings:
        print(f"- ⚠️ {w}")
    print(f"- 저장: {out_path}" + (" · latest_full.json" if mode == "full" and args.out is None else "") + ("" if args.dry_run else f" · {state_path}"))

    return 1 if send_errors else 0


if __name__ == "__main__":
    sys.exit(main())
