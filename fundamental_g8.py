"""Motor Fundamental G8 + Riesgo de Noticias de Alto Impacto (Python Puro).

Integra feeds JSON estructurados de lastweek + thisweek en FairEconomy/Forex Factory,
lista ampliada de indicadores inversos, multiplicadores K/M/B/T y calendario NY DST, añadiendo:
  - Radar de noticias de ALTO IMPACTO en las próximas 24h y alerta inminente (<2h).
  - Mapa directo de sesgo fundamental por par/activo (XAUUSD, USTECH100, DXY, EURUSD, USDJPY).
  - Formato HTML seguro segmentado (<=4000 chars) sin etiquetas abiertas partidas.
"""

from __future__ import annotations

import html
import math
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

TZ_UTC = timezone.utc
TZ_NY = ZoneInfo("America/New_York")
TZ_CARACAS = ZoneInfo("America/Caracas")

G8_CURRENCIES = ["USD", "EUR", "GBP", "JPY", "CAD", "CHF", "AUD", "NZD"]

# Pares mayores contra USD para extraer fuerza relativa %, matriz de correlaciones 20D y 28 cruces G8.
# Formato: symbol -> (yahoo_ticker, target_currency, target_is_base_of_pair)
G8_FX_YAHOO_PAIRS: dict[str, tuple[str, str, bool]] = {
    "EURUSD": ("EURUSD=X", "EUR", True),
    "GBPUSD": ("GBPUSD=X", "GBP", True),
    "AUDUSD": ("AUDUSD=X", "AUD", True),
    "NZDUSD": ("NZDUSD=X", "NZD", True),
    "USDJPY": ("USDJPY=X", "JPY", False),
    "USDCAD": ("USDCAD=X", "CAD", False),
    "USDCHF": ("USDCHF=X", "CHF", False),
}

G8_PAIR_PRIORITY = ["EUR", "GBP", "AUD", "NZD", "USD", "CAD", "CHF", "JPY"]

FAIRECONOMY_URLS = (
    "https://nfs.faireconomy.media/ff_calendar_lastweek.json",
    "https://nfs.faireconomy.media/ff_calendar_thisweek.json",
)

INVERSE_INDICATOR_KEYWORDS = (
    "UNEMPLOYMENT",
    "CLAIMS",
    "JOBLESS",
    "DESEMPLEO",
    "REDUNDANC",
    "JOB CUTS",
    "INVENTORIES",
    "DEFICIT",
)

_DEFAULT_HEADERS = {
    "User-Agent": "MacroQuantTerminal/3.0 (Tridente; Institutional Research)",
}

_UNIT_MULTIPLIERS = {
    "K": 1_000.0,
    "M": 1_000_000.0,
    "B": 1_000_000_000.0,
    "T": 1_000_000_000_000.0,
}


def canonical_fx_pair(cur_a: str, cur_b: str) -> tuple[str, str, str]:
    """Devuelve (PAR, BASE, QUOTE) según la convención institucional de los 28 cruces G8."""
    a = str(cur_a or "").upper().strip()
    b = str(cur_b or "").upper().strip()
    rank_a = G8_PAIR_PRIORITY.index(a) if a in G8_PAIR_PRIORITY else 99
    rank_b = G8_PAIR_PRIORITY.index(b) if b in G8_PAIR_PRIORITY else 99
    if rank_a <= rank_b:
        base, quote = a, b
    else:
        base, quote = b, a
    return f"{base}{quote}", base, quote



def clean_and_parse_number(raw: Any) -> tuple[Optional[float], str]:
    """Limpia entidades HTML/unidades K/M/B/T y devuelve (valor_numérico, texto_limpio)."""
    if raw is None:
        return None, "---"
    raw_str = str(raw).strip()
    if raw_str in {"", "None", "null", "NULL", "---"}:
        return None, "---"

    unescaped = html.unescape(raw_str)
    clean_text = re.sub(r"<[^>]+>", "", unescaped).strip()
    if not clean_text or clean_text == "---":
        return None, "---"

    val = (
        clean_text.upper()
        .replace("%", "")
        .replace(",", "")
        .replace("<", "")
        .replace(">", "")
        .replace("+", "")
        .replace("−", "-")
        .replace(" ", "")
        .strip()
    )

    mult = 1.0
    if val and val[-1] in _UNIT_MULTIPLIERS:
        mult = _UNIT_MULTIPLIERS[val[-1]]
        val = val[:-1]

    try:
        num = float(val) * mult
    except ValueError:
        return None, clean_text
    if not math.isfinite(num):
        return None, clean_text
    return num, clean_text


def _parse_event_dt(raw_date: Any) -> Optional[datetime]:
    """Convierte la fecha ISO del calendario en datetime UTC."""
    text = str(raw_date or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=TZ_UTC)
    return dt.astimezone(TZ_UTC)


