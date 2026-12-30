"""3Track v3.2 지표 계산식.

TradingView Pine Script v5 「3트랙 OTE v3.2 (버그수정+RSI+OB필터)」의 규칙을
그대로 옮긴 모듈이다.

- 일봉 BB(20, 2) 중단/하단
- 기준봉(국장 +5%↑ / 미장 +4%↑ 양봉) → 0.705 = 고점 - 0.705 * (고점 - 저점)
- 코인 스윙 24봉 0.705 (저점이 더 최근이면 롱, 고점이 더 최근이면 숏)
- RSI(14) (Wilder)
- v5/15 거래량 비율, 파동축소
- 화살표 돌파(서진시스템형 / 코인 안착)

이동평균 기반 추세 표기·필터 계산은 이 모듈에 없다.
"""
from __future__ import annotations

import math

OTE_RATIO = 0.705


def sma(values, n):
    """단순이동평균. 값이 부족하면 None."""
    if n <= 0 or len(values) < n:
        return None
    return sum(values[-n:]) / float(n)


def stdev(values, n):
    """모표준편차(TradingView ta.stdev와 동일하게 n으로 나눔)."""
    if n < 2 or len(values) < n:
        return None
    w = values[-n:]
    m = sum(w) / float(n)
    var = sum((x - m) ** 2 for x in w) / float(n)
    return math.sqrt(var)


def bollinger(closes, n=20, mult=2.0):
    """일봉 볼린저 밴드(20, 2). 반환: {'mid','upper','lower'} 또는 None."""
    if len(closes) < n:
        return None
    mid = sma(closes, n)
    sd = stdev(closes, n)
    return {"mid": mid, "upper": mid + mult * sd, "lower": mid - mult * sd}


def rsi(closes, n=14):
    """Wilder RSI. 값이 부족하면 None."""
    if len(closes) < n + 1:
        return None
    gains = []
    losses = []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        gains.append(d if d > 0 else 0.0)
        losses.append(-d if d < 0 else 0.0)
    avg_g = sum(gains[:n]) / float(n)
    avg_l = sum(losses[:n]) / float(n)
    for i in range(n, len(gains)):
        avg_g = (avg_g * (n - 1) + gains[i]) / float(n)
        avg_l = (avg_l * (n - 1) + losses[i]) / float(n)
    if avg_l == 0:
        return 100.0 if avg_g > 0 else 50.0
    rs = avg_g / avg_l
    return 100.0 - 100.0 / (1.0 + rs)


def volume_ratio_5_15(volumes):
    """v5/15: 최근 5일 평균 거래량 ÷ 직전 15일 평균 거래량 - 1 (%)."""
    if len(volumes) < 20:
        return None
    v5 = sum(volumes[-5:]) / 5.0
    v15 = sum(volumes[-20:-5]) / 15.0
    if v15 <= 0:
        return None
    return (v5 / v15 - 1.0) * 100.0


def wave_contraction(highs, lows):
    """파동축소: 최근 5일 진폭이 직전 15일 진폭보다 작은지."""
    if len(highs) < 20 or len(lows) < 20:
        return None
    h5, l5 = max(highs[-5:]), min(lows[-5:])
    h15, l15 = max(highs[-20:-5]), min(lows[-20:-5])
    ref5 = l5 if l5 > 0 else h5
    ref15 = l15 if l15 > 0 else h15
    if ref5 <= 0 or ref15 <= 0:
        return None
    amp5 = (h5 - l5) / ref5 * 100.0
    amp15 = (h15 - l15) / ref15 * 100.0
    return {"amp5": amp5, "amp15": amp15, "contracted": amp5 < amp15}


def swing_ote(bars, swing_len=24):
    """코인 스윙 0.705.

    Pine: coinLong = ta.lowestbars(low, n) < ta.highestbars(high, n)
    (ta.lowestbars/highestbars는 과거로 갈수록 더 음수인 offset을 돌려준다)
    → 최근 n봉에서 저점이 고점보다 먼저(왼쪽)면 롱(고점 - 0.705*범위),
      고점이 먼저면 숏(저점 + 0.705*범위).
    bars는 시간순(오래된 → 최신) 정렬이어야 한다.
    """
    if not bars or len(bars) < swing_len:
        return None
    w = bars[-swing_len:]
    highs = [b["high"] for b in w]
    lows = [b["low"] for b in w]
    s_hi = max(highs)
    s_lo = min(lows)
    # 동률이면 더 이른(왼쪽) 봉을 고른다.
    i_min_lo = min(range(len(lows)), key=lambda i: (lows[i], i))
    i_max_hi = max(range(len(highs)), key=lambda i: (highs[i], -i))
    is_long = i_min_lo < i_max_hi
    if is_long:
        ote = s_hi - OTE_RATIO * (s_hi - s_lo)
        ref = w[i_min_lo]
        direction = "LONG"
    else:
        ote = s_lo + OTE_RATIO * (s_hi - s_lo)
        ref = w[i_max_hi]
        direction = "SHORT"
    return {
        "ote": ote,
        "direction": direction,
        "s_hi": s_hi,
        "s_lo": s_lo,
        "ref_date": ref.get("date"),
    }


def find_last_spike(completed_bars, spike_pct):
    """완료 일봉 중 가장 최근 기준봉(양봉 & 등락률 >= spike_pct)을 찾는다."""
    for i in range(len(completed_bars) - 1, 0, -1):
        b = completed_bars[i]
        prev = completed_bars[i - 1]
        if prev["close"] <= 0:
            continue
        chg = (b["close"] / prev["close"] - 1.0) * 100.0
        if b["close"] >= b["open"] and chg >= spike_pct:
            ote = b["high"] - OTE_RATIO * (b["high"] - b["low"])
            return {
                "index": i,
                "date": b["date"],
                "chg_pct": chg,
                "high": b["high"],
                "low": b["low"],
                "close": b["close"],
                "ote": ote,
            }
    return None


def check_breakout(completed_bars, mult_vol, dd_threshold):
    """화살표 돌파(코인 안착 / 서진시스템형 돌파) — 마지막 완료 일봉 기준.

    조건: 최근 120일 고점 대비 dd_threshold% 이하로 빠진 뒤,
          거래량이 전일의 mult_vol배 이상,
          종가가 일봉 BB 중단을 아래→위로 돌파한 양봉.
    """
    if len(completed_bars) < 21:
        return None
    b = completed_bars[-1]
    prev = completed_bars[-2]
    if len(completed_bars) >= 121:
        hi120 = max(x["high"] for x in completed_bars[-120:])
    else:
        hi120 = max(x["high"] for x in completed_bars)
    if hi120 <= 0:
        return None
    dd = (b["close"] / hi120 - 1.0) * 100.0
    prev_closes = [x["close"] for x in completed_bars[:-1]]
    bb_prev = bollinger(prev_closes, 20, 2.0)
    if bb_prev is None:
        return None
    ok = (
        dd <= dd_threshold
        and b["close"] > bb_prev["mid"]
        and prev["close"] <= bb_prev["mid"]
        and (prev["volume"] > 0 and b["volume"] >= prev["volume"] * mult_vol)
        and b["close"] > b["open"]
    )
    if not ok:
        return None
    return {"date": b["date"], "dd_pct": dd, "vol_mult": (b["volume"] / prev["volume"]) if prev["volume"] > 0 else None}
