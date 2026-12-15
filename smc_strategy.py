"""Motor Cuantitativo SMC + Albercas de Liquidez + Fase 0 de Mercado (Python Puro).

Implementa las reglas unificadas extraídas de:
  - estrategia_cuanti.py (Fase 0: Regímenes EMA200 + ATR Relativo + Filtro de Liquidez)
  - Albercas.pdf (Albercas Mensuales/Semanales/Diarias por mecha, Tridentes,
    Jerarquía HTF, modelos Mitigation/S2B/B2S/IPDA/CE, riesgo 0.5%/1.0%, parciales y BE)
  - La_Realidad_del_Metodo_Smart_Money_Concepts_unlocked (1).pdf (BOS Real con cuerpo vs
    Fake BOS/LG con mecha, Strong/Weak points, Trading Range Premium/Discount 50%,
    Asia Range Liquidity 19:00 ET hasta Frankfurt 07:00 Europe/London, INF 3 velas,
    4 reglas de validez de OB/Wick, modelos DCE/CE/IPDA y regla 80% Pro-Tendencia / 20% CT)

Diseñado en Python puro (stdlib) con adaptadores transparentes para `pandas.DataFrame`
(incluyendo MultiIndex de yfinance y columnas MT5), garantizando portabilidad total
en servidores ligeros, Windows .venv y GitHub Actions.
"""

from __future__ import annotations

import math
from datetime import date, datetime, time as dt_time, timedelta, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

TZ_UTC = timezone.utc
TZ_NY = ZoneInfo("America/New_York")
TZ_LONDON = ZoneInfo("Europe/London")
TZ_CARACAS = ZoneInfo("America/Caracas")

_RENAME_KEY_ALIASES: dict[str, str] = {
    "open": "Open",
    "<open>": "Open",
    "high": "High",
    "<high>": "High",
    "low": "Low",
    "<low>": "Low",
    "close": "Close",
    "<close>": "Close",
    "volume": "Volume",
    "<tickvol>": "Volume",
    "<vol>": "Volume",
}

_DT_KEY_ALIASES = {"dt", "datetime", "date", "timestamp", "<date>", "time"}


def _parse_dt_utc(raw_dt: Any) -> Optional[datetime]:
    """Convierte datetime, Timestamp, date o string ISO a datetime timezone-aware UTC."""
    if raw_dt is None:
        return None
    if hasattr(raw_dt, "to_pydatetime"):
        try:
            raw_dt = raw_dt.to_pydatetime()
        except Exception:
            return None
    if isinstance(raw_dt, datetime):
        if raw_dt.tzinfo is None:
            return raw_dt.replace(tzinfo=TZ_UTC)
        return raw_dt.astimezone(TZ_UTC)
    if isinstance(raw_dt, date):
        return datetime.combine(raw_dt, dt_time(0, 0), tzinfo=TZ_UTC)

    text = str(raw_dt).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=TZ_UTC)
        return dt.astimezone(TZ_UTC)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:19], fmt).replace(tzinfo=TZ_UTC)
        except ValueError:
            continue
    return None


def _resolve_col_canonical(col_key: Any) -> Optional[str]:
    """Mapea un nombre de columna (o tupla MultiIndex de yfinance) a Open/High/Low/Close/Volume/DT."""
    candidates: list[str] = []
    if isinstance(col_key, tuple):
        for part in col_key:
            text = str(part).strip().lower()
            if text:
                candidates.append(text)
    else:
        text = str(col_key).strip().lower()
        if text:
            candidates.append(text)

    for cand in candidates:
        if cand in _RENAME_KEY_ALIASES:
            return _RENAME_KEY_ALIASES[cand]
    for cand in candidates:
        if cand in _DT_KEY_ALIASES:
            return "DT"
    return None


def _to_finite_float(val: Any) -> Optional[float]:
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(num):
        return None
    return num


def normalize_ohlcv_bars(data: Any) -> list[dict[str, Any]]:
    """Normaliza list[dict] o pandas.DataFrame en lista ordenada ascendente de velas UTC."""
    if data is None:
        return []

    raw_rows: list[dict[str, Any]] = []

    # Adaptador duck-typed para pandas.DataFrame (sin requerir importar pandas)
    if hasattr(data, "iterrows") and hasattr(data, "columns"):
        if getattr(data, "empty", False):
            return []
        col_lookup: dict[str, Any] = {}
        for col in list(data.columns):
            canon = _resolve_col_canonical(col)
            if canon and canon not in col_lookup:
                col_lookup[canon] = col

        for req in ("Open", "High", "Low", "Close"):
            if req not in col_lookup:
                return []

        for idx_val, row in data.iterrows():
            dt_raw = row[col_lookup["DT"]] if "DT" in col_lookup else idx_val
            dt_utc = _parse_dt_utc(dt_raw)
            if dt_utc is None:
                continue
            o = _to_finite_float(row[col_lookup["Open"]])
            h = _to_finite_float(row[col_lookup["High"]])
            l = _to_finite_float(row[col_lookup["Low"]])
            c = _to_finite_float(row[col_lookup["Close"]])
            if None in (o, h, l, c):
                continue
            v = _to_finite_float(row[col_lookup["Volume"]]) if "Volume" in col_lookup else 0.0
            raw_rows.append(
                {
                    "dt": dt_utc,
                    "Open": float(o),
                    "High": float(h),
                    "Low": float(l),
                    "Close": float(c),
                    "Volume": float(v if v is not None else 0.0),
                }
            )
    elif isinstance(data, (list, tuple)):
        for item in data:
            if not isinstance(item, dict):
                continue
            col_lookup = {}
            for key in item.keys():
                canon = _resolve_col_canonical(key)
                if canon and canon not in col_lookup:
                    col_lookup[canon] = key

            if not all(k in col_lookup for k in ("Open", "High", "Low", "Close")):
                continue
            dt_raw = item.get(col_lookup.get("DT", "dt"))
            dt_utc = _parse_dt_utc(dt_raw)
            if dt_utc is None:
                continue
            o = _to_finite_float(item[col_lookup["Open"]])
            h = _to_finite_float(item[col_lookup["High"]])
            l = _to_finite_float(item[col_lookup["Low"]])
            c = _to_finite_float(item[col_lookup["Close"]])
            if None in (o, h, l, c):
                continue
            v = _to_finite_float(item[col_lookup["Volume"]]) if "Volume" in col_lookup else 0.0
            raw_rows.append(
                {
                    "dt": dt_utc,
                    "Open": float(o),
                    "High": float(h),
                    "Low": float(l),
                    "Close": float(c),
                    "Volume": float(v if v is not None else 0.0),
                }
            )
    else:
        return []

    if not raw_rows:
        return []

    deduped: dict[datetime, dict[str, Any]] = {}
    for row in raw_rows:
        deduped[row["dt"]] = row
    return [deduped[dt] for dt in sorted(deduped.keys())]


def _safe_float(val: Any, digits: int = 5) -> Optional[float]:
    num = _to_finite_float(val)
    if num is None:
        return None
    return round(num, digits)


def _format_ts(ts: Any) -> str:
    dt = _parse_dt_utc(ts)
    if dt is not None:
        return dt.strftime("%Y-%m-%d %H:%M UTC")
    return str(ts)


def _decimals_for_symbol(symbol: str, price: Optional[float] = None) -> int:
    sym = (symbol or "").upper()
    if sym == "EURUSD":
        return 5
    if sym == "USDJPY":
        return 3
    if sym in {"XAUUSD", "USTECH100", "DXY"}:
        return 2
    if price is not None and abs(price) < 10:
        return 5
    return 2


def default_liquidity_tolerance(
    symbol: str,
    atr: Optional[float] = None,
    price: Optional[float] = None,
) -> float:
    """Devuelve tolerancia de proximidad a nodos de liquidez adaptada al activo y ATR."""
    if atr is not None and math.isfinite(atr) and atr > 0:
        return max(atr * 0.65, 1e-6)
    sym = (symbol or "").upper()
    if sym == "XAUUSD":
        return 12.0
    if sym == "USTECH100":
        return 50.0
    if sym == "DXY":
        return 0.25
    if sym == "EURUSD":
        return 0.0020
    if sym == "USDJPY":
        return 0.35
    if price and math.isfinite(price) and price > 0:
        return price * 0.0025
    return 50.0


# ---------------------------------------------------------------------------
# 1. Fase 0 y Filtro de Liquidez (estrategia_cuanti.py)
# ---------------------------------------------------------------------------