def evaluate_g8_events(
    raw_events: list[dict[str, Any]],
    now_utc: Optional[datetime] = None,
    upcoming_hours: int = 24,
) -> dict[str, Any]:
    """Procesa eventos del calendario semanal, calcula sesgos G8 y extrae noticias próximas."""
    ref_utc = now_utc or datetime.now(TZ_UTC)
    if ref_utc.tzinfo is None:
        ref_utc = ref_utc.replace(tzinfo=TZ_UTC)
    else:
        ref_utc = ref_utc.astimezone(TZ_UTC)

    horizon_utc = ref_utc + timedelta(hours=max(1, int(upcoming_hours)))

    # Deduplicación determinista preservando el registro que tenga dato publicado (`actual`)
    deduped: dict[tuple[str, str, str], dict[str, Any]] = {}
    for ev in raw_events or []:
        if not isinstance(ev, dict):
            continue
        country = str(ev.get("country") or "").upper().strip()
        if country not in G8_CURRENCIES:
            continue
        impact = str(ev.get("impact") or "").upper().strip()
        if impact not in {"HIGH", "MEDIUM"}:
            continue
        title = str(ev.get("title") or "").strip()
        date_raw = str(ev.get("date") or "").strip()
        key = (country, title, date_raw)
        existing = deduped.get(key)
        if existing is None:
            deduped[key] = ev
        else:
            prev_act = str(existing.get("actual") or "").strip()
            new_act = str(ev.get("actual") or "").strip()
            if (not prev_act or prev_act in {"---", "None", "null"}) and new_act:
                deduped[key] = ev

    currencies: dict[str, dict[str, Any]] = {
        cur: {
            "currency": cur,
            "alcista": 0,
            "bajista": 0,
            "neutral": 0,
            "net_score": 0,
            "bias": "NEUTRO",
            "events": [],
        }
        for cur in G8_CURRENCIES
    }
    upcoming_high: list[dict[str, Any]] = []
    total_released = 0

    for (_, _, _), item in deduped.items():
        country = str(item.get("country") or "").upper().strip()
        impact = str(item.get("impact") or "").upper().strip()
        title = str(item.get("title") or "").strip()
        event_dt = _parse_event_dt(item.get("date"))

        act_num, act_str = clean_and_parse_number(item.get("actual"))
        con_num, con_str = clean_and_parse_number(item.get("forecast"))
        prev_num, prev_str = clean_and_parse_number(item.get("previous"))

        if event_dt is not None and event_dt > ref_utc:
            if event_dt <= horizon_utc and impact == "HIGH":
                hours_away = round((event_dt - ref_utc).total_seconds() / 3600.0, 1)
                upcoming_high.append(
                    {
                        "country": country,
                        "title": title,
                        "impact": impact,
                        "timestamp": event_dt.isoformat(),
                        "utc_time": event_dt.strftime("%d/%m %H:%M UTC"),
                        "ny_time": event_dt.astimezone(TZ_NY).strftime("%d/%m %H:%M %Z"),
                        "caracas_time": event_dt.astimezone(TZ_CARACAS).strftime("%d/%m %H:%M VET"),
                        "hours_away": hours_away,
                        "forecast": con_str,
                        "previous": prev_str,
                    }
                )
            continue

        # Evento ya publicado o sin timestamp futuro
        total_released += 1
        benchmark_num = con_num if con_num is not None else prev_num
        benchmark_str = con_str if con_num is not None else prev_str
        is_inverse = any(kw in title.upper() for kw in INVERSE_INDICATOR_KEYWORDS)

        status = "neutral"
        emoji = "⚪"
        if act_num is not None and benchmark_num is not None and act_num != benchmark_num:
            bullish_event = (act_num > benchmark_num) ^ is_inverse
            if bullish_event:
                status = "alcista"
                emoji = "🟢"
                currencies[country]["alcista"] += 1
            else:
                status = "bajista"
                emoji = "🔴"
                currencies[country]["bajista"] += 1
        else:
            currencies[country]["neutral"] += 1

        currencies[country]["events"].append(
            {
                "title": title,
                "impact": impact,
                "icon": "🔥" if impact == "HIGH" else "⚡",
                "status": status,
                "emoji": emoji,
                "actual": act_str if act_str != "---" else "[Pendiente]",
                "reference": benchmark_str,
                "timestamp": event_dt.isoformat() if event_dt else "",
                "caracas_time": event_dt.astimezone(TZ_CARACAS).strftime("%d/%m %H:%M") if event_dt else "--",
            }
        )

    for cur, data in currencies.items():
        data["net_score"] = data["alcista"] - data["bajista"]
        if data["alcista"] > data["bajista"]:
            data["bias"] = "ALCISTA"
        elif data["bajista"] > data["alcista"]:
            data["bias"] = "BAJISTA"
        else:
            data["bias"] = "NEUTRO"
        # Ordenar eventos del más reciente al más antiguo conservando como máx 8 en memoria
        data["events"].sort(key=lambda e: e.get("timestamp", ""), reverse=True)

    ranking = sorted(
        (
            {
                "currency": cur,
                "bias": data["bias"],
                "net_score": data["net_score"],
                "alcista": data["alcista"],
                "bajista": data["bajista"],
                "neutral": data["neutral"],
            }
            for cur, data in currencies.items()
        ),
        key=lambda row: (-row["net_score"], row["currency"]),
    )

    upcoming_high.sort(key=lambda ev: (ev["hours_away"], ev["country"], ev["title"]))

    return {
        "generated_at": ref_utc.strftime("%Y-%m-%d %H:%M UTC"),
        "currencies": currencies,
        "ranking": ranking,
        "upcoming_high_impact": upcoming_high,
        "total_released": total_released,
        "total_upcoming_high": len(upcoming_high),
    }


def fetch_g8_fundamental_report(
    session: Any = None,
    now_utc: Optional[datetime] = None,
    upcoming_hours: int = 24,
) -> tuple[dict[str, Any], list[str]]:
    """Descarga feeds JSON de semana pasada y actual (FairEconomy/Forex Factory) en Python puro."""
    warnings: list[str] = []
    if session is not None:
        client = session
    else:
        import requests  # type: ignore

        client = requests

    raw_events: list[dict[str, Any]] = []
    sources_ok = 0
    lastweek_404_warning: Optional[str] = None
    for url in FAIRECONOMY_URLS:
        fname = url.rsplit("/", 1)[-1]
        try:
            resp = client.get(url, headers=_DEFAULT_HEADERS, timeout=15)
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, list):
                raw_events.extend(data)
                sources_ok += 1
            else:
                warnings.append(f"Calendario G8 ({fname}) devolvió formato no esperado.")
        except Exception as exc:
            msg = f"Calendario G8 omitido ({fname}): {exc}"
            if fname == "ff_calendar_lastweek.json" and "404" in str(exc):
                lastweek_404_warning = msg
            else:
                warnings.append(msg)

    if sources_ok == 0 and lastweek_404_warning:
        warnings.append(lastweek_404_warning)

    if sources_ok == 0 and not raw_events:
        warnings.append("Sin acceso a feeds de calendario G8; evaluación macro continúa con FRED y CFTC COT.")

    report = evaluate_g8_events(raw_events, now_utc=now_utc, upcoming_hours=upcoming_hours)
    return report, warnings


