"""Pipeline Automatizado de Sesiones (Asia / Londres / Nueva York) -> Telegram (Python Puro).

Orquesta la extracción de datos reales en tiempo real e históricos:
  1. Precios intradía y diarios vía Twelve Data API (`TWELVE_DATA_API_KEY`),
     con fallback automático a Yahoo Finance (`NQ=F` para `USTECH100`, `XAUUSD=X`/`GC=F`, etc.)
     y fallback secundario a ETF `QQQ` cuando el plan Twelve Data no incluya `NDX`.
  2. Macro oficial vía FRED JSON API (`FRED_API_KEY` para `DFII10` y `T10YIE`) + fallback CSV.
  3. Posicionamiento semanal CFTC COT con percentiles históricos de 52 semanas.
  4. Evaluación estratégica unificada (`smc_strategy.evaluate_asset_strategy`).
  5. Envío exclusivo de alertas HTML formateadas y segmentadas (<=4000 chars) a Telegram.
"""

from __future__ import annotations

import argparse
import html
import os
import re
import statistics
import time
from datetime import datetime, time as dt_time, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional
from zoneinfo import ZoneInfo

import fetch_macro
import smc_strategy

TZ_UTC = timezone.utc
TZ_NY = ZoneInfo("America/New_York")
TZ_LONDON = ZoneInfo("Europe/London")
TZ_CARACAS = ZoneInfo("America/Caracas")

ENV_ALIASES: dict[str, tuple[str, ...]] = {
    "FRED_API_KEY": ("FRED_API_KEY", "FRED_KEY", "FRED_TOKEN"),
    "TWELVE_DATA_API_KEY": (
        "TWELVE_DATA_API_KEY",
        "TWELVEDATA_API_KEY",
        "TWELVE_API_KEY",
        "TWELVE_DATA_KEY",
    ),
    "TELEGRAM_BOT_TOKEN": ("TELEGRAM_BOT_TOKEN", "TELEGRAM_TOKEN", "TG_BOT_TOKEN"),
    "TELEGRAM_CHAT_ID": ("TELEGRAM_CHAT_ID", "TELEGRAM_CHAT", "TG_CHAT_ID"),
}

SESSION_LABELS: dict[str, str] = {
    "ASIA": "Apertura de Asia (19:00 NY -> Frankfurt 07:00 Londres)",
    "LONDON": "Apertura de Londres (08:00 Europe/London)",
    "NY": "Pre/Apertura Nueva York (08:30 America/New_York)",
}

TWELVE_DATA_SYMBOL_MAP: dict[str, list[str]] = {
    "XAUUSD": ["XAU/USD"],
    "USTECH100": ["NDX", "QQQ"],
    "EURUSD": ["EUR/USD"],
    "USDJPY": ["USD/JPY"],
    "DXY": ["UUP"],
}

YAHOO_SYMBOL_MAP: dict[str, list[str]] = {
    "XAUUSD": ["XAUUSD=X", "GC=F"],
    "USTECH100": ["NQ=F", "^NDX"],
    "EURUSD": ["EURUSD=X"],
    "USDJPY": ["USDJPY=X"],
    "DXY": ["DX-Y.NYB"],
}

_RULE_SECONDS_MAP: dict[str, int] = {
    "5min": 300,
    "5m": 300,
    "15min": 900,
    "15m": 900,
    "30min": 1800,
    "30m": 1800,
    "1h": 3600,
    "4h": 14400,
}


def get_secret_from_env(canonical_name: str, extra_aliases: tuple[str, ...] = ()) -> str:
    """Resuelve un secreto desde variables de entorno usando alias seguros sin imprimir su valor."""
    candidates = list(ENV_ALIASES.get(canonical_name, (canonical_name,)))
    for alias in extra_aliases:
        if alias not in candidates:
            candidates.append(alias)
    for name in candidates:
        val = os.getenv(name)
        if val is not None and val.strip():
            return val.strip()
    return ""


def _sanitize_error_message(exc: Any, secrets_list: Optional[list[str]] = None) -> str:
    """Elimina cualquier token o API Key de textos de error HTTP o de red."""
    msg = str(exc)
    if secrets_list:
        for secret in secrets_list:
            if secret:
                msg = msg.replace(secret, "[REDACTED]")
    msg = re.sub(r"(apikey|api_key|token)=([^&\s]+)", r"\1=[REDACTED]", msg, flags=re.IGNORECASE)
    msg = re.sub(r"bot\d+:[A-Za-z0-9_-]+", "bot[REDACTED]", msg)
    return msg