def calcular_fase_mercado(
    df: Any,
    atr_window: int = 14,
    atr_norm: int = 100,
    ema_window: int = 200,
    slope_lookback: int = 10,
    umbral_slope: float = 0.05,
) -> list[dict[str, Any]]:
    """Calcula régimen de Fase 0 combinando tendencia EMA200 y volatilidad ATR relativo."""
    bars = normalize_ohlcv_bars(df)
    n = len(bars)
    if n == 0:
        return []

    tr_list: list[float] = []
    for i, bar in enumerate(bars):
        hl = bar["High"] - bar["Low"]
        if i == 0:
            tr_list.append(hl)
        else:
            prev_c = bars[i - 1]["Close"]
            hc = abs(bar["High"] - prev_c)
            lc = abs(bar["Low"] - prev_c)
            tr_list.append(max(hl, hc, lc))

    min_p_atr = max(1, min(atr_window, n))
    atr_list: list[Optional[float]] = []
    for i in range(n):
        start_idx = max(0, i - atr_window + 1)
        window_slice = tr_list[start_idx : i + 1]
        if len(window_slice) >= min_p_atr:
            atr_list.append(sum(window_slice) / len(window_slice))
        else:
            atr_list.append(None)

    atr_mean_list: list[Optional[float]] = []
    for i in range(n):
        valid_up_to_i = [v for v in atr_list[: i + 1] if v is not None]
        if not valid_up_to_i:
            atr_mean_list.append(None)
        elif len(valid_up_to_i) >= atr_norm:
            recent = [v for v in atr_list[max(0, i - atr_norm + 1) : i + 1] if v is not None]
            atr_mean_list.append(sum(recent) / len(recent))
        elif len(valid_up_to_i) >= min_p_atr:
            atr_mean_list.append(sum(valid_up_to_i) / len(valid_up_to_i))
        else:
            atr_mean_list.append(None)

    alpha = 2.0 / (ema_window + 1.0)
    ema_list: list[float] = []
    for i, bar in enumerate(bars):
        c = bar["Close"]
        if i == 0:
            ema_list.append(c)
        else:
            ema_list.append(alpha * c + (1.0 - alpha) * ema_list[i - 1])

    out: list[dict[str, Any]] = []
    for i, bar in enumerate(bars):
        atr_v = atr_list[i]
        atr_m = atr_mean_list[i]
        atr_rel: Optional[float] = (
            (atr_v / atr_m) if (atr_v is not None and atr_m is not None and atr_m > 0) else None
        )
        slope: Optional[float] = None
        if i >= slope_lookback and ema_list[i - slope_lookback] != 0:
            prev_ema = ema_list[i - slope_lookback]
            slope = ((ema_list[i] - prev_ema) / prev_ema) * 100.0

        fase = "Indefinido"
        if slope is not None and atr_rel is not None:
            if slope > umbral_slope and atr_rel > 1.0:
                fase = "Alcista Fuerte"
            elif slope > umbral_slope and atr_rel <= 1.0:
                fase = "Alcista Débil"
            elif slope < -umbral_slope and atr_rel > 1.0:
                fase = "Bajista Fuerte"
            elif slope < -umbral_slope and atr_rel <= 1.0:
                fase = "Bajista Débil"
            elif -umbral_slope <= slope <= umbral_slope and atr_rel > 1.0:
                fase = "Rango Alto"
            elif -umbral_slope <= slope <= umbral_slope and atr_rel <= 1.0:
                fase = "Rango Bajo"

        enriched = dict(bar)
        enriched["TR"] = tr_list[i]
        enriched["ATR"] = atr_v
        enriched["ATR_Mean"] = atr_m
        enriched["ATR_Relativo"] = atr_rel
        enriched["EMA200"] = ema_list[i]
        enriched["EMA200_Slope"] = slope
        enriched["Fase_Mercado"] = fase
        out.append(enriched)

    return out


def summarize_fase_mercado(
    df: Any,
    symbol: str = "",
    atr_window: int = 14,
    atr_norm: int = 100,
    ema_window: int = 200,
    slope_lookback: int = 10,
    umbral_slope: float = 0.05,
) -> dict[str, Any]:
    """Devuelve resumen estructurado del último estado de Fase 0."""
    analyzed = calcular_fase_mercado(
        df,
        atr_window=atr_window,
        atr_norm=atr_norm,
        ema_window=ema_window,
        slope_lookback=slope_lookback,
        umbral_slope=umbral_slope,
    )
    if not analyzed:
        return {
            "fase": "Indefinido",
            "ema200": None,
            "ema200_slope": None,
            "atr": None,
            "atr_relativo": None,
            "close": None,
            "trend_bias": "NEUTRO",
            "bars_used": 0,
        }

    last = analyzed[-1]
    fase = str(last.get("Fase_Mercado") or "Indefinido")
    decimals = _decimals_for_symbol(symbol, _safe_float(last.get("Close")))
    if fase.startswith("Alcista"):
        trend_bias = "ALCISTA"
    elif fase.startswith("Bajista"):
        trend_bias = "BAJISTA"
    else:
        trend_bias = "NEUTRO"

    return {
        "fase": fase,
        "trend_bias": trend_bias,
        "ema200": _safe_float(last.get("EMA200"), decimals),
        "ema200_slope": _safe_float(last.get("EMA200_Slope"), 4),
        "atr": _safe_float(last.get("ATR"), max(decimals, 4)),
        "atr_relativo": _safe_float(last.get("ATR_Relativo"), 3),
        "close": _safe_float(last.get("Close"), decimals),
        "bars_used": len(analyzed),
    }


def filtro_liquidez_nodos(
    precio_actual: float,
    niveles_liquidez: list[float],
    tolerancia: float = 50.0,
) -> tuple[bool, Optional[float]]:
    """Valida si precio_actual está dentro de `tolerancia` de alguna piscina de liquidez."""
    p_float = _to_finite_float(precio_actual)
    if p_float is None or not niveles_liquidez:
        return False, None

    best_level: Optional[float] = None
    best_dist = float("inf")
    for lvl in niveles_liquidez:
        f_lvl = _to_finite_float(lvl)
        if f_lvl is None:
            continue
        dist = abs(p_float - f_lvl)
        if dist < best_dist:
            best_dist = dist
            best_level = f_lvl

    if best_level is None:
        return False, None
    return bool(best_dist <= float(tolerancia)), best_level


# ---------------------------------------------------------------------------
# 2. Swings, Tridentes y Estructura HTF (BOS Real vs Fake BOS / LG)
# ---------------------------------------------------------------------------


def detect_swings(df: Any, left: int = 2, right: int = 2) -> list[dict[str, Any]]:
    """Identifica puntos pivote High y Low por mecha extrema."""
    bars = normalize_ohlcv_bars(df)
    n = len(bars)
    if n < left + right + 1:
        return []

    swings: list[dict[str, Any]] = []
    for i in range(left, n - right):
        hi_i = bars[i]["High"]
        lo_i = bars[i]["Low"]

        left_highs = [bars[k]["High"] for k in range(i - left, i)]
        right_highs = [bars[k]["High"] for k in range(i + 1, i + right + 1)]
        left_lows = [bars[k]["Low"] for k in range(i - left, i)]
        right_lows = [bars[k]["Low"] for k in range(i + 1, i + right + 1)]

        is_pivot_high = all(h < hi_i for h in left_highs) and all(h <= hi_i for h in right_highs)
        is_pivot_low = all(l > lo_i for l in left_lows) and all(l >= lo_i for l in right_lows)

        body_hi = max(bars[i]["Open"], bars[i]["Close"])
        body_lo = min(bars[i]["Open"], bars[i]["Close"])
        ts_str = _format_ts(bars[i]["dt"])

        if is_pivot_high:
            swings.append(
                {
                    "type": "HIGH",
                    "index": i,
                    "timestamp": ts_str,
                    "price": hi_i,
                    "body_high": body_hi,
                    "body_low": body_lo,
                }
            )
        if is_pivot_low:
            swings.append(
                {
                    "type": "LOW",
                    "index": i,
                    "timestamp": ts_str,
                    "price": lo_i,
                    "body_high": body_hi,
                    "body_low": body_lo,
                }
            )

    swings.sort(key=lambda item: (item["index"], 0 if item["type"] == "LOW" else 1))
    return swings


def evaluate_tridentes(df: Any, symbol: str = "") -> dict[str, Any]:
    """Evalúa formación de Tridente de 3 velas (Albercas.pdf pp. 40-47)."""
    bars = normalize_ohlcv_bars(df)
    if len(bars) < 3:
        return {
            "signal": "NINGUNO",
            "pattern": "SIN_DATOS",
            "level": None,
            "timestamp": None,
            "locked": False,
            "notes": "Insuficientes velas para evaluar Tridente.",
        }

    decimals = _decimals_for_symbol(symbol, _safe_float(bars[-1]["Close"]))
    tail_start = max(2, len(bars) - 5)

    last_trident: Optional[dict[str, Any]] = None
    for i in range(tail_start, len(bars)):
        c1, c2, c3 = bars[i - 2], bars[i - 1], bars[i]

        bull_sweep = c2["Low"] < c1["Low"] and c2["Low"] <= c3["Low"]
        bull_lock = c3["Close"] > c3["Open"] and c3["Close"] > c2["High"]

        bear_sweep = c2["High"] > c1["High"] and c2["High"] >= c3["High"]
        bear_lock = c3["Close"] < c3["Open"] and c3["Close"] < c2["Low"]

        if bull_sweep and bull_lock:
            last_trident = {
                "signal": "TRIDENTE_ALCISTA",
                "pattern": "Candado de Giro Alcista (3 velas)",
                "level": _safe_float(c2["Low"], decimals),
                "lock_close": _safe_float(c3["Close"], decimals),
                "timestamp": _format_ts(c3["dt"]),
                "locked": True,
                "notes": (
                    f"Vela central barrió mínimo ({_safe_float(c2['Low'], decimals)}) "
                    f"y vela de cierre bloqueó encima de {_safe_float(c2['High'], decimals)}."
                ),
            }
        elif bear_sweep and bear_lock:
            last_trident = {
                "signal": "TRIDENTE_BAJISTA",
                "pattern": "Candado de Giro Bajista (3 velas)",
                "level": _safe_float(c2["High"], decimals),
                "lock_close": _safe_float(c3["Close"], decimals),
                "timestamp": _format_ts(c3["dt"]),
                "locked": True,
                "notes": (
                    f"Vela central barrió máximo ({_safe_float(c2['High'], decimals)}) "
                    f"y vela de cierre bloqueó debajo de {_safe_float(c2['Low'], decimals)}."
                ),
            }

    if last_trident is not None:
        return last_trident

    return {
        "signal": "NINGUNO",
        "pattern": "Sin tridente reciente",
        "level": None,
        "timestamp": _format_ts(bars[-1]["dt"]),
        "locked": False,
        "notes": "No se ha completado formación Tridente de 3 velas en las últimas velas.",
    }