def _parse_yahoo_chart_series(payload: Any) -> list[tuple[str, float]]:
    """Extrae serie [(YYYY-MM-DD, close)] ordenada y deduplicada desde Yahoo Chart API v8."""
    if not isinstance(payload, dict):
        return []
    results = ((payload.get("chart") or {}).get("result")) or []
    if not results or not isinstance(results[0], dict):
        return []
    res0 = results[0]
    timestamps = res0.get("timestamp") or []
    quote_blocks = ((res0.get("indicators") or {}).get("quote")) or []
    closes = (quote_blocks[0].get("close") if quote_blocks and isinstance(quote_blocks[0], dict) else None) or []

    by_date: dict[str, float] = {}
    for ts, close_val in zip(timestamps, closes):
        if ts is None or close_val is None:
            continue
        try:
            num = float(close_val)
            ts_int = int(ts)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(num) or num <= 0:
            continue
        date_str = datetime.fromtimestamp(ts_int, tz=TZ_UTC).strftime("%Y-%m-%d")
        by_date[date_str] = num

    return [(d, by_date[d]) for d in sorted(by_date.keys())]


def fetch_g8_fx_market_closes(
    session: Any = None,
    period: str = "2mo",
) -> tuple[dict[str, list[tuple[str, float]]], list[str]]:
    """Obtiene cierres diarios (~2 meses) de los 7 pares G8 vs USD para fuerza % y correlaciones."""
    warnings: list[str] = []
    out: dict[str, list[tuple[str, float]]] = {}

    if session is not None:
        for pair, (ticker, _cur, _is_base) in G8_FX_YAHOO_PAIRS.items():
            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?range={period}&interval=1d"
            try:
                resp = session.get(url, headers=_DEFAULT_HEADERS, timeout=15)
                if getattr(resp, "status_code", 200) >= 400:
                    continue
                if hasattr(resp, "raise_for_status"):
                    resp.raise_for_status()
                series = _parse_yahoo_chart_series(resp.json())
                if len(series) >= 2:
                    out[pair] = series
            except Exception as exc:
                warnings.append(f"FX G8 ({pair}): {exc}")
        return out, warnings

    # Ejecución real: batch rápido con yfinance y respaldo HTTP Yahoo Chart API v8
    tickers = [cfg[0] for cfg in G8_FX_YAHOO_PAIRS.values()]
    try:
        import pandas as pd  # type: ignore
        import yfinance as yf  # type: ignore

        raw_df = yf.download(
            tickers,
            period=period,
            interval="1d",
            progress=False,
            auto_adjust=False,
        )
        if raw_df is not None and not raw_df.empty:
            close_frame = None
            if isinstance(raw_df.columns, pd.MultiIndex):
                lvl0 = set(raw_df.columns.get_level_values(0))
                lvl1 = set(raw_df.columns.get_level_values(1))
                if "Close" in lvl0:
                    close_frame = raw_df["Close"]
                elif "Close" in lvl1:
                    close_frame = raw_df.xs("Close", axis=1, level=1)
            elif "Close" in raw_df.columns:
                close_frame = raw_df[["Close"]]

            if close_frame is not None:
                for pair, (ticker, _cur, _is_base) in G8_FX_YAHOO_PAIRS.items():
                    col = None
                    if ticker in close_frame.columns:
                        col = close_frame[ticker]
                    elif len(close_frame.columns) == 1 and "Close" in close_frame.columns and len(G8_FX_YAHOO_PAIRS) == 1:
                        col = close_frame["Close"]
                    if col is None:
                        continue
                    by_date: dict[str, float] = {}
                    for idx_dt, val in col.dropna().items():
                        try:
                            num = float(val)
                        except (TypeError, ValueError):
                            continue
                        if not math.isfinite(num) or num <= 0:
                            continue
                        d_str = pd.Timestamp(idx_dt).strftime("%Y-%m-%d")
                        by_date[d_str] = num
                    if len(by_date) >= 2:
                        out[pair] = [(d, by_date[d]) for d in sorted(by_date.keys())]
    except Exception as exc:
        warnings.append(f"Descarga batch yfinance G8 falló ({exc}); usando respaldo Yahoo Chart API.")

    missing_pairs = [p for p in G8_FX_YAHOO_PAIRS if p not in out]
    if missing_pairs:
        try:
            import requests  # type: ignore

            with requests.Session() as req_sess:
                for pair in missing_pairs:
                    ticker = G8_FX_YAHOO_PAIRS[pair][0]
                    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?range={period}&interval=1d"
                    try:
                        resp = req_sess.get(url, headers=_DEFAULT_HEADERS, timeout=15)
                        resp.raise_for_status()
                        series = _parse_yahoo_chart_series(resp.json())
                        if len(series) >= 2:
                            out[pair] = series
                    except Exception as exc:
                        warnings.append(f"FX G8 ({pair}): {exc}")
        except Exception as exc:
            warnings.append(f"No se pudo abrir sesión HTTP para FX G8: {exc}")

    if len(out) < 4:
        warnings.append(f"Datos FX G8 insuficientes ({len(out)}/7 pares cargados).")
    return out, warnings


def _pearson_corr_pct(xs: list[float], ys: list[float]) -> float:
    """Correlación lineal de Pearson escalada a porcentaje [-100, +100]."""
    n = min(len(xs), len(ys))
    if n < 3:
        return 0.0
    xs_w = xs[-n:]
    ys_w = ys[-n:]
    mx = sum(xs_w) / n
    my = sum(ys_w) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs_w, ys_w))
    den_x = sum((x - mx) ** 2 for x in xs_w)
    den_y = sum((y - my) ** 2 for y in ys_w)
    den = math.sqrt(den_x * den_y)
    if den <= 1e-12:
        return 0.0
    corr_pct = max(-100.0, min(100.0, (num / den) * 100.0))
    return round(corr_pct, 1)