def detect_session_context(
    now_utc: Optional[datetime] = None,
    forced_session: str = "auto",
) -> dict[str, Any]:
    """Calcula zonas horarias con DST y determina la sesión activa (ASIA, LONDON, NY)."""
    ref_utc = now_utc or datetime.now(TZ_UTC)
    if ref_utc.tzinfo is None:
        ref_utc = ref_utc.replace(tzinfo=TZ_UTC)
    else:
        ref_utc = ref_utc.astimezone(TZ_UTC)

    now_ny = ref_utc.astimezone(TZ_NY)
    now_lon = ref_utc.astimezone(TZ_LONDON)
    now_caracas = ref_utc.astimezone(TZ_CARACAS)

    ny_t = now_ny.time()
    lon_t = now_lon.time()
    ny_wd = now_ny.weekday()   # 0=Lun .. 4=Vie, 5=Sab, 6=Dom
    lon_wd = now_lon.weekday()

    in_asia_window = (ny_wd in {6, 0, 1, 2, 3}) and (dt_time(18, 55) <= ny_t <= dt_time(19, 50))
    in_london_window = (lon_wd in {0, 1, 2, 3, 4}) and (dt_time(7, 55) <= lon_t <= dt_time(8, 50))
    in_ny_window = (ny_wd in {0, 1, 2, 3, 4}) and (dt_time(8, 20) <= ny_t <= dt_time(9, 15))

    req = (forced_session or "auto").strip().upper()
    if req in {"ASIA", "LONDON", "NY"}:
        active_session = req
    else:
        if in_asia_window:
            active_session = "ASIA"
        elif in_london_window:
            active_session = "LONDON"
        elif in_ny_window:
            active_session = "NY"
        elif ny_t >= dt_time(19, 0) or lon_t < dt_time(7, 0):
            active_session = "ASIA"
        elif lon_t >= dt_time(7, 0) and ny_t < dt_time(8, 20):
            active_session = "LONDON"
        else:
            active_session = "NY"

    return {
        "session": active_session,
        "session_label": SESSION_LABELS.get(active_session, active_session),
        "utc": ref_utc.strftime("%Y-%m-%d %H:%M UTC"),
        "ny_time": now_ny.strftime("%Y-%m-%d %H:%M %Z"),
        "london_time": now_lon.strftime("%Y-%m-%d %H:%M %Z"),
        "caracas_time": now_caracas.strftime("%Y-%m-%d %H:%M VET"),
        "in_asia_window": in_asia_window,
        "in_london_window": in_london_window,
        "in_ny_window": in_ny_window,
    }


def should_run_in_schedule_window(
    now_utc: Optional[datetime] = None,
) -> tuple[bool, str, dict[str, Any]]:
    """Valida si el cron UTC actual corresponde exactamente a una apertura (con DST) o debe omitirse."""
    ctx = detect_session_context(now_utc=now_utc, forced_session="auto")
    if ctx["in_asia_window"]:
        ctx["session"] = "ASIA"
        ctx["session_label"] = SESSION_LABELS["ASIA"]
        return True, "ASIA", ctx
    if ctx["in_london_window"]:
        ctx["session"] = "LONDON"
        ctx["session_label"] = SESSION_LABELS["LONDON"]
        return True, "LONDON", ctx
    if ctx["in_ny_window"]:
        ctx["session"] = "NY"
        ctx["session_label"] = SESSION_LABELS["NY"]
        return True, "NY", ctx
    return False, ctx["session"], ctx