def analyze_htf_structure(
    df: Any,
    symbol: str = "",
    left: int = 2,
    right: int = 2,
) -> dict[str, Any]:
    """Analiza BOS Real (con cuerpo) vs Fake BOS / LG (mecha), Strong/Weak y Trading Range."""
    bars = normalize_ohlcv_bars(df)
    if len(bars) < 6:
        return {
            "bias": "NEUTRO",
            "last_bos": None,
            "last_fake_bos_lg": None,
            "trading_range": {
                "established": False,
                "erl_high": None,
                "erl_low": None,
                "equilibrium_50": None,
                "zone": "EQUILIBRIUM",
                "position_pct": 50.0,
            },
            "strong_point": None,
            "weak_point": None,
            "swings_count": 0,
        }

    swings = detect_swings(bars, left=left, right=right)
    decimals = _decimals_for_symbol(symbol, _safe_float(bars[-1]["Close"]))

    swing_highs = [s for s in swings if s["type"] == "HIGH"]
    swing_lows = [s for s in swings if s["type"] == "LOW"]

    last_bos: Optional[dict[str, Any]] = None
    last_fake_lg: Optional[dict[str, Any]] = None
    active_high: Optional[dict[str, Any]] = None
    active_low: Optional[dict[str, Any]] = None
    swing_by_idx: dict[int, list[dict[str, Any]]] = {}
    for sw in swings:
        swing_by_idx.setdefault(sw["index"], []).append(sw)

    bull_bos_broken_highs: set[int] = set()
    bear_bos_broken_lows: set[int] = set()
    direction_events: list[str] = []

    for i, bar in enumerate(bars):
        close_p = bar["Close"]
        high_p = bar["High"]
        low_p = bar["Low"]
        ts_str = _format_ts(bar["dt"])

        if active_high is not None and active_high["index"] not in bull_bos_broken_highs:
            ref_price = active_high["price"]
            if close_p > ref_price:
                last_bos = {
                    "type": "BOS_ALCISTA",
                    "break_kind": "BOS_REAL_CUERPO",
                    "level": _safe_float(ref_price, decimals),
                    "close": _safe_float(close_p, decimals),
                    "timestamp": ts_str,
                    "origin_timestamp": active_high["timestamp"],
                }
                bull_bos_broken_highs.add(active_high["index"])
                direction_events.append("ALCISTA")
            elif high_p > ref_price and close_p <= ref_price:
                last_fake_lg = {
                    "type": "FAKE_BOS_LG_BAJISTA",
                    "break_kind": "MECHA_LG",
                    "level": _safe_float(ref_price, decimals),
                    "wick": _safe_float(high_p, decimals),
                    "close": _safe_float(close_p, decimals),
                    "timestamp": ts_str,
                }

        if active_low is not None and active_low["index"] not in bear_bos_broken_lows:
            ref_price = active_low["price"]
            if close_p < ref_price:
                last_bos = {
                    "type": "BOS_BAJISTA",
                    "break_kind": "BOS_REAL_CUERPO",
                    "level": _safe_float(ref_price, decimals),
                    "close": _safe_float(close_p, decimals),
                    "timestamp": ts_str,
                    "origin_timestamp": active_low["timestamp"],
                }
                bear_bos_broken_lows.add(active_low["index"])
                direction_events.append("BAJISTA")
            elif low_p < ref_price and close_p >= ref_price:
                last_fake_lg = {
                    "type": "FAKE_BOS_LG_ALCISTA",
                    "break_kind": "MECHA_LG",
                    "level": _safe_float(ref_price, decimals),
                    "wick": _safe_float(low_p, decimals),
                    "close": _safe_float(close_p, decimals),
                    "timestamp": ts_str,
                }

        confirm_idx = i - right
        if confirm_idx in swing_by_idx:
            for sw in swing_by_idx[confirm_idx]:
                if sw["type"] == "HIGH":
                    active_high = sw
                else:
                    active_low = sw

    if direction_events:
        bias = direction_events[-1]
    else:
        bias = "ALCISTA" if bars[-1]["Close"] >= bars[0]["Close"] else "BAJISTA"

    recent_highs = swing_highs[-4:] if swing_highs else []
    recent_lows = swing_lows[-4:] if swing_lows else []

    if recent_highs and recent_lows:
        erl_high = max(s["price"] for s in recent_highs[-2:])
        erl_low = min(s["price"] for s in recent_lows[-2:])
        established = last_bos is not None
    else:
        look_bars = bars[-40:]
        erl_high = max(b["High"] for b in look_bars)
        erl_low = min(b["Low"] for b in look_bars)
        established = False

    if erl_high <= erl_low:
        look_bars = bars[-20:]
        erl_high = max(b["High"] for b in look_bars)
        erl_low = min(b["Low"] for b in look_bars)

    eq_50 = (erl_high + erl_low) / 2.0 if erl_high > erl_low else erl_high
    curr_close = bars[-1]["Close"]
    span = erl_high - erl_low
    pos_pct = ((curr_close - erl_low) / span) * 100.0 if span > 0 else 50.0
    if pos_pct > 52.0:
        zone = "PREMIUM"
    elif pos_pct < 48.0:
        zone = "DISCOUNT"
    else:
        zone = "EQUILIBRIUM"

    if bias == "ALCISTA":
        strong_point = {"role": "Strong Low", "price": _safe_float(erl_low, decimals)}
        weak_point = {"role": "Weak High", "price": _safe_float(erl_high, decimals)}
    elif bias == "BAJISTA":
        strong_point = {"role": "Strong High", "price": _safe_float(erl_high, decimals)}
        weak_point = {"role": "Weak Low", "price": _safe_float(erl_low, decimals)}
    else:
        strong_point = {"role": "Rango Low", "price": _safe_float(erl_low, decimals)}
        weak_point = {"role": "Rango High", "price": _safe_float(erl_high, decimals)}

    return {
        "bias": bias,
        "last_bos": last_bos,
        "last_fake_bos_lg": last_fake_lg,
        "trading_range": {
            "established": bool(established),
            "erl_high": _safe_float(erl_high, decimals),
            "erl_low": _safe_float(erl_low, decimals),
            "equilibrium_50": _safe_float(eq_50, decimals),
            "zone": zone,
            "position_pct": round(pos_pct, 1),
        },
        "strong_point": strong_point,
        "weak_point": weak_point,
        "swings_count": len(swings),
    }


# ---------------------------------------------------------------------------
# 3. Albercas de Liquidez (Mensual, Semanal, Diaria, Asia ARL + Frankfurt, EQH/EQL)
# ---------------------------------------------------------------------------


def _extract_asia_london_ranges(
    intraday_bars: list[dict[str, Any]],
    decimals: int,
) -> tuple[Optional[dict[str, Any]], Optional[dict[str, Any]]]:
    """Calcula Asia Range Liquidity (19:00 ET hasta apertura Frankfurt 07:00 Europe/London) y Londres."""
    if not intraday_bars:
        return None, None

    asia_rows_by_key: dict[str, list[dict[str, Any]]] = {}
    london_rows_by_key: dict[str, list[dict[str, Any]]] = {}

    for bar in intraday_bars:
        dt_ny = bar["dt"].astimezone(TZ_NY)
        dt_lon = bar["dt"].astimezone(TZ_LONDON)
        t_ny = dt_ny.time()
        d_ny = dt_ny.date()
        t_lon = dt_lon.time()
        d_lon = dt_lon.date()

        # ARL: desde 19:00 America/New_York hasta < 07:00 Europe/London (Frankfurt = 1h antes de Londres)
        if t_ny >= dt_time(19, 0):
            session_date = (d_ny + timedelta(days=1)).isoformat()
            asia_rows_by_key.setdefault(session_date, []).append(bar)
        elif t_lon < dt_time(7, 0):
            session_date = d_lon.isoformat()
            asia_rows_by_key.setdefault(session_date, []).append(bar)

        # Londres: 08:00 Europe/London hasta pre-NY 08:00 ET
        if t_lon >= dt_time(8, 0) and t_ny < dt_time(8, 0):
            london_rows_by_key.setdefault(d_lon.isoformat(), []).append(bar)

    arl_info: Optional[dict[str, Any]] = None
    if asia_rows_by_key:
        latest_key = sorted(asia_rows_by_key.keys())[-1]
        sub = asia_rows_by_key[latest_key]
        hi = max(b["High"] for b in sub)
        lo = min(b["Low"] for b in sub)
        arl_info = {
            "session_date": latest_key,
            "high": _safe_float(hi, decimals),
            "low": _safe_float(lo, decimals),
            "mid": _safe_float((hi + lo) / 2.0, decimals),
            "open": _safe_float(sub[0]["Open"], decimals),
            "bars": len(sub),
            "window": "19:00 America/New_York -> 07:00 Europe/London (Frankfurt)",
        }

    lon_info: Optional[dict[str, Any]] = None
    if london_rows_by_key:
        latest_lon = sorted(london_rows_by_key.keys())[-1]
        sub = london_rows_by_key[latest_lon]
        hi = max(b["High"] for b in sub)
        lo = min(b["Low"] for b in sub)
        lon_info = {
            "session_date": latest_lon,
            "high": _safe_float(hi, decimals),
            "low": _safe_float(lo, decimals),
            "open": _safe_float(sub[0]["Open"], decimals),
            "bars": len(sub),
            "window": "08:00 Europe/London -> 08:00 America/New_York",
        }

    return arl_info, lon_info