def compute_g8_strength_and_correlations(
    fx_closes_by_pair: dict[str, list[tuple[str, float]]],
    g8_report: Optional[dict[str, Any]] = None,
    cot_map: Optional[dict[str, dict[str, Any]]] = None,
    corr_window: int = 20,
) -> dict[str, Any]:
    """Calcula fuerza %, correlaciones 20D y recomendación del mejor par G8 del día."""
    pair_maps: dict[str, dict[str, float]] = {}
    for pair in G8_FX_YAHOO_PAIRS:
        raw_pts = (fx_closes_by_pair or {}).get(pair) or []
        cleaned: dict[str, float] = {}
        for item in raw_pts:
            if not isinstance(item, (tuple, list)) or len(item) < 2:
                continue
            d_str = str(item[0] or "").strip()[:10]
            try:
                val = float(item[1])
            except (TypeError, ValueError):
                continue
            if d_str and math.isfinite(val) and val > 0:
                cleaned[d_str] = val
        if len(cleaned) >= 2:
            pair_maps[pair] = cleaned

    if len(pair_maps) < 4:
        return {"fx_market_available": False}

    all_dates_set: set[str] = set()
    for cmap in pair_maps.values():
        all_dates_set.update(cmap.keys())
    all_dates = sorted(all_dates_set)

    min_cov = max(4, math.ceil(len(pair_maps) * 0.6))
    dense_dates = [
        d for d in all_dates if sum(1 for cmap in pair_maps.values() if d in cmap) >= min_cov
    ]
    grid_dates = dense_dates if len(dense_dates) >= 2 else all_dates

    # Forward-fill sobre la grilla y tomar tramo donde todas las divisas disponibles tienen precio inicial
    filled_by_pair: dict[str, list[Optional[float]]] = {}
    for pair, cmap in pair_maps.items():
        series_vals: list[Optional[float]] = []
        last_val: Optional[float] = None
        for d in grid_dates:
            if d in cmap:
                last_val = cmap[d]
            series_vals.append(last_val)
        filled_by_pair[pair] = series_vals

    ready_indices = [
        idx
        for idx in range(len(grid_dates))
        if all(filled_by_pair[pair][idx] is not None for pair in pair_maps)
    ]
    if len(ready_indices) < 2:
        return {"fx_market_available": False}

    aligned_dates = [grid_dates[idx] for idx in ready_indices]
    avail_curs: list[str] = ["USD"]
    usd_values: list[dict[str, float]] = []

    for pair, (_ticker, target_cur, _is_base) in G8_FX_YAHOO_PAIRS.items():
        if pair in pair_maps and target_cur not in avail_curs:
            avail_curs.append(target_cur)

    for idx in ready_indices:
        row_usd: dict[str, float] = {"USD": 1.0}
        for pair, (_ticker, target_cur, is_base) in G8_FX_YAHOO_PAIRS.items():
            if pair not in pair_maps:
                continue
            close_val = float(filled_by_pair[pair][idx])  # type: ignore[arg-type]
            row_usd[target_cur] = close_val if is_base else (1.0 / close_val)
        usd_values.append(row_usd)

    # Retornos diarios relativos frente al promedio de las otras divisas disponibles
    daily_returns: dict[str, list[float]] = {cur: [] for cur in avail_curs}
    for t in range(1, len(usd_values)):
        prev_row = usd_values[t - 1]
        curr_row = usd_values[t]
        for cur in avail_curs:
            rels: list[float] = []
            for other in avail_curs:
                if other == cur:
                    continue
                cross_prev = prev_row[cur] / prev_row[other]
                cross_curr = curr_row[cur] / curr_row[other]
                if cross_prev > 0:
                    rels.append(((cross_curr / cross_prev) - 1.0) * 100.0)
            daily_returns[cur].append(sum(rels) / len(rels) if rels else 0.0)

    k_5d = min(5, len(usd_values) - 1)
    strength_1d_raw: dict[str, float] = {}
    strength_5d_raw: dict[str, float] = {}
    first_row = usd_values[-1 - k_5d]
    last_row = usd_values[-1]

    for cur in avail_curs:
        strength_1d_raw[cur] = daily_returns[cur][-1] if daily_returns[cur] else 0.0
        rels_5d: list[float] = []
        for other in avail_curs:
            if other == cur:
                continue
            cross_0 = first_row[cur] / first_row[other]
            cross_n = last_row[cur] / last_row[other]
            if cross_0 > 0:
                rels_5d.append(((cross_n / cross_0) - 1.0) * 100.0)
        strength_5d_raw[cur] = sum(rels_5d) / len(rels_5d) if rels_5d else 0.0

    max_abs_1d = max((abs(v) for v in strength_1d_raw.values()), default=0.0)
    denom = max(max_abs_1d, 0.25)

    strength_by_cur: dict[str, dict[str, Any]] = {}
    for cur in G8_CURRENCIES:
        s1d = round(strength_1d_raw.get(cur, 0.0), 2)
        s5d = round(strength_5d_raw.get(cur, 0.0), 2)
        power = round(max(0.0, min(100.0, 50.0 + 50.0 * (s1d / denom))), 1)
        strength_by_cur[cur] = {
            "strength_1d_pct": s1d,
            "strength_5d_pct": s5d,
            "strength_power_pct": power,
            "available": cur in avail_curs,
        }

    # Matriz de correlaciones 20D (Pearson %)
    win = max(3, int(corr_window))
    matrix: dict[str, dict[str, float]] = {cur: {} for cur in G8_CURRENCIES}
    all_pair_corrs: list[dict[str, Any]] = []
    for i, cur_a in enumerate(G8_CURRENCIES):
        for j, cur_b in enumerate(G8_CURRENCIES):
            if cur_a == cur_b:
                matrix[cur_a][cur_b] = 100.0
            elif cur_a in avail_curs and cur_b in avail_curs:
                corr_val = _pearson_corr_pct(
                    daily_returns[cur_a][-win:],
                    daily_returns[cur_b][-win:],
                )
                matrix[cur_a][cur_b] = corr_val
                if i < j:
                    all_pair_corrs.append(
                        {
                            "pair": f"{cur_a}↔{cur_b}",
                            "currencies": [cur_a, cur_b],
                            "corr_pct": corr_val,
                        }
                    )
            else:
                matrix[cur_a][cur_b] = 0.0

    neg_corrs = sorted(
        (row for row in all_pair_corrs if row["corr_pct"] < 0),
        key=lambda r: (r["corr_pct"], r["pair"]),
    )
    pos_corrs = sorted(
        (row for row in all_pair_corrs if row["corr_pct"] > 0),
        key=lambda r: (-r["corr_pct"], r["pair"]),
    )

    top_inverse_by_cur: dict[str, Optional[dict[str, Any]]] = {}
    top_positive_by_cur: dict[str, Optional[dict[str, Any]]] = {}
    for cur in G8_CURRENCIES:
        peers = [
            {"currency": other, "corr_pct": matrix[cur][other]}
            for other in G8_CURRENCIES
            if other != cur and other in avail_curs and cur in avail_curs
        ]
        neg_peers = sorted((p for p in peers if p["corr_pct"] < 0), key=lambda p: (p["corr_pct"], p["currency"]))
        pos_peers = sorted((p for p in peers if p["corr_pct"] > 0), key=lambda p: (-p["corr_pct"], p["currency"]))
        top_inverse_by_cur[cur] = neg_peers[0] if neg_peers else None
        top_positive_by_cur[cur] = pos_peers[0] if pos_peers else None

    # Evaluación de los 28 cruces G8 estándar
    cal_currencies = (g8_report or {}).get("currencies") or {}
    upcoming_high = (g8_report or {}).get("upcoming_high_impact") or []

    def _cot_pair_bonus(base: str, quote: str, action: str) -> float:
        if not cot_map or not isinstance(cot_map, dict):
            return 0.0
        # Mapear pares/activos disponibles en cot_map (XAUUSD, USTECH100, DXY, EURUSD, USDJPY)
        pctl: Optional[float] = None
        inverse_dir = False
        pair_name = f"{base}{quote}"
        if pair_name in cot_map and cot_map[pair_name].get("percentile_52w") is not None:
            pctl = float(cot_map[pair_name]["percentile_52w"])
            inverse_dir = bool(cot_map[pair_name].get("inverse_to_spot", pair_name == "USDJPY"))
        elif (base == "USD" or quote == "USD") and cot_map.get("DXY", {}).get("percentile_52w") is not None:
            pctl = float(cot_map["DXY"]["percentile_52w"])
            inverse_dir = quote == "USD"

        if pctl is None:
            return 0.0
        bullish_bias = pctl >= 60.0 if not inverse_dir else pctl <= 40.0
        bearish_bias = pctl <= 40.0 if not inverse_dir else pctl >= 60.0
        if (action == "COMPRA" and bullish_bias) or (action == "VENTA" and bearish_bias):
            return 4.0
        if (action == "COMPRA" and bearish_bias) or (action == "VENTA" and bullish_bias):
            return -2.0
        return 0.0

    evaluated_pairs: list[dict[str, Any]] = []
    prev_1d_row = usd_values[-2]

    for i in range(len(G8_CURRENCIES)):
        for j in range(i + 1, len(G8_CURRENCIES)):
            pair_name, base, quote = canonical_fx_pair(G8_CURRENCIES[i], G8_CURRENCIES[j])
            if base not in avail_curs or quote not in avail_curs:
                continue

            spot_now = last_row[base] / last_row[quote]
            spot_1d = prev_1d_row[base] / prev_1d_row[quote]
            spot_5d = first_row[base] / first_row[quote]

            decimals = 3 if quote == "JPY" else 5
            price_rounded = round(spot_now, decimals)
            chg_1d = round(((spot_now / spot_1d) - 1.0) * 100.0, 2) if spot_1d > 0 else 0.0
            chg_5d = round(((spot_now / spot_5d) - 1.0) * 100.0, 2) if spot_5d > 0 else 0.0

            b1d = strength_by_cur[base]["strength_1d_pct"]
            q1d = strength_by_cur[quote]["strength_1d_pct"]
            b5d = strength_by_cur[base]["strength_5d_pct"]
            q5d = strength_by_cur[quote]["strength_5d_pct"]

            spread_1d = round(b1d - q1d, 2)
            spread_5d = round(b5d - q5d, 2)
            corr_val = matrix[base][quote]

            base_net = int((cal_currencies.get(base) or {}).get("net_score", 0))
            quote_net = int((cal_currencies.get(quote) or {}).get("net_score", 0))
            fund_diff = base_net - quote_net

            if spread_1d > 0.05 or (abs(spread_1d) <= 0.05 and fund_diff > 0 and spread_1d >= 0):
                action = "COMPRA"
            elif spread_1d < -0.05 or (abs(spread_1d) <= 0.05 and fund_diff < 0 and spread_1d <= 0):
                action = "VENTA"
            else:
                action = "ESPERAR"

            strength_pts = min(45.0, abs(spread_1d) * 45.0)
            if corr_val < 0:
                corr_pts = min(25.0, (abs(corr_val) / 100.0) * 25.0)
            elif corr_val > 40.0:
                corr_pts = -min(18.0, ((corr_val - 40.0) / 60.0) * 18.0)
            else:
                corr_pts = 0.0

            aligned_5d = (action == "COMPRA" and spread_5d > 0) or (action == "VENTA" and spread_5d < 0)
            counter_5d = (action == "COMPRA" and spread_5d < -0.05) or (action == "VENTA" and spread_5d > 0.05)
            align_pts = 18.0 if aligned_5d else (-8.0 if counter_5d else 0.0)

            cal_pts = 0.0
            if (action == "COMPRA" and fund_diff > 0) or (action == "VENTA" and fund_diff < 0):
                cal_pts = min(8.0, abs(fund_diff) * 4.0)
            elif (action == "COMPRA" and fund_diff < 0) or (action == "VENTA" and fund_diff > 0):
                cal_pts = -min(4.0, abs(fund_diff) * 2.0)

            cot_pts = _cot_pair_bonus(base, quote, action)
            confluence_pts = max(-4.0, min(12.0, cal_pts + cot_pts))

            imminent_news = any(
                str(ev.get("country") or "").upper() in {base, quote}
                and float(ev.get("hours_away", 99.0)) <= 2.0
                for ev in upcoming_high
            )
            news_pts = -10.0 if imminent_news else 0.0

            if action == "ESPERAR":
                conf = round(max(5.0, min(35.0, strength_pts + corr_pts + news_pts)), 1)
            else:
                conf = round(
                    max(5.0, min(99.0, strength_pts + corr_pts + align_pts + confluence_pts + news_pts)),
                    1,
                )

            align_txt = "5D alineado" if aligned_5d else ("5D en contra" if counter_5d else "5D neutro")
            news_txt = " ⚠️ Noticia HIGH <2h" if imminent_news else ""
            rationale = (
                f"{base} {b1d:+.2f}% vs {quote} {q1d:+.2f}% · "
                f"Spread {spread_1d:+.2f}% · Corr 20d {corr_val:+.0f}% · {align_txt}{news_txt}"
            )

            evaluated_pairs.append(
                {
                    "pair": pair_name,
                    "base": base,
                    "quote": quote,
                    "action": action,
                    "confidence_pct": conf,
                    "price": price_rounded,
                    "change_1d_pct": chg_1d,
                    "change_5d_pct": chg_5d,
                    "strength_spread_1d_pct": spread_1d,
                    "strength_spread_5d_pct": spread_5d,
                    "currency_corr_pct": corr_val,
                    "fund_diff": fund_diff,
                    "imminent_news_risk": imminent_news,
                    "rationale": rationale,
                }
            )

    evaluated_pairs.sort(
        key=lambda row: (
            0 if row["action"] != "ESPERAR" else 1,
            -row["confidence_pct"],
            -abs(row["strength_spread_1d_pct"]),
            row["pair"],
        )
    )

    best_pair = evaluated_pairs[0] if evaluated_pairs else None
    best_buy = next((row for row in evaluated_pairs if row["action"] == "COMPRA"), None)
    best_sell = next((row for row in evaluated_pairs if row["action"] == "VENTA"), None)

    return {
        "fx_market_available": True,
        "fx_as_of": aligned_dates[-1],
        "corr_window_days": min(win, max((len(v) for v in daily_returns.values()), default=0)),
        "strength_by_currency": strength_by_cur,
        "correlations": {
            "window_days": min(win, max((len(v) for v in daily_returns.values()), default=0)),
            "matrix": matrix,
            "strongest_negative": neg_corrs[:3],
            "strongest_positive": pos_corrs[:3],
            "top_inverse_by_currency": top_inverse_by_cur,
            "top_positive_by_currency": top_positive_by_cur,
        },
        "pair_recommendations": {
            "best_pair": best_pair,
            "best_buy": best_buy,
            "best_sell": best_sell,
            "top_pairs": evaluated_pairs[:5],
            "total_evaluated": len(evaluated_pairs),
        },
    }