def resample_ohlcv(bars_or_df: Any, rule: str = "15min") -> list[dict[str, Any]]:
    """Re-muestrea velas OHLCV en Python puro preservando mechas exactas."""
    bars = smc_strategy.normalize_ohlcv_bars(bars_or_df)
    if not bars:
        return []

    rule_norm = (rule or "15min").strip().lower()
    buckets: dict[datetime, list[dict[str, Any]]] = {}

    if rule_norm in {"1d", "1day", "d"}:
        for bar in bars:
            b_dt = bar["dt"].replace(hour=0, minute=0, second=0, microsecond=0)
            buckets.setdefault(b_dt, []).append(bar)
    else:
        sec = _RULE_SECONDS_MAP.get(rule_norm)
        if not sec:
            raise ValueError(f"Intervalo de re-muestreo no soportado: {rule}")
        for bar in bars:
            epoch = int(bar["dt"].timestamp())
            bucket_epoch = (epoch // sec) * sec
            b_dt = datetime.fromtimestamp(bucket_epoch, tz=TZ_UTC)
            buckets.setdefault(b_dt, []).append(bar)

    out: list[dict[str, Any]] = []
    for b_dt in sorted(buckets.keys()):
        group = buckets[b_dt]
        out.append(
            {
                "dt": b_dt,
                "Open": group[0]["Open"],
                "High": max(b["High"] for b in group),
                "Low": min(b["Low"] for b in group),
                "Close": group[-1]["Close"],
                "Volume": sum(b["Volume"] for b in group),
            }
        )
    return out


class TwelveDataClient:
    """Cliente Twelve Data REST API v1 con limitador de 7 req/min y reintento ante HTTP 429."""

    BASE_URL = "https://api.twelvedata.com/time_series"

    def __init__(
        self,
        api_key: str,
        session: Any = None,
        min_interval_seconds: float = 8.6,
        sleep_fn: Callable[[float], None] = time.sleep,
        monotonic_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.session = session
        self.min_interval_seconds = max(0.0, float(min_interval_seconds))
        self.sleep_fn = sleep_fn
        self.monotonic_fn = monotonic_fn
        self._last_call_ts: Optional[float] = None
        self.unavailable_symbols: set[str] = set()

    def _throttle(self) -> None:
        if self._last_call_ts is not None and self.min_interval_seconds > 0:
            elapsed = self.monotonic_fn() - self._last_call_ts
            remaining = self.min_interval_seconds - elapsed
            if remaining > 0:
                self.sleep_fn(remaining)
        self._last_call_ts = self.monotonic_fn()

    def fetch_time_series(
        self,
        symbol: str,
        interval: str,
        outputsize: int = 250,
    ) -> list[dict[str, Any]]:
        """Descarga serie OHLCV desde Twelve Data manejando rate-limit y validando JSON."""
        if not self.api_key:
            raise ValueError("TWELVE_DATA_API_KEY ausente.")
        if symbol in self.unavailable_symbols:
            raise ValueError(f"Símbolo {symbol} marcado como no disponible en el plan actual.")

        if self.session is not None:
            client = self.session
        else:
            import requests as requests_mod  # type: ignore

            client = requests_mod

        last_err: Optional[str] = None
        for attempt in range(3):
            self._throttle()
            try:
                resp = client.get(
                    self.BASE_URL,
                    params={
                        "symbol": symbol,
                        "interval": interval,
                        "outputsize": str(outputsize),
                        "timezone": "UTC",
                        "order": "asc",
                        "apikey": self.api_key,
                    },
                    headers=fetch_macro.DEFAULT_HEADERS,
                    timeout=20,
                )
                if getattr(resp, "status_code", 200) == 429:
                    last_err = f"HTTP 429 rate limit para {symbol} ({interval})."
                    self.sleep_fn(62.0 if self.min_interval_seconds > 0 else 0.0)
                    continue

                resp.raise_for_status()
                payload = resp.json()
            except Exception as exc:
                last_err = _sanitize_error_message(exc, [self.api_key])
                if attempt < 2 and "429" in last_err:
                    self.sleep_fn(10.0 if self.min_interval_seconds > 0 else 0.0)
                    continue
                raise RuntimeError(last_err) from None

            if not isinstance(payload, dict):
                raise ValueError(f"Respuesta inválida de Twelve Data para {symbol}.")

            if payload.get("status") == "error":
                code = payload.get("code")
                msg = str(payload.get("message") or "Error desconocido Twelve Data")
                if code == 429:
                    last_err = f"Twelve Data 429 ({symbol}): {msg}"
                    self.sleep_fn(62.0 if self.min_interval_seconds > 0 else 0.0)
                    continue
                if code in {401, 403, 404} or "plan" in msg.lower() or "grow" in msg.lower() or "pro" in msg.lower():
                    self.unavailable_symbols.add(symbol)
                raise ValueError(_sanitize_error_message(f"Twelve Data {symbol} ({code}): {msg}", [self.api_key]))

            values = payload.get("values") or []
            if not values:
                raise ValueError(f"Twelve Data devolvió 0 velas para {symbol} ({interval}).")

            norm = smc_strategy.normalize_ohlcv_bars(values)
            if not norm:
                raise ValueError(f"Velas vacías tras normalizar {symbol} ({interval}).")
            return norm

        raise RuntimeError(last_err or f"Fallo en Twelve Data para {symbol} ({interval}).")


def _fetch_yahoo_multi_tf(
    asset_key: str,
    warnings: list[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], str]:
    """Fallback OHLCV multi-temporalidad vía Yahoo Finance (Diario, H4 vía 1h, M15, M5)."""
    try:
        import yfinance as yf  # type: ignore
    except ImportError as exc:
        warnings.append(f"Yahoo fallback no disponible sin yfinance ({exc}).")
        return [], [], [], [], "Sin Datos"

    candidates = YAHOO_SYMBOL_MAP.get(asset_key, [])
    for ticker in candidates:
        try:
            bars_d = smc_strategy.normalize_ohlcv_bars(
                yf.download(ticker, period="6mo", interval="1d", progress=False, auto_adjust=False)
            )
            if not bars_d:
                continue
            bars_1h = smc_strategy.normalize_ohlcv_bars(
                yf.download(ticker, period="3mo", interval="1h", progress=False, auto_adjust=False)
            )
            bars_h4 = resample_ohlcv(bars_1h, "4h") if bars_1h else list(bars_d)
            bars_5m = smc_strategy.normalize_ohlcv_bars(
                yf.download(ticker, period="5d", interval="5m", progress=False, auto_adjust=False)
            )
            bars_15m = resample_ohlcv(bars_5m, "15min") if bars_5m else []
            if bars_5m or bars_h4:
                return bars_d, bars_h4, bars_15m, bars_5m, f"Yahoo ({ticker})"
        except Exception as exc:
            warnings.append(f"Yahoo {asset_key}/{ticker}: {_sanitize_error_message(exc)}")
    return [], [], [], [], "Sin Datos"


def fetch_asset_multi_tf(
    asset_key: str,
    td_client: Optional[TwelveDataClient],
    warnings: list[str],
) -> dict[str, Any]:
    """Obtiene Diario, H4, M15 (desde 5min) y M5 optimizando créditos API y con fallback seguro."""
    sym_upper = asset_key.upper()
    td_candidates = TWELVE_DATA_SYMBOL_MAP.get(sym_upper, [])

    if td_client and td_client.api_key and sym_upper == "USTECH100":
        try:
            bars_d = td_client.fetch_time_series("NDX", "1day", outputsize=120)
            bars_h4 = td_client.fetch_time_series("NDX", "4h", outputsize=250)
            bars_5m = td_client.fetch_time_series("NDX", "5min", outputsize=288)
            bars_15m = resample_ohlcv(bars_5m, "15min")
            return {
                "daily": bars_d,
                "h4": bars_h4,
                "m15": bars_15m,
                "m5": bars_5m,
                "source": "Twelve Data (NDX)",
            }
        except Exception as exc:
            warnings.append(
                f"Twelve Data NDX no disponible ({_sanitize_error_message(exc, [td_client.api_key])}); intentando Yahoo NQ=F."
            )

        yf_d, yf_h4, yf_15m, yf_5m, yf_src = _fetch_yahoo_multi_tf(sym_upper, warnings)
        if yf_d and (yf_5m or yf_h4):
            return {
                "daily": yf_d,
                "h4": yf_h4,
                "m15": yf_15m,
                "m5": yf_5m,
                "source": yf_src,
            }

        try:
            bars_d = td_client.fetch_time_series("QQQ", "1day", outputsize=120)
            bars_h4 = td_client.fetch_time_series("QQQ", "4h", outputsize=250)
            bars_5m = td_client.fetch_time_series("QQQ", "5min", outputsize=288)
            bars_15m = resample_ohlcv(bars_5m, "15min")
            warnings.append("USTECH100 cargado mediante ETF proxy QQQ en Twelve Data (plan Basic).")
            return {
                "daily": bars_d,
                "h4": bars_h4,
                "m15": bars_15m,
                "m5": bars_5m,
                "source": "Twelve Data (QQQ Proxy)",
            }
        except Exception as exc:
            warnings.append(f"Twelve Data QQQ fallback falló: {_sanitize_error_message(exc, [td_client.api_key])}")

    elif td_client and td_client.api_key and td_candidates:
        for td_sym in td_candidates:
            try:
                bars_d = td_client.fetch_time_series(td_sym, "1day", outputsize=120)
                bars_h4 = td_client.fetch_time_series(td_sym, "4h", outputsize=250)
                bars_5m = td_client.fetch_time_series(td_sym, "5min", outputsize=288)
                bars_15m = resample_ohlcv(bars_5m, "15min")
                return {
                    "daily": bars_d,
                    "h4": bars_h4,
                    "m15": bars_15m,
                    "m5": bars_5m,
                    "source": f"Twelve Data ({td_sym})",
                }
            except Exception as exc:
                warnings.append(
                    f"Twelve Data {sym_upper}/{td_sym} falló ({_sanitize_error_message(exc, [td_client.api_key])}); usando Yahoo fallback."
                )

    yf_d, yf_h4, yf_15m, yf_5m, yf_src = _fetch_yahoo_multi_tf(sym_upper, warnings)
    return {
        "daily": yf_d,
        "h4": yf_h4,
        "m15": yf_15m,
        "m5": yf_5m,
        "source": yf_src,
    }


def fetch_macro_and_cot_context(
    watchlist: list[str],
    fred_api_key: str,
    warnings: list[str],
    session: Any = None,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """Descarga FRED (DFII10, T10YIE) en Python puro y CFTC COT para los activos de la lista."""
    start_date = (datetime.now(TZ_UTC) - timedelta(days=520)).strftime("%Y-%m-%d")

    macro_ctx: dict[str, Any] = {
        "real_yield_10y": None,
        "breakeven_10y": None,
        "real_yield_z": None,
        "fred_mode": "JSON API Oficial" if fred_api_key else "CSV Público (sin FRED_API_KEY)",
    }
    cot_map: dict[str, dict[str, Any]] = {}

    own_session = session is None
    if session is None:
        import requests as requests_mod  # type: ignore

        client = requests_mod.Session()
    else:
        client = session

    try:
        try:
            dfii10_pts, dfii10_src = fetch_macro.fetch_fred_points(
                "DFII10",
                start_date,
                session=client,
                api_key=fred_api_key or None,
            )
            macro_ctx["fred_mode"] = (
                "JSON API Oficial" if dfii10_src == "fred_api_json" else "CSV Público"
            )
            if dfii10_pts:
                vals = [v for _, v in dfii10_pts]
                last_val = vals[-1]
                macro_ctx["real_yield_10y"] = round(float(last_val), 3)
                if len(vals) >= 10:
                    win = vals[-20:]
                    mu = statistics.mean(win)
                    sd = statistics.stdev(win) if len(win) >= 2 else 0.0
                    z = ((last_val - mu) / sd) if sd > 0 else 0.0
                    macro_ctx["real_yield_z"] = round(float(z), 2)
                else:
                    macro_ctx["real_yield_z"] = 0.0
        except Exception as exc:
            warnings.append(f"No se pudo actualizar FRED DFII10: {_sanitize_error_message(exc, [fred_api_key])}")

        try:
            t10_pts, _ = fetch_macro.fetch_fred_points(
                "T10YIE",
                start_date,
                session=client,
                api_key=fred_api_key or None,
            )
            if t10_pts:
                macro_ctx["breakeven_10y"] = round(float(t10_pts[-1][1]), 3)
        except Exception as exc:
            warnings.append(f"No se pudo actualizar FRED T10YIE: {_sanitize_error_message(exc, [fred_api_key])}")

        for asset_key in watchlist:
            cfg = fetch_macro.CFTC_CONTRACTS.get(asset_key)
            if not cfg:
                continue
            try:
                records, dataset_used, warn = fetch_macro.fetch_cftc_asset(
                    asset_key, cfg, session=client, limit=120
                )
                if warn:
                    warnings.append(warn)
                if records:
                    cot_res = fetch_macro.compute_cot_metrics(
                        records,
                        asset_key=asset_key,
                        cfg=cfg,
                        dataset_used=dataset_used,
                        window=52,
                    )
                    cot_map[asset_key] = cot_res["summary"]
            except Exception as exc:
                warnings.append(f"COT {asset_key} omitido: {_sanitize_error_message(exc)}")
    finally:
        if own_session and hasattr(client, "close"):
            client.close()

    return macro_ctx, cot_map


def _fmt_num(val: Any) -> str:
    if val is None:
        return "N/D"
    return str(val)


def format_telegram_messages(report: dict[str, Any], max_chars: int = 4000) -> list[str]:
    """Formatea el reporte cuantitativo en mensajes HTML seguros para Telegram (<=4000 chars)."""
    ctx = report.get("session_context") or {}
    macro = report.get("macro_context") or {}
    analyses = report.get("assets") or []
    warnings = report.get("warnings") or []

    e = lambda v: html.escape(str(v))

    header_lines = [
        f"<b>MACRO TERMINAL FX | SESIÓN {e(ctx.get('session', 'AUTO'))}</b>",
        f"<i>{e(ctx.get('session_label', ''))}</i>",
        (
            f"Hora: <code>{e(ctx.get('ny_time', ''))}</code> | "
            f"Londres: <code>{e(ctx.get('london_time', ''))}</code> | "
            f"VE: <code>{e(ctx.get('caracas_time', ''))}</code>"
        ),
        (
            f"<b>Macro FRED</b> ({e(macro.get('fred_mode', 'N/D'))}): "
            f"DFII10=<code>{e(_fmt_num(macro.get('real_yield_10y')))}%</code> "
            f"(Z=<code>{e(_fmt_num(macro.get('real_yield_z')))}</code>) | "
            f"T10YIE=<code>{e(_fmt_num(macro.get('breakeven_10y')))}%</code>"
        ),
    ]

    asset_blocks: list[str] = []
    for item in analyses:
        sym = e(item.get("symbol", ""))
        src = e(item.get("data_source", "N/D"))
        price = e(_fmt_num(item.get("price")))
        verdict = e(item.get("verdict", "ESPERAR"))
        risk = e(_fmt_num(item.get("risk_pct")))
        trend_mode = e(item.get("trend_mode", "NEUTRO"))

        fase_0 = item.get("fase_0") or {}
        macro_cot = item.get("macro_cot") or {}
        htf = item.get("htf_structure") or {}
        daily_st = htf.get("daily") or {}
        h4_st = htf.get("h4") or {}
        tr = h4_st.get("trading_range") or daily_st.get("trading_range") or {}
        pools = item.get("pools") or {}
        sweeps = item.get("sweeps") or {}
        ltf = item.get("ltf") or {}
        tridente = item.get("tridente_h4") or {}
        node_flt = item.get("liquidity_node_filter") or {}
        plan = item.get("trade_plan")

        last_bos = daily_st.get("last_bos") or h4_st.get("last_bos")
        bos_txt = f"{last_bos['type']} @ {last_bos['level']}" if last_bos else "Sin BOS reciente"

        bull_sw = ", ".join(f"{s['pool']}({s['level']})" for s in sweeps.get("sweeps_bullish", [])[:2])
        bear_sw = ", ".join(f"{s['pool']}({s['level']})" for s in sweeps.get("sweeps_bearish", [])[:2])
        sweep_summary = []
        if bull_sw:
            sweep_summary.append(f"Alcistas: {bull_sw}")
        if bear_sw:
            sweep_summary.append(f"Bajistas: {bear_sw}")
        sweep_txt = " | ".join(sweep_summary) if sweep_summary else "Sin LG intradía reciente"

        poi = ltf.get("poi")
        poi_txt = (
            f"{poi['type']} [{poi['classification']}] Open={poi['open_entry']} / 50%={poi['eq_50']}"
            if poi
            else "Sin POI virgen inmediato"
        )
        inf = ltf.get("inf")
        inf_txt = f"{inf['type']} [{inf['low']} - {inf['high']}]" if inf else "Sin INF activa"

        lines = [
            f"<b>━━━ {sym} ({src}) | Precio: <code>{price}</code> ━━━</b>",
            f"• <b>Veredicto:</b> <code>{verdict}</code> | <b>Riesgo:</b> <code>{risk}%</code> | {trend_mode}",
            (
                f"• <b>Fase 0 (H4):</b> <code>{e(fase_0.get('fase', 'Indefinido'))}</code> "
                f"(ATR Rel=<code>{e(_fmt_num(fase_0.get('atr_relativo')))}</code>, "
                f"Slope=<code>{e(_fmt_num(fase_0.get('ema200_slope')))}%</code>)"
            ),
            (
                f"• <b>Macro/COT:</b> DFII10=<code>{e(macro_cot.get('macro_bias', 'NEUTRO'))}</code> | "
                f"COT 52s=<code>{e(_fmt_num(macro_cot.get('cot_pctl_52w')))}%</code> "
                f"({e(macro_cot.get('cot_regime', 'N/D'))})"
            ),
            (
                f"• <b>HTF &amp; Rango:</b> Bias <code>{e(htf.get('bias', 'NEUTRO'))}</code> | "
                f"{e(bos_txt)} | Zona TR: <code>{e(tr.get('zone', 'EQUILIBRIUM'))}</code> "
                f"(<code>{e(_fmt_num(tr.get('position_pct')))}%</code>)"
            ),
            (
                f"• <b>Albercas:</b> PWH=<code>{e(_fmt_num(pools.get('pwh')))}</code> PWL=<code>{e(_fmt_num(pools.get('pwl')))}</code> | "
                f"PDH=<code>{e(_fmt_num(pools.get('pdh')))}</code> PDL=<code>{e(_fmt_num(pools.get('pdl')))}</code> | "
                f"ARL=<code>{e(_fmt_num(pools.get('arl_l')))}..{e(_fmt_num(pools.get('arl_h')))}</code>"
            ),
            (
                f"• <b>Barridos/Nodos:</b> {e(sweep_txt)} | "
                f"Nodo cercano: <code>{e(_fmt_num(node_flt.get('nearest_pool')))}</code> "
                f"({'EN ZONA' if node_flt.get('near_pool') else 'FUERA'})"
            ),
            f"• <b>Tridente H4:</b> <code>{e(tridente.get('signal', 'NINGUNO'))}</code> | <b>INF:</b> {e(inf_txt)}",
            f"• <b>POI &amp; LTF:</b> {e(poi_txt)} — <i>{e(ltf.get('reason', ''))}</i>",
        ]

        if sweeps.get("htf_hierarchy_warning"):
            lines.append(f"⚠️ <b>{e(sweeps['htf_hierarchy_warning'])}</b>")
        if item.get("zone_warning"):
            lines.append(f"⚠️ <i>{e(item['zone_warning'])}</i>")

        if plan:
            lines.append(
                f"🎯 <b>Plan ({e(item.get('entry_model'))}):</b> Entry=<code>{e(plan['entry'])}</code> "
                f"(50%=<code>{e(_fmt_num(plan.get('entry_eq_50')))}</code>) | SL=<code>{e(plan['stop_loss'])}</code>\n"
                f"   TP1(IRL/BE)=<code>{e(plan['tp1_irl_be'])}</code> | "
                f"TP2(Daily)=<code>{e(plan['tp2_daily'])}</code> (<code>{e(plan['rr_tp2'])}R</code>) | "
                f"TP3(Weekly)=<code>{e(plan['tp3_weekly_erl'])}</code>\n"
                f"   <i>{e(plan['management'])}</i>"
            )
        asset_blocks.append("\n".join(lines))

    footer_block = ""
    if warnings:
        warn_lines = ["<b>Notas Técnicas / Fallbacks:</b>"] + [f"- {e(w)}" for w in warnings[:6]]
        footer_block = "\n".join(warn_lines)

    sections = ["\n".join(header_lines)] + asset_blocks + ([footer_block] if footer_block else [])

    chunks: list[str] = []
    current = ""
    for sec in sections:
        candidate = f"{current}\n\n{sec}".strip() if current else sec
        if len(candidate) <= max_chars:
            current = candidate
            continue
        if current:
            chunks.append(current)
            current = ""
        if len(sec) <= max_chars:
            current = sec
        else:
            part = ""
            for line in sec.splitlines():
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

    return chunks or ["<b>MACRO TERMINAL FX</b>: Sin contenido para mostrar."]


def _discover_telegram_chat_id(bot_token: str, client: Any) -> str:
    """Consulta getUpdates en Telegram como respaldo para recuperar el chat_id reciente."""
    try:
        resp = client.get(
            f"https://api.telegram.org/bot{bot_token}/getUpdates",
            timeout=15,
        )
        if getattr(resp, "status_code", 200) >= 400:
            return ""
        data = resp.json()
        if not isinstance(data, dict) or not data.get("ok"):
            return ""
        bot_own_id = bot_token.split(":", 1)[0] if ":" in bot_token else ""
        for upd in reversed(data.get("result") or []):
            if not isinstance(upd, dict):
                continue
            for key in ("message", "my_chat_member", "channel_post", "edited_message"):
                obj = upd.get(key)
                if isinstance(obj, dict):
                    chat = obj.get("chat")
                    if isinstance(chat, dict) and chat.get("id") is not None:
                        cand = str(chat["id"]).strip()
                        if cand and cand != bot_own_id:
                            return cand
    except Exception:
        return ""
    return ""


def send_telegram_messages(
    messages: list[str],
    bot_token: str,
    chat_id: str,
    session: Any = None,
) -> list[dict[str, Any]]:
    """Envía mensajes HTML exclusivos a Telegram validando respuesta y protegiendo credenciales."""
    token = (bot_token or "").strip()
    target_chat = (chat_id or "").strip()
    if not token:
        raise ValueError("Falta credencial TELEGRAM_BOT_TOKEN.")

    if session is not None:
        client = session
    else:
        import requests as requests_mod  # type: ignore

        client = requests_mod

    bot_own_id = token.split(":", 1)[0] if ":" in token else ""
    discovered_tried = False
    if not target_chat or (bot_own_id and target_chat == bot_own_id):
        discovered_tried = True
        discovered = _discover_telegram_chat_id(token, client)
        if discovered:
            target_chat = discovered
        else:
            raise ValueError(
                "Falta TELEGRAM_CHAT_ID (y getUpdates no encontró un chat reciente; envía /start al bot o configura TELEGRAM_CHAT_ID)."
            )

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    results: list[dict[str, Any]] = []

    for idx, text in enumerate(messages, start=1):
        for attempt in (1, 2):
            try:
                resp = client.post(
                    url,
                    json={
                        "chat_id": target_chat,
                        "text": text,
                        "parse_mode": "HTML",
                        "disable_web_page_preview": True,
                    },
                    timeout=15,
                )
            except Exception as exc:
                raise RuntimeError(_sanitize_error_message(exc, [token])) from None

            status = int(getattr(resp, "status_code", 200))
            data: Any = None
            try:
                data = resp.json()
            except Exception:
                data = None

            if status >= 400 or not isinstance(data, dict) or not data.get("ok"):
                desc = (
                    (data.get("description") if isinstance(data, dict) else None)
                    or getattr(resp, "text", None)
                    or f"HTTP {status}"
                )
                desc_lower = str(desc).lower()
                if (
                    idx == 1
                    and attempt == 1
                    and not discovered_tried
                    and ("bots can't send messages to bots" in desc_lower or "chat not found" in desc_lower)
                ):
                    discovered_tried = True
                    discovered = _discover_telegram_chat_id(token, client)
                    if discovered and discovered != target_chat:
                        target_chat = discovered
                        continue
                raise RuntimeError(
                    _sanitize_error_message(f"Telegram HTTP {status} (mensaje #{idx}): {desc}", [token])
                )

            msg_id = (data.get("result") or {}).get("message_id")
            results.append({"chunk": idx, "ok": True, "message_id": msg_id, "chars": len(text)})
            break

    return results


def run_session_pipeline(
    session_name: str = "auto",
    watchlist: Optional[list[str]] = None,
    enforce_window: bool = False,
    dry_run: bool = False,
    output_path: Optional[str | Path] = "session_alert_latest.json",
    now_utc: Optional[datetime] = None,
    http_session: Any = None,
    td_client: Optional[TwelveDataClient] = None,
) -> dict[str, Any]:
    """Ejecuta el flujo completo de sesión y notifica exclusivamente a Telegram."""
    if enforce_window:
        active_now, detected_session, ctx = should_run_in_schedule_window(now_utc=now_utc)
        if not active_now:
            skipped_payload = {
                "status": "SKIPPED_OUTSIDE_WINDOW",
                "session_context": ctx,
                "reason": "Ejecución cron fuera de la ventana exacta DST de apertura (Asia/Londres/NY).",
            }
            if output_path:
                fetch_macro.atomic_write_json(output_path, skipped_payload)
            return skipped_payload
        ctx = detect_session_context(now_utc=now_utc, forced_session=detected_session)
    else:
        ctx = detect_session_context(now_utc=now_utc, forced_session=session_name)

    active_watchlist = [
        sym.strip().upper()
        for sym in (watchlist or ["XAUUSD", "USTECH100"])
        if sym.strip()
    ]

    fred_key = get_secret_from_env("FRED_API_KEY")
    twelve_key = get_secret_from_env("TWELVE_DATA_API_KEY")
    tg_token = get_secret_from_env("TELEGRAM_BOT_TOKEN")
    tg_chat_id = get_secret_from_env("TELEGRAM_CHAT_ID")

    warnings: list[str] = []
    if not fred_key:
        warnings.append("FRED_API_KEY no configurada; DFII10/T10YIE descargado vía CSV público.")
    if not twelve_key and td_client is None:
        warnings.append("TWELVE_DATA_API_KEY no configurada; precios obtenidos vía Yahoo Finance.")

    client_td = td_client or (
        TwelveDataClient(api_key=twelve_key, session=http_session) if twelve_key else None
    )

    macro_ctx, cot_map = fetch_macro_and_cot_context(
        watchlist=active_watchlist,
        fred_api_key=fred_key,
        warnings=warnings,
        session=http_session,
    )

    analyses: list[dict[str, Any]] = []
    for asset_key in active_watchlist:
        mkt_frames = fetch_asset_multi_tf(asset_key=asset_key, td_client=client_td, warnings=warnings)
        evaluation = smc_strategy.evaluate_asset_strategy(
            symbol=asset_key,
            df_daily=mkt_frames["daily"],
            df_h4=mkt_frames["h4"],
            df_m15=mkt_frames["m15"],
            df_m5=mkt_frames["m5"],
            macro_context=macro_ctx,
            cot_summary=cot_map.get(asset_key),
        )
        evaluation["data_source"] = mkt_frames["source"]
        analyses.append(evaluation)

    report: dict[str, Any] = {
        "status": "OK",
        "generated_at": datetime.now(TZ_UTC).isoformat(),
        "session_context": ctx,
        "macro_context": macro_ctx,
        "watchlist": active_watchlist,
        "assets": analyses,
        "warnings": warnings,
    }

    messages = format_telegram_messages(report)
    report["telegram_preview_chunks"] = len(messages)

    if dry_run:
        report["telegram_delivery"] = {
            "dry_run": True,
            "sent": False,
            "chunks": len(messages),
        }
        report["telegram_messages_preview"] = messages
    else:
        delivery = send_telegram_messages(
            messages=messages,
            bot_token=tg_token,
            chat_id=tg_chat_id,
            session=http_session,
        )
        report["telegram_delivery"] = {
            "dry_run": False,
            "sent": True,
            "chunks": len(delivery),
            "results": delivery,
        }

    if output_path:
        fetch_macro.atomic_write_json(output_path, report)

    return report


def _parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Análisis cuantitativo SMC + Albercas por sesión (Asia/Londres/NY) con alertas a Telegram."
    )
    parser.add_argument(
        "--session",
        default="auto",
        choices=["auto", "ASIA", "LONDON", "NY", "asia", "london", "ny"],
        help="Sesión a evaluar ('auto', 'ASIA', 'LONDON' o 'NY').",
    )
    parser.add_argument(
        "--watchlist",
        default="XAUUSD,USTECH100",
        help="Lista de activos separada por coma (ej. 'XAUUSD,USTECH100,EURUSD,USDJPY').",
    )
    parser.add_argument(
        "--enforce-window",
        action="store_true",
        help="Omite ejecución si el horario actual UTC no coincide con la ventana exacta DST de apertura.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Genera reporte y mensajes sin enviar a Telegram.",
    )
    parser.add_argument(
        "--output",
        default="session_alert_latest.json",
        help="Ruta del reporte JSON resultante.",
    )
    return parser.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = _parse_args(argv)
    watchlist = [s.strip().upper() for s in args.watchlist.split(",") if s.strip()]
    result = run_session_pipeline(
        session_name=args.session,
        watchlist=watchlist,
        enforce_window=args.enforce_window,
        dry_run=args.dry_run,
        output_path=args.output,
    )
    status = result.get("status")
    session_id = (result.get("session_context") or {}).get("session")
    print(f"[session_alerts] status={status} session={session_id} chunks={result.get('telegram_preview_chunks', 0)}")
    if args.dry_run and result.get("telegram_messages_preview"):
        for idx, msg in enumerate(result["telegram_messages_preview"], start=1):
            print(f"--- TELEGRAM DRY-RUN CHUNK {idx} ({len(msg)} chars) ---")
            print(msg)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