def compute_liquidity_pools(
    df_daily: Any,
    df_intraday: Any = None,
    symbol: str = "",
) -> dict[str, Any]:
    """Calcula Albercas de Liquidez por mecha extrema (PMH/PML, PWH/PWL, PDH/PDL, ARL, EQH/EQL)."""
    daily = normalize_ohlcv_bars(df_daily)
    intraday = normalize_ohlcv_bars(df_intraday)

    ref_close = (
        _safe_float(intraday[-1]["Close"])
        if intraday
        else (_safe_float(daily[-1]["Close"]) if daily else None)
    )
    decimals = _decimals_for_symbol(symbol, ref_close)

    pools: dict[str, Any] = {
        "pmh": None,
        "pml": None,
        "cmh": None,
        "cml": None,
        "pwh": None,
        "pwl": None,
        "cwh": None,
        "cwl": None,
        "pdh": None,
        "pdl": None,
        "today_high": None,
        "today_low": None,
        "arl": None,
        "arl_h": None,
        "arl_l": None,
        "london": None,
        "lon_h": None,
        "lon_l": None,
        "eqh": [],
        "eql": [],
        "named_high_pools": {},
        "named_low_pools": {},
        "all_levels": [],
    }

    if daily:
        by_month: dict[str, list[dict[str, Any]]] = {}
        by_week: dict[str, list[dict[str, Any]]] = {}
        by_date: dict[str, list[dict[str, Any]]] = {}

        for bar in daily:
            dt_ny = bar["dt"].astimezone(TZ_NY)
            m_key = f"{dt_ny.year:04d}-{dt_ny.month:02d}"
            iso_y, iso_w, _ = dt_ny.isocalendar()
            w_key = f"{iso_y:04d}-W{iso_w:02d}"
            d_key = dt_ny.date().isoformat()
            by_month.setdefault(m_key, []).append(bar)
            by_week.setdefault(w_key, []).append(bar)
            by_date.setdefault(d_key, []).append(bar)

        months = sorted(by_month.keys())
        if len(months) >= 2:
            prev_m = by_month[months[-2]]
            pools["pmh"] = _safe_float(max(b["High"] for b in prev_m), decimals)
            pools["pml"] = _safe_float(min(b["Low"] for b in prev_m), decimals)
        curr_m = by_month[months[-1]]
        pools["cmh"] = _safe_float(max(b["High"] for b in curr_m), decimals)
        pools["cml"] = _safe_float(min(b["Low"] for b in curr_m), decimals)

        weeks = sorted(by_week.keys())
        if len(weeks) >= 2:
            prev_w = by_week[weeks[-2]]
            pools["pwh"] = _safe_float(max(b["High"] for b in prev_w), decimals)
            pools["pwl"] = _safe_float(min(b["Low"] for b in prev_w), decimals)
        curr_w = by_week[weeks[-1]]
        pools["cwh"] = _safe_float(max(b["High"] for b in curr_w), decimals)
        pools["cwl"] = _safe_float(min(b["Low"] for b in curr_w), decimals)

        dates = sorted(by_date.keys())
        if len(dates) >= 2:
            prev_d = by_date[dates[-2]]
            pools["pdh"] = _safe_float(max(b["High"] for b in prev_d), decimals)
            pools["pdl"] = _safe_float(min(b["Low"] for b in prev_d), decimals)
        curr_d = by_date[dates[-1]]
        pools["today_high"] = _safe_float(max(b["High"] for b in curr_d), decimals)
        pools["today_low"] = _safe_float(min(b["Low"] for b in curr_d), decimals)

    if intraday:
        arl_info, lon_info = _extract_asia_london_ranges(intraday, decimals=decimals)
        pools["arl"] = arl_info
        pools["london"] = lon_info
        if arl_info:
            pools["arl_h"] = arl_info["high"]
            pools["arl_l"] = arl_info["low"]
        if lon_info:
            pools["lon_h"] = lon_info["high"]
            pools["lon_l"] = lon_info["low"]

    cluster_source = (intraday[-140:] if len(intraday) >= 20 else daily[-140:])
    if cluster_source:
        swings = detect_swings(cluster_source, left=2, right=2)
        atr_res = summarize_fase_mercado(cluster_source, symbol=symbol)
        atr_val = atr_res.get("atr")
        eq_tol = (atr_val * 0.25) if (atr_val and atr_val > 0) else (
            float(ref_close) * 0.0008 if ref_close else 1.0
        )

        high_sw = [s for s in swings if s["type"] == "HIGH"][-8:]
        low_sw = [s for s in swings if s["type"] == "LOW"][-8:]

        eqh_vals: list[float] = []
        for idx_a in range(len(high_sw)):
            for idx_b in range(idx_a + 1, len(high_sw)):
                p1, p2 = high_sw[idx_a]["price"], high_sw[idx_b]["price"]
                if abs(p1 - p2) <= eq_tol:
                    avg_lvl = _safe_float(max(p1, p2), decimals)
                    if avg_lvl is not None and not any(abs(avg_lvl - e) <= eq_tol for e in eqh_vals):
                        eqh_vals.append(avg_lvl)

        eql_vals: list[float] = []
        for idx_a in range(len(low_sw)):
            for idx_b in range(idx_a + 1, len(low_sw)):
                p1, p2 = low_sw[idx_a]["price"], low_sw[idx_b]["price"]
                if abs(p1 - p2) <= eq_tol:
                    avg_lvl = _safe_float(min(p1, p2), decimals)
                    if avg_lvl is not None and not any(abs(avg_lvl - e) <= eq_tol for e in eql_vals):
                        eql_vals.append(avg_lvl)

        pools["eqh"] = eqh_vals[:3]
        pools["eql"] = eql_vals[:3]

    high_map = {
        k: pools[k]
        for k in ("pmh", "pwh", "pdh", "arl_h", "lon_h")
        if pools.get(k) is not None
    }
    for idx_eq, val in enumerate(pools["eqh"], start=1):
        high_map[f"eqh_{idx_eq}"] = val

    low_map = {
        k: pools[k]
        for k in ("pml", "pwl", "pdl", "arl_l", "lon_l")
        if pools.get(k) is not None
    }
    for idx_eq, val in enumerate(pools["eql"], start=1):
        low_map[f"eql_{idx_eq}"] = val

    pools["named_high_pools"] = high_map
    pools["named_low_pools"] = low_map
    pools["all_levels"] = sorted(set(list(high_map.values()) + list(low_map.values())))
    return pools


# ---------------------------------------------------------------------------
# 4. Detección de Barridos (LG vs Cuerpo) y Jerarquía HTF
# ---------------------------------------------------------------------------