def enrich_g8_report_with_market_strength(
    g8_report: dict[str, Any],
    fx_closes_by_pair: dict[str, list[tuple[str, float]]],
    cot_map: Optional[dict[str, dict[str, Any]]] = None,
    fx_source: str = "Yahoo FX G8",
    corr_window: int = 20,
) -> dict[str, Any]:
    """Enriquece g8_report con fuerza %, correlaciones 20D y mejor par del día sin romper claves previas."""
    if not isinstance(g8_report, dict):
        return g8_report

    computed = compute_g8_strength_and_correlations(
        fx_closes_by_pair=fx_closes_by_pair,
        g8_report=g8_report,
        cot_map=cot_map,
        corr_window=corr_window,
    )
    if not computed.get("fx_market_available"):
        g8_report["fx_market_available"] = False
        return g8_report

    currencies = g8_report.get("currencies") or {}
    strength_map = computed["strength_by_currency"]
    corrs = computed["correlations"]
    inv_map = corrs["top_inverse_by_currency"]
    pos_map = corrs["top_positive_by_currency"]

    new_ranking: list[dict[str, Any]] = []
    for cur in G8_CURRENCIES:
        cdata = currencies.setdefault(
            cur,
            {
                "currency": cur,
                "alcista": 0,
                "bajista": 0,
                "neutral": 0,
                "net_score": 0,
                "bias": "NEUTRO",
                "events": [],
            },
        )
        st = strength_map.get(cur) or {}
        s1d = float(st.get("strength_1d_pct", 0.0))
        s5d = float(st.get("strength_5d_pct", 0.0))
        power = float(st.get("strength_power_pct", 50.0))
        net_sc = int(cdata.get("net_score", 0))

        if net_sc == 0:
            if s1d >= 0.08:
                cdata["bias"] = "ALCISTA"
            elif s1d <= -0.08:
                cdata["bias"] = "BAJISTA"
            else:
                cdata["bias"] = "NEUTRO"
            cdata["bias_source"] = "fx_strength"
        else:
            cdata["bias_source"] = "calendar+fx"

        cdata["strength_1d_pct"] = s1d
        cdata["strength_5d_pct"] = s5d
        cdata["strength_power_pct"] = power
        cdata["top_inverse_corr"] = inv_map.get(cur)
        cdata["top_positive_corr"] = pos_map.get(cur)

        new_ranking.append(
            {
                "currency": cur,
                "bias": cdata["bias"],
                "net_score": net_sc,
                "alcista": int(cdata.get("alcista", 0)),
                "bajista": int(cdata.get("bajista", 0)),
                "neutral": int(cdata.get("neutral", 0)),
                "strength_1d_pct": s1d,
                "strength_5d_pct": s5d,
                "strength_power_pct": power,
            }
        )

    new_ranking.sort(key=lambda row: (-row["strength_1d_pct"], -row["net_score"], row["currency"]))
    g8_report["ranking"] = new_ranking
    g8_report["fx_market_available"] = True
    g8_report["fx_as_of"] = computed["fx_as_of"]
    g8_report["fx_source"] = fx_source
    g8_report["correlations"] = corrs
    g8_report["pair_recommendations"] = computed["pair_recommendations"]
    return g8_report


def get_asset_fundamental_bias(
    symbol: str,
    g8_report: Optional[dict[str, Any]],
) -> dict[str, Any]:
    """Traduce el scorecard G8 a sesgo fundamental direccional y alertas de noticia para el activo."""
    sym = (symbol or "").upper().strip()
    if not g8_report or not isinstance(g8_report, dict):
        return {
            "bias": "NEUTRO",
            "driver": "Sin datos de calendario G8",
            "score_diff": 0,
            "upcoming_high_impact": [],
            "imminent_risk_2h": False,
        }

    currencies = g8_report.get("currencies") or {}
    upcoming = g8_report.get("upcoming_high_impact") or []

    def _score(cur: str) -> int:
        return int((currencies.get(cur) or {}).get("net_score", 0))

    def _bias_label(cur: str) -> str:
        return str((currencies.get(cur) or {}).get("bias", "NEUTRO"))

    def _has_fx_strength(cur: str) -> bool:
        return "strength_1d_pct" in (currencies.get(cur) or {})

    def _fx_1d(cur: str) -> float:
        return float((currencies.get(cur) or {}).get("strength_1d_pct", 0.0))

    score_diff: Any
    if sym in {"XAUUSD", "USTECH100"}:
        relevant_curs = ["USD"]
        usd_score = _score("USD")
        usd_bias = _bias_label("USD")
        if usd_score == 0 and _has_fx_strength("USD"):
            usd_1d = _fx_1d("USD")
            score_diff = round(-usd_1d, 2)
            if usd_1d >= 0.08:
                bias = "BAJISTA"
            elif usd_1d <= -0.08:
                bias = "ALCISTA"
            else:
                bias = "NEUTRO"
            driver = f"USD FX 1D={usd_1d:+.2f}% ({usd_bias}) [inverso a {sym}]"
        else:
            score_diff = -usd_score
            if usd_bias == "ALCISTA":
                bias = "BAJISTA"
            elif usd_bias == "BAJISTA":
                bias = "ALCISTA"
            else:
                bias = "NEUTRO"
            driver = f"USD G8={usd_bias} ({usd_score:+d}) [inverso a {sym}]"
    elif sym == "DXY":
        relevant_curs = ["USD"]
        usd_score = _score("USD")
        if usd_score == 0 and _has_fx_strength("USD"):
            usd_1d = _fx_1d("USD")
            score_diff = round(usd_1d, 2)
            if usd_1d >= 0.08:
                bias = "ALCISTA"
            elif usd_1d <= -0.08:
                bias = "BAJISTA"
            else:
                bias = "NEUTRO"
            driver = f"USD FX 1D={usd_1d:+.2f}% ({bias})"
        else:
            score_diff = usd_score
            bias = _bias_label("USD")
            driver = f"USD G8={bias} ({usd_score:+d})"
    elif len(sym) == 6 and sym[:3] in currencies and sym[3:] in currencies:
        base, quote = sym[:3], sym[3:]
        relevant_curs = [base, quote]
        base_sc, quote_sc = _score(base), _score(quote)
        if base_sc == 0 and quote_sc == 0 and _has_fx_strength(base) and _has_fx_strength(quote):
            b1d, q1d = _fx_1d(base), _fx_1d(quote)
            sp = round(b1d - q1d, 2)
            score_diff = sp
            if sp >= 0.08:
                bias = "ALCISTA"
            elif sp <= -0.08:
                bias = "BAJISTA"
            else:
                bias = "NEUTRO"
            driver = f"{base}({b1d:+.2f}%) vs {quote}({q1d:+.2f}%) = {sp:+.2f}%"
        else:
            score_diff = base_sc - quote_sc
            if score_diff > 0:
                bias = "ALCISTA"
            elif score_diff < 0:
                bias = "BAJISTA"
            else:
                bias = "NEUTRO"
            driver = f"{base}({base_sc:+d}) vs {quote}({quote_sc:+d}) = {score_diff:+d}"
    else:
        relevant_curs = ["USD"]
        score_diff = 0
        bias = "NEUTRO"
        driver = "Mapeo genérico USD"

    rel_upcoming = [ev for ev in upcoming if ev.get("country") in relevant_curs]
    imminent_2h = any(float(ev.get("hours_away", 99.0)) <= 2.0 for ev in rel_upcoming)

    return {
        "bias": bias,
        "driver": driver,
        "score_diff": score_diff,
        "upcoming_high_impact": rel_upcoming[:3],
        "imminent_risk_2h": imminent_2h,
    }