def detect_liquidity_sweeps(
    df_intraday: Any,
    pools: dict[str, Any],
    df_daily: Any = None,
    symbol: str = "",
) -> dict[str, Any]:
    """Detecta tomas de liquidez (LG con mecha vs ruptura con cuerpo) y jerarquía HTF."""
    intraday = normalize_ohlcv_bars(df_intraday)
    daily = normalize_ohlcv_bars(df_daily)
    ref_close = (
        _safe_float(intraday[-1]["Close"])
        if intraday
        else (_safe_float(daily[-1]["Close"]) if daily else None)
    )
    decimals = _decimals_for_symbol(symbol, ref_close)

    high_pools = dict(pools.get("named_high_pools") or {})
    low_pools = dict(pools.get("named_low_pools") or {})

    sweeps_bullish: list[dict[str, Any]] = []
    sweeps_bearish: list[dict[str, Any]] = []
    body_breaks: list[dict[str, Any]] = []

    recent_intra = intraday[-24:]
    if recent_intra:
        for name, level in low_pools.items():
            if level is None:
                continue
            lvl = float(level)
            for bar in recent_intra:
                low_v = bar["Low"]
                close_v = bar["Close"]
                if low_v < lvl and close_v > lvl:
                    sweeps_bullish.append(
                        {
                            "pool": name.upper(),
                            "level": _safe_float(lvl, decimals),
                            "wick": _safe_float(low_v, decimals),
                            "close": _safe_float(close_v, decimals),
                            "timestamp": _format_ts(bar["dt"]),
                            "kind": "LG_MECHA_ALCISTA",
                        }
                    )
                elif close_v < lvl and bar["Open"] >= lvl:
                    body_breaks.append(
                        {
                            "pool": name.upper(),
                            "level": _safe_float(lvl, decimals),
                            "close": _safe_float(close_v, decimals),
                            "timestamp": _format_ts(bar["dt"]),
                            "kind": "RUPTURA_CUERPO_BAJISTA",
                        }
                    )

        for name, level in high_pools.items():
            if level is None:
                continue
            lvl = float(level)
            for bar in recent_intra:
                high_v = bar["High"]
                close_v = bar["Close"]
                if high_v > lvl and close_v < lvl:
                    sweeps_bearish.append(
                        {
                            "pool": name.upper(),
                            "level": _safe_float(lvl, decimals),
                            "wick": _safe_float(high_v, decimals),
                            "close": _safe_float(close_v, decimals),
                            "timestamp": _format_ts(bar["dt"]),
                            "kind": "LG_MECHA_BAJISTA",
                        }
                    )
                elif close_v > lvl and bar["Open"] <= lvl:
                    body_breaks.append(
                        {
                            "pool": name.upper(),
                            "level": _safe_float(lvl, decimals),
                            "close": _safe_float(close_v, decimals),
                            "timestamp": _format_ts(bar["dt"]),
                            "kind": "RUPTURA_CUERPO_ALCISTA",
                        }
                    )

    htf_swept_lows: list[dict[str, Any]] = []
    htf_swept_highs: list[dict[str, Any]] = []
    recent_daily = daily[-5:]
    if recent_daily:
        for name in ("pwl", "pml"):
            lvl = pools.get(name)
            if lvl is None:
                continue
            f_lvl = float(lvl)
            for bar in recent_daily:
                if bar["Low"] < f_lvl and bar["Close"] > f_lvl:
                    htf_swept_lows.append(
                        {"pool": name.upper(), "level": _safe_float(f_lvl, decimals), "timestamp": _format_ts(bar["dt"])}
                    )
                    break
        for name in ("pwh", "pmh"):
            lvl = pools.get(name)
            if lvl is None:
                continue
            f_lvl = float(lvl)
            for bar in recent_daily:
                if bar["High"] > f_lvl and bar["Close"] < f_lvl:
                    htf_swept_highs.append(
                        {"pool": name.upper(), "level": _safe_float(f_lvl, decimals), "timestamp": _format_ts(bar["dt"])}
                    )
                    break

    def _latest_by_pool(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        seen: dict[str, dict[str, Any]] = {}
        for item in items:
            seen[item["pool"]] = item
        return list(seen.values())

    sweeps_bullish = _latest_by_pool(sweeps_bullish)
    sweeps_bearish = _latest_by_pool(sweeps_bearish)
    body_breaks = _latest_by_pool(body_breaks)

    if not sweeps_bullish and recent_daily and pools.get("pdl") is not None:
        pdl = float(pools["pdl"])
        last_d = recent_daily[-1]
        if last_d["Low"] < pdl and last_d["Close"] > pdl:
            sweeps_bullish.append(
                {
                    "pool": "PDL",
                    "level": _safe_float(pdl, decimals),
                    "wick": _safe_float(last_d["Low"], decimals),
                    "close": _safe_float(last_d["Close"], decimals),
                    "timestamp": _format_ts(last_d["dt"]),
                    "kind": "LG_MECHA_ALCISTA",
                }
            )
    if not sweeps_bearish and recent_daily and pools.get("pdh") is not None:
        pdh = float(pools["pdh"])
        last_d = recent_daily[-1]
        if last_d["High"] > pdh and last_d["Close"] < pdh:
            sweeps_bearish.append(
                {
                    "pool": "PDH",
                    "level": _safe_float(pdh, decimals),
                    "wick": _safe_float(last_d["High"], decimals),
                    "close": _safe_float(last_d["Close"], decimals),
                    "timestamp": _format_ts(last_d["dt"]),
                    "kind": "LG_MECHA_BAJISTA",
                }
            )

    minor_highs = {"PDH", "ARL_H", "LON_H", "EQH_1", "EQH_2", "EQH_3"}
    minor_lows = {"PDL", "ARL_L", "LON_L", "EQL_1", "EQL_2", "EQL_3"}

    has_minor_bear = any(s["pool"] in minor_highs for s in sweeps_bearish)
    has_minor_bull = any(s["pool"] in minor_lows for s in sweeps_bullish)

    htf_hierarchy_conflict = False
    htf_hierarchy_warning: Optional[str] = None
    dominant_sweep_direction = "NINGUNA"

    if htf_swept_lows and has_minor_bear and not htf_swept_highs:
        htf_hierarchy_conflict = True
        htf_names = "/".join(x["pool"] for x in htf_swept_lows)
        minor_list = ", ".join(s["pool"] for s in sweeps_bearish if s["pool"] in minor_highs)
        htf_hierarchy_warning = (
            f"ALERTA JERARQUÍA HTF: Liquidez mayor {htf_names} fue barrida al alza recientemente; "
            f"evitar cortos contra-tendencia en LPs menores ({minor_list})."
        )
        dominant_sweep_direction = "ALCISTA"
    elif htf_swept_highs and has_minor_bull and not htf_swept_lows:
        htf_hierarchy_conflict = True
        htf_names = "/".join(x["pool"] for x in htf_swept_highs)
        minor_list = ", ".join(s["pool"] for s in sweeps_bullish if s["pool"] in minor_lows)
        htf_hierarchy_warning = (
            f"ALERTA JERARQUÍA HTF: Liquidez mayor {htf_names} fue barrida a la baja recientemente; "
            f"evitar largos contra-tendencia en LPs menores ({minor_list})."
        )
        dominant_sweep_direction = "BAJISTA"
    else:
        if sweeps_bullish and not sweeps_bearish:
            dominant_sweep_direction = "ALCISTA"
        elif sweeps_bearish and not sweeps_bullish:
            dominant_sweep_direction = "BAJISTA"
        elif sweeps_bullish and sweeps_bearish:
            dominant_sweep_direction = (
                "ALCISTA" if sweeps_bullish[-1]["timestamp"] >= sweeps_bearish[-1]["timestamp"] else "BAJISTA"
            )
        elif htf_swept_lows and not htf_swept_highs:
            dominant_sweep_direction = "ALCISTA"
        elif htf_swept_highs and not htf_swept_lows:
            dominant_sweep_direction = "BAJISTA"

    return {
        "sweeps_bullish": sweeps_bullish,
        "sweeps_bearish": sweeps_bearish,
        "body_breaks": body_breaks,
        "htf_swept_lows": htf_swept_lows,
        "htf_swept_highs": htf_swept_highs,
        "htf_hierarchy_conflict": htf_hierarchy_conflict,
        "htf_hierarchy_warning": htf_hierarchy_warning,
        "dominant_sweep_direction": dominant_sweep_direction,
    }


# ---------------------------------------------------------------------------
# 5. Ineficiencias (INF / FVG 3 velas) y Order Blocks Vírgenes (4 Reglas)
# ---------------------------------------------------------------------------


def detect_inefficiencies_fvg(
    df: Any,
    symbol: str = "",
    max_items: int = 4,
) -> dict[str, Any]:
    """Detecta Ineficiencias (FVG) de 3 velas no mitigadas (SmartMoney.pdf p. 63)."""
    bars = normalize_ohlcv_bars(df)
    n = len(bars)
    if n < 3:
        return {"bullish": [], "bearish": []}

    decimals = _decimals_for_symbol(symbol, _safe_float(bars[-1]["Close"]))
    bullish_list: list[dict[str, Any]] = []
    bearish_list: list[dict[str, Any]] = []

    for i in range(2, n):
        # Bullish INF: Low[i] > High[i-2]
        if bars[i]["Low"] > bars[i - 2]["High"]:
            gap_low = bars[i - 2]["High"]
            gap_high = bars[i]["Low"]
            sub_lows = [bars[k]["Low"] for k in range(i + 1, n)]
            mitigated = bool(sub_lows and min(sub_lows) <= gap_low)
            if not mitigated:
                bullish_list.append(
                    {
                        "type": "INF_ALCISTA",
                        "low": _safe_float(gap_low, decimals),
                        "high": _safe_float(gap_high, decimals),
                        "mid_50": _safe_float((gap_low + gap_high) / 2.0, decimals),
                        "timestamp": _format_ts(bars[i - 1]["dt"]),
                        "virgin": True,
                    }
                )
        # Bearish INF: High[i] < Low[i-2]
        if bars[i]["High"] < bars[i - 2]["Low"]:
            gap_low = bars[i]["High"]
            gap_high = bars[i - 2]["Low"]
            sub_highs = [bars[k]["High"] for k in range(i + 1, n)]
            mitigated = bool(sub_highs and max(sub_highs) >= gap_high)
            if not mitigated:
                bearish_list.append(
                    {
                        "type": "INF_BAJISTA",
                        "low": _safe_float(gap_low, decimals),
                        "high": _safe_float(gap_high, decimals),
                        "mid_50": _safe_float((gap_low + gap_high) / 2.0, decimals),
                        "timestamp": _format_ts(bars[i - 1]["dt"]),
                        "virgin": True,
                    }
                )

    return {
        "bullish": bullish_list[-max_items:][::-1],
        "bearish": bearish_list[-max_items:][::-1],
    }


def detect_order_blocks(
    df: Any,
    symbol: str = "",
    max_items: int = 3,
) -> dict[str, Any]:
    """Detecta Order Blocks válidos (SmartMoney.pdf pp. 67-76): virgen, causa impulso/INF y no mitigado."""
    bars = normalize_ohlcv_bars(df)
    n = len(bars)
    if n < 6:
        return {"bullish": [], "bearish": []}

    decimals = _decimals_for_symbol(symbol, _safe_float(bars[-1]["Close"]))
    enriched = calcular_fase_mercado(bars)

    bullish_obs: list[dict[str, Any]] = []
    bearish_obs: list[dict[str, Any]] = []

    for i in range(1, n - 2):
        atr_raw = enriched[i].get("ATR")
        atr_here = (
            float(atr_raw)
            if (atr_raw is not None and math.isfinite(float(atr_raw)) and float(atr_raw) > 0)
            else abs(bars[i]["High"] - bars[i]["Low"])
        )
        sweep_prev = bars[i]["Low"] <= bars[i - 1]["Low"]
        sweep_high_prev = bars[i]["High"] >= bars[i - 1]["High"]

        is_bear_candle = bars[i]["Close"] < bars[i]["Open"]
        has_bull_displacement = bars[i + 1]["Close"] > bars[i]["High"] or (
            i + 2 < n and bars[i + 2]["Low"] > bars[i]["High"]
        )
        if is_bear_candle and has_bull_displacement and (bars[i + 1]["Close"] - bars[i]["Low"]) >= max(atr_here * 0.7, 1e-9):
            open_entry = bars[i]["Open"]
            eq_50 = (bars[i]["High"] + bars[i]["Low"]) / 2.0
            inv_low = bars[i]["Low"]
            sub_lows = [bars[k]["Low"] for k in range(i + 2, n)]
            invalidated = bool(sub_lows and min(sub_lows) < inv_low)
            touched_open = bool(sub_lows and min(sub_lows) <= open_entry)
            if not invalidated:
                bullish_obs.append(
                    {
                        "type": "OB_ALCISTA",
                        "open_entry": _safe_float(open_entry, decimals),
                        "eq_50": _safe_float(eq_50, decimals),
                        "invalidation": _safe_float(inv_low, decimals),
                        "high": _safe_float(bars[i]["High"], decimals),
                        "low": _safe_float(inv_low, decimals),
                        "timestamp": _format_ts(bars[i]["dt"]),
                        "virgin": not touched_open,
                        "swept_prior": bool(sweep_prev),
                        "classification": "Extremo" if sweep_prev else "Decisional",
                    }
                )

        is_bull_candle = bars[i]["Close"] > bars[i]["Open"]
        has_bear_displacement = bars[i + 1]["Close"] < bars[i]["Low"] or (
            i + 2 < n and bars[i + 2]["High"] < bars[i]["Low"]
        )
        if is_bull_candle and has_bear_displacement and (bars[i]["High"] - bars[i + 1]["Close"]) >= max(atr_here * 0.7, 1e-9):
            open_entry = bars[i]["Open"]
            eq_50 = (bars[i]["High"] + bars[i]["Low"]) / 2.0
            inv_high = bars[i]["High"]
            sub_highs = [bars[k]["High"] for k in range(i + 2, n)]
            invalidated = bool(sub_highs and max(sub_highs) > inv_high)
            touched_open = bool(sub_highs and max(sub_highs) >= open_entry)
            if not invalidated:
                bearish_obs.append(
                    {
                        "type": "OB_BAJISTA",
                        "open_entry": _safe_float(open_entry, decimals),
                        "eq_50": _safe_float(eq_50, decimals),
                        "invalidation": _safe_float(inv_high, decimals),
                        "high": _safe_float(inv_high, decimals),
                        "low": _safe_float(bars[i]["Low"], decimals),
                        "timestamp": _format_ts(bars[i]["dt"]),
                        "virgin": not touched_open,
                        "swept_prior": bool(sweep_high_prev),
                        "classification": "Extremo" if sweep_high_prev else "Decisional",
                    }
                )

    return {
        "bullish": [ob for ob in bullish_obs if ob["virgin"]][-max_items:][::-1]
        or bullish_obs[-max_items:][::-1],
        "bearish": [ob for ob in bearish_obs if ob["virgin"]][-max_items:][::-1]
        or bearish_obs[-max_items:][::-1],
    }


# ---------------------------------------------------------------------------
# 6. Confirmación LTF (Modelos DCE, CE, IPDA, S2B/B2S) y Síntesis Final
# ---------------------------------------------------------------------------


def _count_ltf_breaks(bars_ltf: list[dict[str, Any]]) -> dict[str, int]:
    """Cuenta rupturas estructurales recientes (iBOS/BOS) en las últimas velas LTF."""
    recent = bars_ltf[-36:]
    if len(recent) < 6:
        return {"bull_breaks": 0, "bear_breaks": 0}

    swings = detect_swings(recent, left=1, right=1)
    bull_breaks = 0
    bear_breaks = 0
    broken_h: set[int] = set()
    broken_l: set[int] = set()

    for sw in swings:
        idx = sw["index"]
        lvl = sw["price"]
        later_closes = [recent[k]["Close"] for k in range(idx + 1, len(recent))]
        if sw["type"] == "HIGH" and idx not in broken_h and any(c > lvl for c in later_closes):
            bull_breaks += 1
            broken_h.add(idx)
        elif sw["type"] == "LOW" and idx not in broken_l and any(c < lvl for c in later_closes):
            bear_breaks += 1
            broken_l.add(idx)
    return {"bull_breaks": bull_breaks, "bear_breaks": bear_breaks}


def detect_ltf_confirmation(
    df_m5: Any,
    df_m15: Any,
    pools: dict[str, Any],
    sweeps: dict[str, Any],
    htf_bias: str,
    symbol: str = "",
) -> dict[str, Any]:
    """Evalúa modelos de entrada DCE, CE, IPDA, S2B/B2S o ESPERAR en LTF (M5/M15)."""
    m5 = normalize_ohlcv_bars(df_m5)
    m15 = normalize_ohlcv_bars(df_m15)
    ltf_primary = m5 if len(m5) >= 12 else m15

    if not ltf_primary:
        return {
            "model": "ESPERAR",
            "direction": "NEUTRO",
            "reason": "Sin datos intradía LTF suficientes.",
            "poi": None,
            "inf": None,
            "tridente": {"signal": "NINGUNO", "locked": False},
        }

    ref_m15 = m15 if m15 else ltf_primary
    infs_m15 = detect_inefficiencies_fvg(ref_m15, symbol=symbol)
    infs_m5 = detect_inefficiencies_fvg(ltf_primary, symbol=symbol)
    obs_m15 = detect_order_blocks(ref_m15, symbol=symbol)
    obs_m5 = detect_order_blocks(ltf_primary, symbol=symbol)
    tridente = evaluate_tridentes(ref_m15, symbol=symbol)

    breaks_m5 = _count_ltf_breaks(ltf_primary[-24:])
    breaks_m15 = _count_ltf_breaks(m15[-24:]) if m15 else {"bull_breaks": 0, "bear_breaks": 0}

    sweep_dir = sweeps.get("dominant_sweep_direction", "NINGUNA")
    has_bull_sweep = bool(sweeps.get("sweeps_bullish") or sweeps.get("htf_swept_lows"))
    has_bear_sweep = bool(sweeps.get("sweeps_bearish") or sweeps.get("htf_swept_highs"))

    bull_infs = infs_m15["bullish"] or infs_m5["bullish"]
    bear_infs = infs_m15["bearish"] or infs_m5["bearish"]
    bull_obs = (
        [ob for ob in (obs_m15["bullish"] + obs_m5["bullish"]) if ob.get("virgin")]
        or obs_m15["bullish"]
        or obs_m5["bullish"]
    )
    bear_obs = (
        [ob for ob in (obs_m15["bearish"] + obs_m5["bearish"]) if ob.get("virgin")]
        or obs_m15["bearish"]
        or obs_m5["bearish"]
    )

    if sweeps.get("htf_hierarchy_conflict"):
        return {
            "model": "ESPERAR",
            "direction": "NEUTRO",
            "reason": sweeps.get("htf_hierarchy_warning") or "Conflicto de jerarquía HTF.",
            "poi": bull_obs[0] if bull_obs else (bear_obs[0] if bear_obs else None),
            "inf": bull_infs[0] if bull_infs else (bear_infs[0] if bear_infs else None),
            "tridente": tridente,
        }

    candidate_dir = "NEUTRO"
    if sweep_dir in {"ALCISTA", "BAJISTA"}:
        candidate_dir = sweep_dir
    elif has_bull_sweep and not has_bear_sweep:
        candidate_dir = "ALCISTA"
    elif has_bear_sweep and not has_bull_sweep:
        candidate_dir = "BAJISTA"
    elif tridente.get("signal") == "TRIDENTE_ALCISTA" and bull_obs:
        candidate_dir = "ALCISTA"
    elif tridente.get("signal") == "TRIDENTE_BAJISTA" and bear_obs:
        candidate_dir = "BAJISTA"

    if candidate_dir == "ALCISTA" and has_bull_sweep:
        total_breaks = breaks_m5["bull_breaks"] + breaks_m15["bull_breaks"]
        poi = bull_obs[0] if bull_obs else None
        inf = bull_infs[0] if bull_infs else None
        if total_breaks >= 2 and (poi is not None or inf is not None):
            model = "DCE"
            reason = f"Sweep alcista + Doble confirmación iBOS/BOS LTF ({total_breaks} rupturas) + POI virgen."
        elif total_breaks >= 1 and (poi is not None or inf is not None):
            model = "CE"
            reason = "Sweep alcista + Confirmación BOS/CDC en LTF con POI/INF válido."
        elif inf is not None:
            model = "IPDA"
            reason = "Sweep alcista + Ineficiencia contraria (INF) creada antes de BOS (entrada anticipada 0.5%)."
        elif poi is not None and tridente.get("signal") == "TRIDENTE_ALCISTA":
            model = "B2S"
            reason = "Sweep alcista + Tridente alcista y OB Buy-to-Sell sin mitigar."
        else:
            model = "ESPERAR"
            reason = "Barrido alcista detectado, esperando confirmación CDC/BOS o INF en LTF."
        return {
            "model": model,
            "direction": "COMPRA" if model != "ESPERAR" else "NEUTRO",
            "reason": reason,
            "poi": poi,
            "inf": inf,
            "tridente": tridente,
        }

    if candidate_dir == "BAJISTA" and has_bear_sweep:
        total_breaks = breaks_m5["bear_breaks"] + breaks_m15["bear_breaks"]
        poi = bear_obs[0] if bear_obs else None
        inf = bear_infs[0] if bear_infs else None
        if total_breaks >= 2 and (poi is not None or inf is not None):
            model = "DCE"
            reason = f"Sweep bajista + Doble confirmación iBOS/BOS LTF ({total_breaks} rupturas) + POI virgen."
        elif total_breaks >= 1 and (poi is not None or inf is not None):
            model = "CE"
            reason = "Sweep bajista + Confirmación BOS/CDC en LTF con POI/INF válido."
        elif inf is not None:
            model = "IPDA"
            reason = "Sweep bajista + Ineficiencia contraria (INF) creada antes de BOS (entrada anticipada 0.5%)."
        elif poi is not None and tridente.get("signal") == "TRIDENTE_BAJISTA":
            model = "S2B"
            reason = "Sweep bajista + Tridente bajista y OB Sell-to-Buy sin mitigar."
        else:
            model = "ESPERAR"
            reason = "Barrido bajista detectado, esperando confirmación CDC/BOS o INF en LTF."
        return {
            "model": model,
            "direction": "VENTA" if model != "ESPERAR" else "NEUTRO",
            "reason": reason,
            "poi": poi,
            "inf": inf,
            "tridente": tridente,
        }

    fallback_poi = bull_obs[0] if htf_bias == "ALCISTA" and bull_obs else (bear_obs[0] if bear_obs else None)
    fallback_inf = bull_infs[0] if htf_bias == "ALCISTA" and bull_infs else (bear_infs[0] if bear_infs else None)
    return {
        "model": "ESPERAR",
        "direction": "NEUTRO",
        "reason": "Sin barrido de liquidez (LG) ni confirmación LTF completada aún.",
        "poi": fallback_poi,
        "inf": fallback_inf,
        "tridente": tridente,
    }


RISK_PROFILES: dict[str, dict[str, Any]] = {
    "Conservador": {
        "multiplier": 0.5,
        "allow_counter_trend": False,
        "ct_override_confluence": 70,
        "max_risk_pct": 0.75,
        "label": "Conservador (0.5x)",
    },
    "Moderado": {
        "multiplier": 1.0,
        "allow_counter_trend": True,
        "ct_override_confluence": 50,
        "max_risk_pct": 1.5,
        "label": "Moderado (1.0x)",
    },
    "Agresivo": {
        "multiplier": 1.5,
        "allow_counter_trend": True,
        "ct_override_confluence": 40,
        "max_risk_pct": 2.0,
        "label": "Agresivo (1.5x)",
    },
}


def normalize_risk_profile(name: str = "Moderado") -> str:
    """Normaliza nombre de perfil de riesgo proveniente de Tridente o CLI."""
    key = (name or "Moderado").strip().lower()
    if key in {"conservador", "conservative", "low", "bajo"}:
        return "Conservador"
    if key in {"agresivo", "aggressive", "high", "alto"}:
        return "Agresivo"
    return "Moderado"


def compute_rsi(df: Any, period: int = 14) -> dict[str, Any]:
    """Calcula RSI-14 (suavizado Wilder) en Python puro para contexto de momentum H4."""
    bars = normalize_ohlcv_bars(df)
    if len(bars) < period + 1:
        return {"value": None, "state": "N/D"}

    closes = [b["Close"] for b in bars]
    gains: list[float] = []
    losses: list[float] = []
    for i in range(1, len(closes)):
        delta = closes[i] - closes[i - 1]
        gains.append(max(delta, 0.0))
        losses.append(max(-delta, 0.0))

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for g, l in zip(gains[period:], losses[period:]):
        avg_gain = ((avg_gain * (period - 1)) + g) / period
        avg_loss = ((avg_loss * (period - 1)) + l) / period

    if avg_loss == 0.0:
        rsi = 100.0 if avg_gain > 0.0 else 50.0
    else:
        rs = avg_gain / avg_loss
        rsi = 100.0 - (100.0 / (1.0 + rs))

    if rsi >= 70.0:
        state = "Sobrecompra"
    elif rsi <= 30.0:
        state = "Sobreventa"
    else:
        state = "Saludable"
    return {"value": round(rsi, 1), "state": state}


def evaluate_price_alerts(
    symbol: str,
    current_price: Optional[float],
    pools: dict[str, Any],
    custom_alerts: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Evalúa alertas predictivas MAYOR A / MENOR A y calcula distancia a piscinas superior/inferior."""
    sym = (symbol or "").upper().strip()
    decimals = _decimals_for_symbol(sym, current_price)
    triggered: list[dict[str, Any]] = []
    watching: list[dict[str, Any]] = []

    if current_price is not None and custom_alerts:
        for raw in custom_alerts:
            if not isinstance(raw, dict):
                continue
            a_sym = str(raw.get("symbol") or "").upper().strip()
            if a_sym != sym:
                continue
            cond = str(raw.get("condition") or "").upper().strip()
            thresh = _to_finite_float(raw.get("price") if raw.get("price") is not None else raw.get("priceThreshold"))
            if thresh is None or cond not in {"MAYOR A", "MENOR A", ">", "<", ">=", "<="}:
                continue
            is_above = cond in {"MAYOR A", ">", ">="}
            hit = (current_price >= thresh) if is_above else (current_price <= thresh)
            label_cond = "MAYOR A" if is_above else "MENOR A"
            entry = {
                "symbol": sym,
                "condition": label_cond,
                "threshold": round(thresh, decimals),
                "current_price": round(current_price, decimals),
                "triggered": hit,
            }
            if hit:
                triggered.append(entry)
            else:
                watching.append(entry)

    next_resistance: Optional[dict[str, Any]] = None
    next_support: Optional[dict[str, Any]] = None
    if current_price is not None and current_price > 0:
        named_highs = pools.get("named_high_pools") or {}
        named_lows = pools.get("named_low_pools") or {}
        all_named: list[tuple[str, float]] = []
        for k, v in list(named_highs.items()) + list(named_lows.items()):
            fv = _to_finite_float(v)
            if fv is not None:
                all_named.append((k.upper(), fv))

        above = [(name, lvl) for name, lvl in all_named if lvl > current_price]
        below = [(name, lvl) for name, lvl in all_named if lvl < current_price]
        if above:
            r_name, r_lvl = min(above, key=lambda x: x[1] - current_price)
            next_resistance = {
                "name": r_name,
                "level": round(r_lvl, decimals),
                "dist_pct": round(((r_lvl - current_price) / current_price) * 100.0, 2),
            }
        if below:
            s_name, s_lvl = max(below, key=lambda x: x[1])
            next_support = {
                "name": s_name,
                "level": round(s_lvl, decimals),
                "dist_pct": round(((current_price - s_lvl) / current_price) * 100.0, 2),
            }

    return {
        "triggered": triggered,
        "watching": watching,
        "next_resistance_pool": next_resistance,
        "next_support_pool": next_support,
    }


def compute_confluence_score(
    direction: str,
    htf_bias: str,
    fase_0: dict[str, Any],
    macro_cot: dict[str, Any],
    fundamental_ctx: dict[str, Any],
    sweeps: dict[str, Any],
    near_pool: bool,
    tridente_h4: dict[str, Any],
    ltf: dict[str, Any],
    tr_zone: str,
) -> dict[str, Any]:
    """Calcula puntuación cuantitativa de confluencia (0-100) entre Macro, G8, COT, Fase 0 y SMC."""
    ref_dir = "ALCISTA" if direction == "COMPRA" else ("BAJISTA" if direction == "VENTA" else htf_bias)
    score = 0
    factors: list[str] = []

    macro_bias = macro_cot.get("macro_bias", "NEUTRO")
    if ref_dir in {"ALCISTA", "BAJISTA"} and macro_bias == ref_dir:
        score += 15
        factors.append(f"FRED DFII10 {macro_bias} (+15)")
    elif macro_bias == "NEUTRO":
        score += 5

    fund_bias = fundamental_ctx.get("bias", "NEUTRO")
    if ref_dir in {"ALCISTA", "BAJISTA"} and fund_bias == ref_dir:
        score += 15
        factors.append(f"Fundamental G8 {fund_bias} (+15)")
    elif fund_bias == "NEUTRO":
        score += 5

    cot_bias = str(macro_cot.get("cot_bias", "NEUTRO"))
    if ref_dir in {"ALCISTA", "BAJISTA"} and ref_dir in cot_bias:
        score += 15
        factors.append(f"COT 52s {cot_bias} (+15)")
    elif cot_bias == "NEUTRO":
        score += 5

    fase_bias = fase_0.get("trend_bias", "NEUTRO")
    if ref_dir in {"ALCISTA", "BAJISTA"} and fase_bias == ref_dir and htf_bias == ref_dir:
        score += 20
        factors.append(f"Fase 0 + HTF {ref_dir} (+20)")
    elif ref_dir in {"ALCISTA", "BAJISTA"} and (fase_bias == ref_dir or htf_bias == ref_dir):
        score += 10
        factors.append(f"Alineación parcial Fase 0/HTF (+10)")

    sweep_dir = sweeps.get("dominant_sweep_direction", "NINGUNA")
    if ref_dir in {"ALCISTA", "BAJISTA"} and sweep_dir == ref_dir:
        score += 10
        factors.append(f"Barrido LG {sweep_dir} (+10)")
    if near_pool:
        score += 5
        factors.append("Precio en nodo de liquidez (+5)")
    trid_sig = str(tridente_h4.get("signal", "NINGUNO"))
    if (ref_dir == "ALCISTA" and trid_sig == "TRIDENTE_ALCISTA") or (
        ref_dir == "BAJISTA" and trid_sig == "TRIDENTE_BAJISTA"
    ):
        score += 5
        factors.append(f"{trid_sig} (+5)")

    model = ltf.get("model", "ESPERAR")
    if model in {"DCE", "CE"}:
        score += 10
        factors.append(f"Modelo LTF {model} (+10)")
    elif model in {"IPDA", "S2B", "B2S"}:
        score += 6
        factors.append(f"Modelo LTF {model} (+6)")

    if (ref_dir == "ALCISTA" and tr_zone == "DISCOUNT") or (ref_dir == "BAJISTA" and tr_zone == "PREMIUM"):
        score += 5
        factors.append(f"Zona TR {tr_zone} (+5)")

    if sweeps.get("htf_hierarchy_conflict"):
        score -= 25
        factors.append("Conflicto jerarquía HTF (-25)")
    if fundamental_ctx.get("imminent_risk_2h"):
        score -= 15
        factors.append("Noticia HIGH <2h (-15)")

    score = max(0, min(100, int(score)))
    if score >= 85:
        star_n = 5
    elif score >= 68:
        star_n = 4
    elif score >= 50:
        star_n = 3
    elif score >= 32:
        star_n = 2
    else:
        star_n = 1
    stars = ("★" * star_n) + ("☆" * (5 - star_n))

    return {"score": score, "stars": stars, "factors": factors}


def _evaluate_macro_cot_alignment(
    symbol: str,
    dfii10: Optional[float],
    real_yield_z: Optional[float],
    cot_summary: Optional[dict[str, Any]],
) -> dict[str, Any]:
    """Evalúa sesgo macro FRED (DFII10 Z-Score) + CFTC COT (percentil 52 semanas)."""
    cot = cot_summary or {}
    pctl = cot.get("percentile_52w")
    regime = cot.get("regime", "Sin Datos")

    inverse_assets = {"XAUUSD", "USTECH100", "EURUSD"}
    macro_bias = "NEUTRO"
    z = _to_finite_float(real_yield_z)
    if z is not None:
        if symbol.upper() in inverse_assets:
            if z <= -0.75:
                macro_bias = "ALCISTA"
            elif z >= 0.75:
                macro_bias = "BAJISTA"
        else:
            if z >= 0.75:
                macro_bias = "ALCISTA"
            elif z <= -0.75:
                macro_bias = "BAJISTA"

    cot_bias = "NEUTRO"
    p = _to_finite_float(pctl)
    if p is not None:
        if p >= 85.0:
            cot_bias = "ALCISTA (Extremo)"
        elif p >= 60.0:
            cot_bias = "ALCISTA"
        elif p <= 15.0:
            cot_bias = "BAJISTA (Extremo)"
        elif p <= 40.0:
            cot_bias = "BAJISTA"

    return {
        "dfii10": _safe_float(dfii10, 3),
        "real_yield_z": _safe_float(z, 2),
        "macro_bias": macro_bias,
        "cot_net": cot.get("net"),
        "cot_pctl_52w": _safe_float(p, 1),
        "cot_regime": regime,
        "cot_bias": cot_bias,
    }


def evaluate_asset_strategy(
    symbol: str,
    df_daily: Any,
    df_h4: Any,
    df_m15: Any,
    df_m5: Any,
    macro_context: Optional[dict[str, Any]] = None,
    cot_summary: Optional[dict[str, Any]] = None,
    fundamental_context: Optional[dict[str, Any]] = None,
    risk_profile: str = "Moderado",
    custom_alerts: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """Ejecuta evaluación institucional completa por activo (Macro + G8 + COT + Fase 0 + SMC + Albercas)."""
    daily = normalize_ohlcv_bars(df_daily)
    h4 = normalize_ohlcv_bars(df_h4)
    m15 = normalize_ohlcv_bars(df_m15)
    m5 = normalize_ohlcv_bars(df_m5)

    intraday_ref = m15 if m15 else (m5 if m5 else h4)
    price_source = intraday_ref if intraday_ref else daily
    current_price = _safe_float(price_source[-1]["Close"]) if price_source else None
    decimals = _decimals_for_symbol(symbol, current_price)
    if current_price is not None:
        current_price = round(current_price, decimals)

    change_pct: Optional[float] = None
    if current_price is not None and len(daily) >= 2 and daily[-2]["Close"] > 0:
        change_pct = round(((current_price - daily[-2]["Close"]) / daily[-2]["Close"]) * 100.0, 2)
    elif current_price is not None and price_source and price_source[0]["Open"] > 0:
        change_pct = round(((current_price - price_source[0]["Open"]) / price_source[0]["Open"]) * 100.0, 2)

    fase_src = h4 if len(h4) >= 20 else daily
    fase_0 = summarize_fase_mercado(fase_src, symbol=symbol)
    rsi_h4 = compute_rsi(h4 if len(h4) >= 15 else daily, period=14)

    struct_daily = analyze_htf_structure(daily, symbol=symbol, left=2, right=2)
    struct_h4 = analyze_htf_structure(h4, symbol=symbol, left=2, right=2)
    htf_bias = struct_daily["bias"] if struct_daily["swings_count"] >= 2 else struct_h4["bias"]
    if htf_bias == "NEUTRO":
        htf_bias = fase_0["trend_bias"]

    pools = compute_liquidity_pools(daily, intraday_ref, symbol=symbol)
    tol = default_liquidity_tolerance(symbol=symbol, atr=fase_0.get("atr"), price=current_price)
    near_pool, nearest_pool_val = filtro_liquidez_nodos(
        current_price if current_price is not None else float("nan"),
        pools.get("all_levels") or [],
        tolerancia=tol,
    )
    sweeps = detect_liquidity_sweeps(
        m5 if m5 else intraday_ref,
        pools=pools,
        df_daily=daily,
        symbol=symbol,
    )

    infs_h4 = detect_inefficiencies_fvg(h4 if h4 else daily, symbol=symbol)
    obs_h4 = detect_order_blocks(h4 if h4 else daily, symbol=symbol)
    tridente_h4 = evaluate_tridentes(h4 if h4 else daily, symbol=symbol)

    ltf = detect_ltf_confirmation(
        df_m5=m5,
        df_m15=m15,
        pools=pools,
        sweeps=sweeps,
        htf_bias=htf_bias,
        symbol=symbol,
    )

    mc = macro_context or {}
    macro_cot = _evaluate_macro_cot_alignment(
        symbol=symbol,
        dfii10=mc.get("real_yield_10y"),
        real_yield_z=mc.get("real_yield_z"),
        cot_summary=cot_summary,
    )
    fund_ctx = fundamental_context or {
        "bias": "NEUTRO",
        "driver": "Sin calendario G8",
        "score_diff": 0,
        "upcoming_high_impact": [],
        "imminent_risk_2h": False,
    }

    model = ltf["model"]
    direction = ltf["direction"]
    tr_zone = (
        struct_h4["trading_range"]["zone"]
        if struct_h4["swings_count"] >= 2
        else struct_daily["trading_range"]["zone"]
    )
    confluence = compute_confluence_score(
        direction=direction,
        htf_bias=htf_bias,
        fase_0=fase_0,
        macro_cot=macro_cot,
        fundamental_ctx=fund_ctx,
        sweeps=sweeps,
        near_pool=near_pool,
        tridente_h4=tridente_h4,
        ltf=ltf,
        tr_zone=tr_zone,
    )

    profile_name = normalize_risk_profile(risk_profile)
    profile_cfg = RISK_PROFILES[profile_name]

    is_pro_trend = (
        (direction == "COMPRA" and htf_bias == "ALCISTA")
        or (direction == "VENTA" and htf_bias == "BAJISTA")
    )

    trend_mode = "NEUTRO"
    risk_pct = 0.0
    verdict = "ESPERAR"
    zone_warning: Optional[str] = None

    if direction in {"COMPRA", "VENTA"} and model != "ESPERAR":
        if is_pro_trend:
            trend_mode = "PRO-TENDENCIA (80%)"
            base_risk = 1.0 if model in {"DCE", "CE"} else 0.5
        else:
            trend_mode = "CONTRA-TENDENCIA (20%)"
            base_risk = 0.5

        if profile_name == "Conservador" and not is_pro_trend and confluence["score"] < profile_cfg["ct_override_confluence"]:
            verdict = "ESPERAR"
            risk_pct = 0.0
            zone_warning = (
                f"Perfil Conservador bloquea contra-tendencia con confluencia {confluence['score']}/100 (<70)."
            )
        elif profile_name == "Conservador" and fund_ctx.get("imminent_risk_2h"):
            verdict = "ESPERAR"
            risk_pct = 0.0
            zone_warning = "Perfil Conservador bloquea entrada nueva (<2h para noticia HIGH de alto impacto)."
        else:
            risk_pct = round(min(base_risk * profile_cfg["multiplier"], profile_cfg["max_risk_pct"]), 2)
            if direction == "COMPRA" and tr_zone == "PREMIUM":
                risk_pct = min(risk_pct, 0.5)
                zone_warning = "Compra en zona PREMIUM (>50% del TR): riesgo acotado a 0.5% esperando descuento."
            elif direction == "VENTA" and tr_zone == "DISCOUNT":
                risk_pct = min(risk_pct, 0.5)
                zone_warning = "Venta en zona DISCOUNT (<50% del TR): riesgo acotado a 0.5% esperando premio."
            verdict = f"{direction} ({model})"
    else:
        risk_pct = 0.0
        verdict = "ESPERAR"

    trade_plan: Optional[dict[str, Any]] = None
    if current_price is not None and verdict != "ESPERAR" and direction in {"COMPRA", "VENTA"} and model != "ESPERAR":
        poi = ltf.get("poi")
        atr_ref = fase_0.get("atr") or (current_price * 0.004)
        min_sl_dist = max(atr_ref * 0.25, current_price * 0.0008)

        if direction == "COMPRA":
            entry = (
                poi["open_entry"]
                if poi and poi.get("open_entry") is not None and poi["open_entry"] <= current_price
                else current_price
            )
            raw_sl = (
                poi["invalidation"]
                if poi and poi.get("invalidation") is not None
                else (entry - atr_ref * 0.75)
            )
            if raw_sl >= entry - min_sl_dist * 0.25:
                raw_sl = entry - min_sl_dist
            sl_dist = max(abs(entry - raw_sl), min_sl_dist)
            sl = round(entry - sl_dist, decimals)

            tp1 = round(entry + sl_dist * 1.5, decimals)
            daily_targets = [
                float(lvl)
                for lvl in (pools.get("pdh"), pools.get("arl_h"), pools.get("lon_h"), struct_h4["trading_range"].get("erl_high"))
                if lvl is not None and float(lvl) > tp1
            ]
            tp2 = round(min(daily_targets), decimals) if daily_targets else round(entry + sl_dist * 2.5, decimals)
            weekly_targets = [
                float(lvl)
                for lvl in (pools.get("pwh"), pools.get("cwh"), pools.get("pmh"))
                if lvl is not None and float(lvl) > tp2
            ]
            tp3 = round(min(weekly_targets), decimals) if weekly_targets else round(entry + sl_dist * 4.0, decimals)
            rr_tp2 = round((tp2 - entry) / sl_dist, 2) if sl_dist > 0 else 0.0
        else:
            entry = (
                poi["open_entry"]
                if poi and poi.get("open_entry") is not None and poi["open_entry"] >= current_price
                else current_price
            )
            raw_sl = (
                poi["invalidation"]
                if poi and poi.get("invalidation") is not None
                else (entry + atr_ref * 0.75)
            )
            if raw_sl <= entry + min_sl_dist * 0.25:
                raw_sl = entry + min_sl_dist
            sl_dist = max(abs(raw_sl - entry), min_sl_dist)
            sl = round(entry + sl_dist, decimals)

            tp1 = round(entry - sl_dist * 1.5, decimals)
            daily_targets = [
                float(lvl)
                for lvl in (pools.get("pdl"), pools.get("arl_l"), pools.get("lon_l"), struct_h4["trading_range"].get("erl_low"))
                if lvl is not None and float(lvl) < tp1
            ]
            tp2 = round(max(daily_targets), decimals) if daily_targets else round(entry - sl_dist * 2.5, decimals)
            weekly_targets = [
                float(lvl)
                for lvl in (pools.get("pwl"), pools.get("cwl"), pools.get("pml"))
                if lvl is not None and float(lvl) < tp2
            ]
            tp3 = round(max(weekly_targets), decimals) if weekly_targets else round(entry - sl_dist * 4.0, decimals)
            rr_tp2 = round((entry - tp2) / sl_dist, 2) if sl_dist > 0 else 0.0

        if rr_tp2 < 1.5:
            verdict = "ESPERAR"
            risk_pct = 0.0
            zone_warning = f"R:R estimado hacia objetivo diario ({rr_tp2}R) inferior al umbral 1.5R; esperar descuento en POI."
        else:
            trade_plan = {
                "entry": round(entry, decimals),
                "entry_eq_50": poi.get("eq_50") if poi else None,
                "stop_loss": sl,
                "tp1_irl_be": tp1,
                "tp2_daily": tp2,
                "tp3_weekly_erl": tp3,
                "rr_tp2": rr_tp2,
                "management": "TP1 (70% intraday / 25% swing) + mover SL a Break Even; TP2 (20%/50%); TP3 (10%/25%).",
            }

    price_alerts = evaluate_price_alerts(
        symbol=symbol,
        current_price=current_price,
        pools=pools,
        custom_alerts=custom_alerts,
    )

    return {
        "symbol": symbol.upper(),
        "price": current_price,
        "change_pct": change_pct,
        "timestamp": _format_ts(price_source[-1]["dt"]) if price_source else None,
        "verdict": verdict,
        "direction": direction if verdict != "ESPERAR" else "NEUTRO",
        "entry_model": model if verdict != "ESPERAR" else "ESPERAR",
        "risk_pct": risk_pct,
        "risk_profile": profile_name,
        "trend_mode": trend_mode,
        "confluence": confluence,
        "rsi_h4": rsi_h4,
        "macro_cot": macro_cot,
        "fundamental": fund_ctx,
        "fase_0": fase_0,
        "htf_structure": {
            "bias": htf_bias,
            "daily": struct_daily,
            "h4": struct_h4,
            "trading_range_zone": tr_zone,
        },
        "pools": pools,
        "liquidity_node_filter": {
            "near_pool": near_pool,
            "nearest_pool": _safe_float(nearest_pool_val, decimals),
            "tolerance": _safe_float(tol, max(decimals, 4)),
        },
        "price_alerts": price_alerts,
        "sweeps": sweeps,
        "infs_h4": infs_h4,
        "obs_h4": obs_h4,
        "tridente_h4": tridente_h4,
        "ltf": ltf,
        "zone_warning": zone_warning,
        "trade_plan": trade_plan,
    }