def _pack_html_sections(sections: list[str], max_chars: int = 4000) -> list[str]:
    """Agrupa bloques HTML completos respetando max_chars sin partir etiquetas abiertas."""
    chunks: list[str] = []
    current = ""
    for sec in sections:
        block = (sec or "").strip()
        if not block:
            continue
        candidate = f"{current}\n\n{block}" if current else block
        if len(candidate) <= max_chars:
            current = candidate
            continue
        if current:
            chunks.append(current)
            current = ""
        if len(block) <= max_chars:
            current = block
        else:
            clean_block = block
            part = ""
            for line in clean_block.splitlines():
                next_part = f"{part}\n{line}" if part else line
                if len(next_part) <= max_chars:
                    part = next_part
                else:
                    if part:
                        chunks.append(part)
                    part = line[:max_chars]
            current = part
    if current:
        chunks.append(current)
    return chunks or ["<b>TRIDENTE</b>: Sin contenido."]


def format_weekly_fundamental_telegram(
    g8_report: dict[str, Any],
    macro_context: Optional[dict[str, Any]] = None,
    cot_map: Optional[dict[str, dict[str, Any]]] = None,
    session_context: Optional[dict[str, Any]] = None,
    max_chars: int = 4000,
) -> list[str]:
    """Formatea el resumen institucional semanal G8 + Macro FRED + COT 52s + Mejor Par en HTML Telegram."""
    e = lambda v: html.escape(str(v))
    ctx = session_context or {}
    macro = macro_context or {}
    currencies = g8_report.get("currencies") or {}
    ranking = g8_report.get("ranking") or []
    upcoming = g8_report.get("upcoming_high_impact") or []
    fx_avail = bool(g8_report.get("fx_market_available"))
    corrs = g8_report.get("correlations") or {}
    pair_recs = g8_report.get("pair_recommendations") or {}

    header_lines = [
        "🏛️ <b>TRIDENTE | OUTLOOK FUNDAMENTAL G8</b>",
        f"<i>Corte: {e(g8_report.get('generated_at', 'UTC'))} | VE: {e(ctx.get('caracas_time', '--'))}</i>",
        (
            f"<b>Pulso FRED:</b> DFII10=<code>{e(macro.get('real_yield_10y') if macro.get('real_yield_10y') is not None else 'N/D')}%</code> "
            f"(Z=<code>{e(macro.get('real_yield_z') if macro.get('real_yield_z') is not None else 'N/D')}</code>) | "
            f"T10YIE=<code>{e(macro.get('breakeven_10y') if macro.get('breakeven_10y') is not None else 'N/D')}%</code>"
        ),
    ]

    # Tablero de fuerza G8
    score_lines = ["<b>📊 Scorecard de Divisas G8 (Fuerza % + Calendario):</b>"]
    for row in ranking:
        cur = row["currency"]
        bias = row["bias"]
        badge = "🟢" if bias == "ALCISTA" else ("🔴" if bias == "BAJISTA" else "⚪")
        if fx_avail and "strength_1d_pct" in row:
            s1d = float(row.get("strength_1d_pct", 0.0))
            s5d = float(row.get("strength_5d_pct", 0.0))
            pwr = float(row.get("strength_power_pct", 50.0))
            cal_tag = f" | Cal=<code>{row['net_score']:+d}</code>" if row.get("net_score", 0) != 0 else ""
            score_lines.append(
                f"{badge} <b>{e(cur)}</b> · <code>{e(bias):<7}</code> | "
                f"1D=<code>{s1d:+.2f}%</code> | 5D=<code>{s5d:+.2f}%</code> | "
                f"Poder=<code>{pwr:.0f}%</code>{cal_tag}"
            )
        else:
            score_lines.append(
                f"{badge} <b>{e(cur)}</b> · <code>{e(bias):<7}</code> | "
                f"Neto=<code>{row['net_score']:+d}</code> (+{row['alcista']} / -{row['bajista']} / ={row['neutral']})"
            )
    header_lines.append("<blockquote>" + "\n".join(score_lines) + "</blockquote>")

    sections: list[str] = ["\n\n".join(header_lines)]

    if fx_avail and corrs:
        neg_list = corrs.get("strongest_negative") or []
        pos_list = corrs.get("strongest_positive") or []
        win_d = corrs.get("window_days", 20)
        corr_lines = [f"🔗 <b>Correlaciones de Divisas G8 ({e(win_d)}d):</b>"]
        if neg_list:
            neg_str = " · ".join(f"<code>{e(r['pair'])} {float(r['corr_pct']):+.0f}%</code>" for r in neg_list[:3])
            corr_lines.append(f"• Inversas (divergencia): {neg_str}")
        if pos_list:
            pos_str = " · ".join(f"<code>{e(r['pair'])} {float(r['corr_pct']):+.0f}%</code>" for r in pos_list[:3])
            corr_lines.append(f"• Directas (confluencia): {pos_str}")
        sections.append("<blockquote>" + "\n".join(corr_lines) + "</blockquote>")

    best_pair = pair_recs.get("best_pair")
    if fx_avail and best_pair:
        act = best_pair.get("action", "ESPERAR")
        a_icon = "🟢" if act == "COMPRA" else ("🔴" if act == "VENTA" else "⏳")
        rec_lines = [
            "🏆 <b>Mejor Par del Día (COMPRA / VENTA):</b>",
            (
                f"{a_icon} <b>{e(best_pair['pair'])} → {e(act)}</b> "
                f"(Conf: <code>{float(best_pair.get('confidence_pct', 0.0)):.0f}%</code>) | "
                f"Precio: <code>{e(best_pair.get('price', 'N/D'))}</code> "
                f"(<code>{float(best_pair.get('change_1d_pct', 0.0)):+.2f}%</code>) | "
                f"Corr 20d: <code>{float(best_pair.get('currency_corr_pct', 0.0)):+.0f}%</code>"
            ),
            f"↳ <i>{e(best_pair.get('rationale', ''))}</i>",
        ]
        alt = pair_recs.get("best_sell") if act == "COMPRA" else pair_recs.get("best_buy")
        if alt and alt.get("pair") != best_pair.get("pair"):
            alt_icon = "🔴" if alt.get("action") == "VENTA" else "🟢"
            rec_lines.append(
                f"• Alt. {e(alt['action'])}: {alt_icon} <b>{e(alt['pair'])}</b> "
                f"(Conf: <code>{float(alt.get('confidence_pct', 0.0)):.0f}%</code>, "
                f"Spread 1D: <code>{float(alt.get('strength_spread_1d_pct', 0.0)):+.2f}%</code>)"
            )
        top_pairs = pair_recs.get("top_pairs") or []
        if len(top_pairs) > 1:
            top_txt = " · ".join(
                f"{p['pair']} {p['action']}({float(p['confidence_pct']):.0f}%)"
                for p in top_pairs[:3]
            )
            rec_lines.append(f"• Top 3 G8: <code>{e(top_txt)}</code>")
        sections.append("<blockquote>" + "\n".join(rec_lines) + "</blockquote>")

    if cot_map:
        cot_lines = ["<b>📈 Posicionamiento CFTC COT (Percentil 52s):</b>"]
        for asset_key, summary in cot_map.items():
            pctl = summary.get("percentile_52w")
            reg = summary.get("regime", "N/D")
            cot_lines.append(
                f"• <b>{e(asset_key)}:</b> Neto=<code>{e(summary.get('net', 'N/D'))}</code> | "
                f"Pctl 52s=<code>{e(pctl if pctl is not None else 'N/D')}%</code> ({e(reg)})"
            )
        sections.append("\n".join(cot_lines))

    if upcoming:
        up_lines = ["<b>🚨 Calendario de Alto Impacto Próximo (24–72h):</b>"]
        for ev in upcoming[:10]:
            up_lines.append(
                f"🔥 <b>{e(ev['country'])}</b> · {e(ev['title'])}\n"
                f"   ⏰ <code>{e(ev['caracas_time'])}</code> (<code>+{e(ev['hours_away'])}h</code>) | "
                f"Est: <code>{e(ev['forecast'])}</code> / Ant: <code>{e(ev['previous'])}</code>"
            )
        sections.append("<blockquote>" + "\n".join(up_lines) + "</blockquote>")

    # Detalle de eventos clave publicados por divisa
    for cur in G8_CURRENCIES:
        data = currencies.get(cur) or {}
        evs = data.get("events") or []
        if not evs:
            continue
        bias = data.get("bias", "NEUTRO")
        badge = "🟢" if bias == "ALCISTA" else ("🔴" if bias == "BAJISTA" else "⚪")
        cur_lines = [f"🌍 <b>{e(cur)}</b> | Sesgo: <b>{e(bias)}</b> {badge}"]
        for ev in evs[:5]:
            cur_lines.append(
                f"  {ev['emoji']} {ev['icon']} {e(ev['title'])}: "
                f"<code>{e(ev['actual'])}</code> <i>(Ref: {e(ev['reference'])})</i>"
            )
        sections.append("\n".join(cur_lines))

    sections.append("🔱 <i>TRIDENTE · Confirmación Direccional Institucional</i>")
    return _pack_html_sections(sections, max_chars=max_chars)

