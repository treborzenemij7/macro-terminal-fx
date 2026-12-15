"""Motor Macro-Cuantitativo + CFTC Commitments of Traders (5 Activos).

Descarga datos macro de FRED (DFII10, T10YIE), precios de mercado vía Yahoo Finance
y posicionamiento semanal CFTC COT vía API pública Socrata para:
  - XAUUSD (088691 — Disaggregated Futures Only, fallback Legacy)
  - USTECH100 (209742 — TFF Futures Only, fallback Legacy)
  - DXY (098662 — TFF Futures Only, fallback Legacy)
  - EURUSD (099741 — TFF Futures Only, fallback Legacy)
  - USDJPY (097741 — TFF Futures Only, fallback Legacy, inverso a USD/JPY)

Las funciones de análisis COT, percentiles históricos de 52 semanas, divergencias
intermercado y sanitización JSON están implementadas en Python puro para garantizar
portabilidad y pruebas unitarias deterministas sin acoplamiento estricto a red.
"""

from __future__ import annotations

import csv
import io
import json
import math
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

ASSETS_ORDER = ["XAUUSD", "USTECH100", "DXY", "EURUSD", "USDJPY"]

INVERSE_REAL_YIELD_ASSETS = {"XAUUSD", "USTECH100", "EURUSD"}
DIRECT_REAL_YIELD_ASSETS = {"DXY", "USDJPY"}

ASSET_TICKER_CANDIDATES: dict[str, list[str]] = {
    "XAUUSD": ["XAUUSD=X", "GC=F"],
    "USTECH100": ["NQ=F", "^NDX"],
    "DXY": ["DX-Y.NYB"],
    "US10Y": ["^TNX"],
    "EURUSD": ["EURUSD=X"],
    "USDJPY": ["USDJPY=X"],
    "GBPUSD": ["GBPUSD=X"],
}

CFTC_BASE_URL = "https://publicreporting.cftc.gov/resource/{dataset}.json"

CFTC_CONTRACTS: dict[str, dict[str, Any]] = {
    "XAUUSD": {
        "code": "088691",
        "label": "XAUUSD",
        "spot_symbol": "XAUUSD (Spot / GC=F)",
        "primary_dataset": "72hh-3qpy",
        "report_type": "Disaggregated Futures Only",
        "trader_group": "Managed Money",
        "long_cols": ["m_money_positions_long_all"],
        "short_cols": ["m_money_positions_short_all"],
        "secondary_label": "Prod/Merc",
        "secondary_long": ["prod_merc_positions_long"],
        "secondary_short": ["prod_merc_positions_short"],
        "fallback_dataset": "6dca-aqww",
        "fallback_trader_group": "Non-Commercial",
        "fallback_long_cols": ["noncomm_positions_long_all"],
        "fallback_short_cols": ["noncomm_positions_short_all"],
        "fallback_secondary_label": "Commercials",
        "fallback_secondary_long": ["comm_positions_long_all"],
        "fallback_secondary_short": ["comm_positions_short_all"],
        "inverse_to_spot": False,
        "inverse_note": None,
    },
    "USTECH100": {
        "code": "209742",
        "label": "USTECH100",
        "spot_symbol": "USTECH100 (NQ=F / ^NDX)",
        "primary_dataset": "gpe5-46if",
        "report_type": "TFF Futures Only",
        "trader_group": "Leveraged Funds",
        "long_cols": ["lev_money_positions_long", "lev_money_positions_long_all"],
        "short_cols": ["lev_money_positions_short", "lev_money_positions_short_all"],
        "secondary_label": "Asset Managers",
        "secondary_long": ["asset_mgr_positions_long", "asset_mgr_positions_long_all"],
        "secondary_short": ["asset_mgr_positions_short", "asset_mgr_positions_short_all"],
        "fallback_dataset": "6dca-aqww",
        "fallback_trader_group": "Non-Commercial",
        "fallback_long_cols": ["noncomm_positions_long_all"],
        "fallback_short_cols": ["noncomm_positions_short_all"],
        "fallback_secondary_label": "Commercials",
        "fallback_secondary_long": ["comm_positions_long_all"],
        "fallback_secondary_short": ["comm_positions_short_all"],
        "inverse_to_spot": False,
        "inverse_note": None,
    },
    "DXY": {
        "code": "098662",
        "label": "US Dollar Index (ICE)",
        "spot_symbol": "DXY · DX-Y.NYB",
        "primary_dataset": "gpe5-46if",
        "report_type": "TFF Futures Only",
        "trader_group": "Leveraged Funds",
        "long_cols": ["lev_money_positions_long", "lev_money_positions_long_all"],
        "short_cols": ["lev_money_positions_short", "lev_money_positions_short_all"],
        "secondary_label": "Asset Managers",
        "secondary_long": ["asset_mgr_positions_long", "asset_mgr_positions_long_all"],
        "secondary_short": ["asset_mgr_positions_short", "asset_mgr_positions_short_all"],
        "fallback_dataset": "6dca-aqww",
        "fallback_trader_group": "Non-Commercial",
        "fallback_long_cols": ["noncomm_positions_long_all"],
        "fallback_short_cols": ["noncomm_positions_short_all"],
        "fallback_secondary_label": "Commercials",
        "fallback_secondary_long": ["comm_positions_long_all"],
        "fallback_secondary_short": ["comm_positions_short_all"],
        "inverse_to_spot": False,
        "inverse_note": None,
    },
    "EURUSD": {
        "code": "099741",
        "label": "Euro FX (CME)",
        "spot_symbol": "EUR/USD · EURUSD=X",
        "primary_dataset": "gpe5-46if",
        "report_type": "TFF Futures Only",
        "trader_group": "Leveraged Funds",
        "long_cols": ["lev_money_positions_long", "lev_money_positions_long_all"],
        "short_cols": ["lev_money_positions_short", "lev_money_positions_short_all"],
        "secondary_label": "Asset Managers",
        "secondary_long": ["asset_mgr_positions_long", "asset_mgr_positions_long_all"],
        "secondary_short": ["asset_mgr_positions_short", "asset_mgr_positions_short_all"],
        "fallback_dataset": "6dca-aqww",
        "fallback_trader_group": "Non-Commercial",
        "fallback_long_cols": ["noncomm_positions_long_all"],
        "fallback_short_cols": ["noncomm_positions_short_all"],
        "fallback_secondary_label": "Commercials",
        "fallback_secondary_long": ["comm_positions_long_all"],
        "fallback_secondary_short": ["comm_positions_short_all"],
        "inverse_to_spot": False,
        "inverse_note": None,
    },
    "USDJPY": {
        "code": "097741",
        "label": "Japanese Yen (CME)",
        "spot_symbol": "USD/JPY · USDJPY=X",
        "primary_dataset": "gpe5-46if",
        "report_type": "TFF Futures Only",
        "trader_group": "Leveraged Funds",
        "long_cols": ["lev_money_positions_long", "lev_money_positions_long_all"],
        "short_cols": ["lev_money_positions_short", "lev_money_positions_short_all"],
        "secondary_label": "Asset Managers",
        "secondary_long": ["asset_mgr_positions_long", "asset_mgr_positions_long_all"],
        "secondary_short": ["asset_mgr_positions_short", "asset_mgr_positions_short_all"],
        "fallback_dataset": "6dca-aqww",
        "fallback_trader_group": "Non-Commercial",
        "fallback_long_cols": ["noncomm_positions_long_all"],
        "fallback_short_cols": ["noncomm_positions_short_all"],
        "fallback_secondary_label": "Commercials",
        "fallback_secondary_long": ["comm_positions_long_all"],
        "fallback_secondary_short": ["comm_positions_short_all"],
        "inverse_to_spot": True,
        "inverse_note": (
            "Futuro CME cotizado en JPY/USD (inverso al par spot USD/JPY): "
            "Neto Largo institucional en futuros JPY implica sesgo bajista en USD/JPY."
        ),
    },
}

DEFAULT_HEADERS = {
    "User-Agent": "MacroQuantTerminal/2.0 (FastAPI; Institutional Research)"
}


def pick_first_value(row: dict[str, Any], candidates: list[str]) -> Optional[float]:
    """Devuelve el primer valor numérico finito encontrado entre las claves candidatas."""
    if not isinstance(row, dict):
        return None
    for key in candidates:
        if key not in row:
            continue
        raw = row[key]
        if raw is None or raw == "":
            continue
        try:
            num = float(raw)
        except (TypeError, ValueError):
            continue
        if math.isfinite(num):
            return num
    return None


def parse_cftc_rows(
    rows: list[dict[str, Any]],
    cfg: dict[str, Any],
    dataset_used: str,
) -> list[dict[str, Any]]:
    """Normaliza filas crudas de la API Socrata CFTC, deduplica por fecha y ordena ascendente."""
    if not rows:
        return []

    is_fallback = dataset_used == cfg.get("fallback_dataset", "6dca-aqww")
    long_cols = cfg["fallback_long_cols"] if is_fallback else cfg["long_cols"]
    short_cols = cfg["fallback_short_cols"] if is_fallback else cfg["short_cols"]
    sec_long_cols = cfg["fallback_secondary_long"] if is_fallback else cfg["secondary_long"]
    sec_short_cols = cfg["fallback_secondary_short"] if is_fallback else cfg["secondary_short"]

    by_date: dict[str, dict[str, Any]] = {}

    for row in rows:
        if not isinstance(row, dict):
            continue
        raw_date = str(
            row.get("report_date_as_yyyy_mm_dd")
            or row.get("date")
            or ""
        ).strip()
        if len(raw_date) < 10:
            continue
        date_str = raw_date[:10]
        try:
            datetime.strptime(date_str, "%Y-%m-%d")
        except ValueError:
            continue

        long_val = pick_first_value(row, long_cols)
        short_val = pick_first_value(row, short_cols)
        if long_val is None or short_val is None:
            continue

        long_int = int(round(long_val))
        short_int = int(round(short_val))
        net_int = long_int - short_int

        sec_long = pick_first_value(row, sec_long_cols)
        sec_short = pick_first_value(row, sec_short_cols)
        sec_net: Optional[int] = None
        if sec_long is not None and sec_short is not None:
            sec_net = int(round(sec_long - sec_short))

        oi_val = pick_first_value(row, ["open_interest_all", "open_interest"])
        oi_int: Optional[int] = None
        net_pct_oi: Optional[float] = None
        if oi_val is not None and oi_val > 0:
            oi_int = int(round(oi_val))
            net_pct_oi = round((net_int / oi_int) * 100.0, 2)

        market_name = str(
            row.get("market_and_exchange_names")
            or row.get("contract_market_name")
            or cfg.get("label", "")
        ).strip()

        parsed = {
            "date": date_str,
            "long": long_int,
            "short": short_int,
            "net": net_int,
            "secondary_net": sec_net,
            "open_interest": oi_int,
            "net_pct_oi": net_pct_oi,
            "market_name": market_name,
        }

        existing = by_date.get(date_str)
        if existing is None or (oi_int or 0) > (existing.get("open_interest") or 0):
            by_date[date_str] = parsed

    return [by_date[d] for d in sorted(by_date.keys())]


def classify_cot_regime(percentile: float) -> tuple[str, str]:
    """Clasifica el percentil histórico (0-100) en un régimen de posicionamiento."""
    if percentile >= 85.0:
        return "EXTREME_LONG", "Extremo Largo"
    if percentile >= 65.0:
        return "BULLISH", "Alcista"
    if percentile <= 15.0:
        return "EXTREME_SHORT", "Extremo Corto"
    if percentile <= 35.0:
        return "BEARISH", "Bajista"
    return "NEUTRAL", "Neutro"


def compute_cot_metrics(
    records: list[dict[str, Any]],
    asset_key: Optional[str] = None,
    cfg: Optional[dict[str, Any]] = None,
    dataset_used: Optional[str] = None,
    window: int = 52,
) -> dict[str, Any]:
    """Calcula cambio semanal, percentil móvil de 52 semanas, índice COT y resumen."""
    resolved_cfg = cfg or (CFTC_CONTRACTS.get(asset_key or "") if asset_key else {}) or {}
    ds = dataset_used or resolved_cfg.get("primary_dataset", "")
    is_fallback = bool(resolved_cfg) and ds == resolved_cfg.get("fallback_dataset")
    trader_group = (
        resolved_cfg.get("fallback_trader_group")
        if is_fallback
        else resolved_cfg.get("trader_group", "Institutional")
    )
    secondary_label = (
        resolved_cfg.get("fallback_secondary_label")
        if is_fallback
        else resolved_cfg.get("secondary_label", "Secondary")
    )

    if not records:
        return {
            "summary": {
                "asset": asset_key,
                "code": resolved_cfg.get("code", ""),
                "label": resolved_cfg.get("label", asset_key or ""),
                "spot_symbol": resolved_cfg.get("spot_symbol", ""),
                "dataset": ds,
                "trader_group": trader_group,
                "secondary_label": secondary_label,
                "inverse_to_spot": bool(resolved_cfg.get("inverse_to_spot", False)),
                "inverse_note": resolved_cfg.get("inverse_note"),
                "report_date": None,
                "weeks_available": 0,
                "window_weeks": window,
                "long": None,
                "short": None,
                "net": None,
                "wow_change": None,
                "secondary_net": None,
                "open_interest": None,
                "net_pct_oi": None,
                "percentile_52w": None,
                "cot_index_52w": None,
                "min_52w": None,
                "max_52w": None,
                "regime": "NO_DATA",
                "regime_label": "Sin Datos",
                "market_name": resolved_cfg.get("label", ""),
            },
            "weekly": [],
        }

    ordered = sorted(records, key=lambda r: r["date"])
    enriched: list[dict[str, Any]] = []
    parsed_dates = [datetime.strptime(r["date"], "%Y-%m-%d") for r in ordered]

    for idx, rec in enumerate(ordered):
        wow_change: Optional[int] = None
        if idx > 0 and (parsed_dates[idx] - parsed_dates[idx - 1]).days <= 14:
            wow_change = int(rec["net"]) - int(ordered[idx - 1]["net"])

        start_idx = max(0, idx - window + 1)
        hist = [int(r["net"]) for r in ordered[start_idx : idx + 1]]
        current_net = int(rec["net"])
        less_or_equal = sum(1 for val in hist if val <= current_net)
        percentile_52w = round((less_or_equal / len(hist)) * 100.0, 1)

        min_w = min(hist)
        max_w = max(hist)
        if max_w == min_w:
            cot_index_52w = 50.0
        else:
            cot_index_52w = round(((current_net - min_w) / (max_w - min_w)) * 100.0, 1)

        regime, regime_label = classify_cot_regime(percentile_52w)

        enriched.append(
            {
                "date": rec["date"],
                "long": int(rec["long"]),
                "short": int(rec["short"]),
                "net": current_net,
                "wow_change": wow_change,
                "secondary_net": rec.get("secondary_net"),
                "open_interest": rec.get("open_interest"),
                "net_pct_oi": rec.get("net_pct_oi"),
                "percentile_52w": percentile_52w,
                "cot_index_52w": cot_index_52w,
                "min_52w": min_w,
                "max_52w": max_w,
                "regime": regime,
                "regime_label": regime_label,
                "market_name": rec.get("market_name", ""),
            }
        )

    weekly_out = enriched[-window:]
    latest = weekly_out[-1]

    summary = {
        "asset": asset_key,
        "code": resolved_cfg.get("code", ""),
        "label": resolved_cfg.get("label", asset_key or ""),
        "spot_symbol": resolved_cfg.get("spot_symbol", ""),
        "dataset": ds,
        "trader_group": trader_group,
        "secondary_label": secondary_label,
        "inverse_to_spot": bool(resolved_cfg.get("inverse_to_spot", False)),
        "inverse_note": resolved_cfg.get("inverse_note"),
        "report_date": latest["date"],
        "weeks_available": len(ordered),
        "window_weeks": min(window, len(ordered)),
        "long": latest["long"],
        "short": latest["short"],
        "net": latest["net"],
        "wow_change": latest["wow_change"],
        "secondary_net": latest["secondary_net"],
        "open_interest": latest["open_interest"],
        "net_pct_oi": latest["net_pct_oi"],
        "percentile_52w": latest["percentile_52w"],
        "cot_index_52w": latest["cot_index_52w"],
        "min_52w": latest["min_52w"],
        "max_52w": latest["max_52w"],
        "regime": latest["regime"],
        "regime_label": latest["regime_label"],
        "market_name": latest.get("market_name") or resolved_cfg.get("label", ""),
    }

    return {"summary": summary, "weekly": weekly_out}


def compute_asset_divergence(asset: str, asset_z: float, real_yield_z: float) -> float:
    """Calcula el Z-Score de divergencia estructural respecto al Tipo Real 10Y (DFII10).

    - Activos de correlación inversa (XAUUSD, USTECH100, EURUSD):
      -(real_yield_z + asset_z). Si DFII10 cae y el activo también cae, el score es > +1.5.
    - Activos de correlación directa con diferencial de tipos USD (DXY, USDJPY):
      (real_yield_z - asset_z). Si DFII10 sube y el dólar no acompaña, el score es > +1.5.
    """
    if asset in INVERSE_REAL_YIELD_ASSETS:
        score = -(float(real_yield_z) + float(asset_z))
    else:
        score = float(real_yield_z) - float(asset_z)
    if not math.isfinite(score):
        return 0.0
    return round(score, 4)


def detect_macro_alerts(
    kpis: dict[str, Any],
    cot_summary: dict[str, dict[str, Any]],
    latest_row: dict[str, Any],
) -> list[dict[str, Any]]:
    """Detecta alertas automáticas de divergencia macro (|Z| >= 1.5) y extremos COT 52s."""
    alerts: list[dict[str, Any]] = []
    latest_date = str(latest_row.get("Date", ""))[:10]

    for asset in ASSETS_ORDER:
        div_key = f"div_{asset}"
        div_val = latest_row.get(div_key)
        if isinstance(div_val, (int, float)) and math.isfinite(div_val) and abs(div_val) >= 1.5:
            is_bullish = div_val >= 1.5
            severity = "HIGH" if abs(div_val) >= 2.0 else "MEDIUM"
            bias = "ALCISTA" if is_bullish else "BAJISTA"
            corr_type = "correlación inversa vs DFII10" if asset in INVERSE_REAL_YIELD_ASSETS else "diferencial directo vs DFII10"
            alerts.append(
                {
                    "id": f"auto-div-{asset}-{latest_date or 'live'}",
                    "asset": asset,
                    "type": "DIVERGENCE",
                    "severity": severity,
                    "bias": bias,
                    "title": (
                        f"{asset}: Divergencia {'Alcista Asimétrica' if is_bullish else 'Bajista / Sobreextensión'} "
                        f"({div_val:+.2f}σ)"
                    ),
                    "detail": (
                        f"Score {div_val:+.2f}σ ({corr_type}). "
                        f"DFII10 actual {kpis.get('real_yield_10y', '--')}% (Z={kpis.get('real_yield_z', '--')})."
                    ),
                    "metric_label": "Divergence Z",
                    "metric_value": round(float(div_val), 2),
                    "date": latest_date,
                }
            )

        cot_item = cot_summary.get(asset) or {}
        pctl = cot_item.get("percentile_52w")
        if isinstance(pctl, (int, float)) and math.isfinite(pctl) and (pctl >= 85.0 or pctl <= 15.0):
            extreme_high = pctl >= 85.0
            severity = "HIGH" if (pctl >= 92.0 or pctl <= 8.0) else "MEDIUM"
            if cot_item.get("inverse_to_spot"):
                bias = "BAJISTA" if extreme_high else "ALCISTA"
                spot_hint = (
                    "Extremo largo en futuros JPY/USD sugiere presión bajista o riesgo de squeeze en USD/JPY."
                    if extreme_high
                    else "Extremo corto en futuros JPY/USD sugiere presión alcista o cobertura en USD/JPY."
                )
            else:
                bias = "ALCISTA" if extreme_high else "BAJISTA"
                spot_hint = (
                    "Posicionamiento saturado en compras (Pctl ≥ 85%); vigilar agotamiento o continuación de tendencia."
                    if extreme_high
                    else "Posicionamiento saturado en ventas (Pctl ≤ 15%); vigilar capitulación o giro de flujo."
                )

            net_val = cot_item.get("net")
            net_txt = f"{net_val:+,}" if isinstance(net_val, int) else "--"
            alerts.append(
                {
                    "id": f"auto-cot-{asset}-{cot_item.get('report_date') or 'live'}",
                    "asset": asset,
                    "type": "COT_EXTREME",
                    "severity": severity,
                    "bias": bias,
                    "title": (
                        f"{asset} COT ({cot_item.get('code', '')}): "
                        f"Percentil 52s en {pctl:.1f}% ({cot_item.get('regime_label', '')})"
                    ),
                    "detail": f"Neto {cot_item.get('trader_group', '')}: {net_txt} contratos. {spot_hint}",
                    "metric_label": "COT Pctl 52s",
                    "metric_value": round(float(pctl), 1),
                    "date": str(cot_item.get("report_date") or latest_date),
                }
            )

    severity_rank = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
    alerts.sort(key=lambda item: (severity_rank.get(item.get("severity", "LOW"), 9), -abs(float(item.get("metric_value") or 0))))
    return alerts


def sanitize_for_json(obj: Any) -> Any:
    """Convierte recursivamente NaN/Inf, timestamps y escalares NumPy a JSON estricto."""
    if obj is None or isinstance(obj, (bool, str, int)):
        return obj
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {str(k): sanitize_for_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [sanitize_for_json(item) for item in obj]
    if hasattr(obj, "item") and callable(obj.item):
        try:
            return sanitize_for_json(obj.item())
        except Exception:
            pass
    if hasattr(obj, "isoformat") and callable(obj.isoformat):
        try:
            iso = obj.isoformat()
            return None if iso == "NaT" else iso
        except Exception:
            return None
    text = str(obj)
    if text in {"NaT", "nan", "NaN", "inf", "-inf", "None", "<NA>"}:
        return None
    return text


def atomic_write_json(path: str | Path, payload: dict[str, Any]) -> Path:
    """Escribe JSON válido (sin NaN/Infinity) de forma atómica usando archivo temporal + replace."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_name(f"{target.name}.tmp")
    clean_payload = sanitize_for_json(payload)
    with tmp_path.open("w", encoding="utf-8") as fh:
        json.dump(clean_payload, fh, ensure_ascii=False, indent=2, allow_nan=False)
    os.replace(tmp_path, target)
    return target


def _import_live_dependencies():
    missing: list[str] = []
    deps: dict[str, Any] = {}
    for mod_name in ("numpy", "pandas", "requests", "yfinance"):
        try:
            deps[mod_name] = __import__(mod_name)
        except ImportError:
            missing.append(mod_name)
    if missing:
        raise ImportError(
            "Faltan librerías necesarias para la descarga en vivo: "
            + ", ".join(missing)
            + ". Instala con: pip install -r requirements.txt"
        )
    return deps["numpy"], deps["pandas"], deps["requests"], deps["yfinance"]


def parse_fred_observations(observations: list[dict[str, Any]]) -> list[tuple[str, float]]:
    """Convierte observaciones JSON de FRED filtrando valores '.' o inválidos."""
    if not isinstance(observations, list):
        return []
    deduped: dict[str, float] = {}
    for row in observations:
        if not isinstance(row, dict):
            continue
        raw_date = str(row.get("date") or "").strip()[:10]
        if len(raw_date) != 10:
            continue
        try:
            datetime.strptime(raw_date, "%Y-%m-%d")
        except ValueError:
            continue
        raw_val = row.get("value")
        if raw_val is None:
            continue
        val_str = str(raw_val).strip()
        if not val_str or val_str == ".":
            continue
        try:
            num = float(val_str)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(num):
            continue
        deduped[raw_date] = num
    return sorted(deduped.items(), key=lambda item: item[0])


def parse_fred_csv(csv_text: str, start_date: str = "") -> list[tuple[str, float]]:
    """Parsea CSV público fredgraph.csv en Python puro filtrando '.' o filas inválidas."""
    if not csv_text:
        return []
    deduped: dict[str, float] = {}
    reader = csv.reader(io.StringIO(csv_text))
    for row in reader:
        if len(row) < 2:
            continue
        raw_date = str(row[0] or "").strip()[:10]
        if len(raw_date) != 10:
            continue
        try:
            datetime.strptime(raw_date, "%Y-%m-%d")
        except ValueError:
            continue
        if start_date and raw_date < start_date:
            continue
        raw_val = str(row[1] or "").strip()
        if not raw_val or raw_val == ".":
            continue
        try:
            num = float(raw_val)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(num):
            continue
        deduped[raw_date] = num
    return sorted(deduped.items(), key=lambda item: item[0])


def fetch_fred_points(
    series_id: str,
    start_date: str,
    session: Any = None,
    api_key: Optional[str] = None,
) -> tuple[list[tuple[str, float]], str]:
    """Obtiene observaciones FRED en Python puro vía API JSON oficial con fallback automático a CSV."""
    if session is None:
        import requests  # type: ignore

        client = requests
    else:
        client = session

    resolved_key = (
        api_key
        if api_key is not None
        else (os.getenv("FRED_API_KEY") or os.getenv("FRED_KEY") or os.getenv("FRED_TOKEN") or "")
    ).strip()

    if resolved_key:
        try:
            api_url = "https://api.stlouisfed.org/fred/series/observations"
            resp = client.get(
                api_url,
                params={
                    "series_id": series_id,
                    "api_key": resolved_key,
                    "file_type": "json",
                    "observation_start": start_date,
                    "sort_order": "asc",
                },
                headers=DEFAULT_HEADERS,
                timeout=15,
            )
            resp.raise_for_status()
            payload = resp.json()
            observations = payload.get("observations") if isinstance(payload, dict) else []
            parsed = parse_fred_observations(observations or [])
            filtered = [pt for pt in parsed if not start_date or pt[0] >= start_date]
            if filtered:
                return filtered, "fred_api_json"
        except Exception:
            pass

    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"
    resp = client.get(url, headers=DEFAULT_HEADERS, timeout=15)
    resp.raise_for_status()
    csv_points = parse_fred_csv(getattr(resp, "text", ""), start_date=start_date)
    if not csv_points:
        raise ValueError(f"Serie FRED {series_id} sin datos.")
    return csv_points, "fred_csv"


def fetch_fred_series(
    series_id: str,
    start_date: str,
    session: Any = None,
    api_key: Optional[str] = None,
):
    """Descarga una serie FRED vía API JSON oficial (si hay FRED_API_KEY) con fallback a CSV."""
    _, pd, requests, _ = _import_live_dependencies()
    points, _ = fetch_fred_points(
        series_id=series_id,
        start_date=start_date,
        session=session or requests,
        api_key=api_key,
    )
    idx = pd.to_datetime([dt for dt, _ in points]).tz_localize(None).normalize()
    series = pd.Series([val for _, val in points], index=idx, dtype="float64")
    series = series[~series.index.duplicated(keep="last")].sort_index()
    series = series[series.index >= pd.Timestamp(start_date)].ffill()
    series.name = series_id
    return series


def resolve_preferred_ticker(
    available_counts: dict[str, int],
    candidates: list[str],
    min_rows: int = 30,
) -> Optional[str]:
    """Selecciona el primer ticker candidato con suficientes observaciones válidas."""
    for ticker in candidates:
        if available_counts.get(ticker, 0) >= min_rows:
            return ticker
    best_ticker: Optional[str] = None
    best_count = 0
    for ticker in candidates:
        cnt = available_counts.get(ticker, 0)
        if cnt > best_count:
            best_count = cnt
            best_ticker = ticker
    return best_ticker


def fetch_market_data(start_date: str):
    """Descarga precios de cierre desde Yahoo Finance con fallback automático de tickers."""
    _, pd, _, yf = _import_live_dependencies()
    all_tickers = list(
        dict.fromkeys(t for cand in ASSET_TICKER_CANDIDATES.values() for t in cand)
    )
    raw = yf.download(
        all_tickers,
        start=start_date,
        auto_adjust=False,
        progress=False,
    )
    if raw is None or raw.empty:
        raise ValueError("Yahoo Finance devolvió un DataFrame vacío.")

    if isinstance(raw.columns, pd.MultiIndex):
        level0 = set(raw.columns.get_level_values(0))
        if "Close" in level0:
            close_raw = raw["Close"].copy()
        elif "Adj Close" in level0:
            close_raw = raw["Adj Close"].copy()
        else:
            close_raw = raw.xs("Close", axis=1, level=1).copy()
    elif "Close" in raw.columns:
        close_raw = raw[["Close"]].copy()
        close_raw.columns = [all_tickers[0]]
    else:
        close_raw = raw.copy()

    counts = {
        col: int(close_raw[col].dropna().shape[0])
        for col in close_raw.columns
    }
    selected_series: dict[str, Any] = {}
    market_sources: dict[str, str] = {}
    for asset_key, candidates in ASSET_TICKER_CANDIDATES.items():
        chosen = resolve_preferred_ticker(counts, candidates, min_rows=30)
        if chosen and chosen in close_raw.columns:
            selected_series[asset_key] = close_raw[chosen]
            market_sources[asset_key] = chosen

    close_df = pd.DataFrame(selected_series, index=close_raw.index)
    close_df.index = pd.to_datetime(close_df.index).tz_localize(None).normalize()
    close_df = close_df[~close_df.index.duplicated(keep="last")].sort_index().ffill()
    return close_df, market_sources


def fetch_cftc_asset(
    asset_key: str,
    cfg: dict[str, Any],
    session: Any = None,
    limit: int = 120,
) -> tuple[list[dict[str, Any]], str, Optional[str]]:
    """Consulta CFTC Socrata para un contrato específico con fallback automático a Legacy."""
    if session is None:
        import requests  # type: ignore

        client = requests
    else:
        client = session
    datasets = [cfg["primary_dataset"], cfg.get("fallback_dataset", "6dca-aqww")]
    codes_to_try = [cfg["code"]]
    stripped_code = cfg["code"].lstrip("0")
    if stripped_code and stripped_code != cfg["code"]:
        codes_to_try.append(stripped_code)

    errors: list[str] = []
    for dataset in datasets:
        url = CFTC_BASE_URL.format(dataset=dataset)
        for code in codes_to_try:
            try:
                resp = client.get(
                    url,
                    params={
                        "cftc_contract_market_code": code,
                        "$order": "report_date_as_yyyy_mm_dd DESC",
                        "$limit": str(limit),
                    },
                    headers=DEFAULT_HEADERS,
                    timeout=20,
                )
                resp.raise_for_status()
                rows = resp.json()
                parsed = parse_cftc_rows(rows if isinstance(rows, list) else [], cfg, dataset)
                if parsed:
                    warn = None
                    if dataset != cfg["primary_dataset"]:
                        warn = f"COT {asset_key} ({cfg['code']}) obtenido vía fallback Legacy ({dataset})."
                    return parsed, dataset, warn
            except Exception as exc:
                errors.append(f"{dataset}/{code}: {exc}")

    return [], cfg["primary_dataset"], (
        f"No se pudo actualizar CFTC COT para {asset_key} ({cfg['code']}): "
        + (errors[-1] if errors else "respuesta vacía")
    )


def _sanitize_twelvedata_error(exc: Any, secret_value: str = "") -> str:
    """Elimina cualquier apikey o token de mensajes de error de Twelve Data."""
    msg = str(exc or "")
    if secret_value:
        msg = msg.replace(secret_value, "[REDACTED]")
    return re.sub(
        r"(apikey|api_key|token)=([^&\s]+)",
        r"\1=[REDACTED]",
        msg,
        flags=re.IGNORECASE,
    )


def fetch_twelvedata_daily_points(
    symbol: str = "XAU/USD",
    outputsize: int = 500,
    api_key: Optional[str] = None,
    session: Any = None,
    sleep_fn: Any = None,
) -> list[tuple[str, float]]:
    """Descarga cierres diarios reales desde Twelve Data API en Python puro con 1 reintento en rate-limit (429)."""
    resolved_key = (
        api_key
        if api_key is not None
        else (
            os.getenv("TWELVE_DATA_API_KEY")
            or os.getenv("TWELVEDATA_API_KEY")
            or os.getenv("TWELVE_API_KEY")
            or os.getenv("TWELVE_DATA_KEY")
            or ""
        )
    ).strip()
    if not resolved_key:
        return []

    if session is None:
        import requests  # type: ignore

        client = requests
    else:
        client = session

    if sleep_fn is None:
        import time

        do_sleep = time.sleep
    else:
        do_sleep = sleep_fn

    url = "https://api.twelvedata.com/time_series"
    params = {
        "symbol": symbol,
        "interval": "1day",
        "outputsize": str(max(1, min(int(outputsize), 5000))),
        "timezone": "UTC",
        "order": "asc",
        "apikey": resolved_key,
    }

    payload: Any = None
    last_err: Optional[str] = None
    for attempt in range(2):
        try:
            resp = client.get(url, params=params, headers=DEFAULT_HEADERS, timeout=20)
            status_code = int(getattr(resp, "status_code", 200) or 200)
            if status_code == 429:
                last_err = "HTTP 429 Twelve Data rate limit"
                if attempt == 0:
                    do_sleep(32)
                    continue
                raise RuntimeError(last_err)
            if hasattr(resp, "raise_for_status"):
                resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:
            safe_msg = _sanitize_twelvedata_error(exc, resolved_key)
            if "429" in safe_msg and attempt == 0:
                last_err = safe_msg
                do_sleep(32)
                continue
            raise RuntimeError(f"Twelve Data {symbol}: {safe_msg}") from None

        if isinstance(payload, dict) and payload.get("status") == "error":
            err_code = payload.get("code")
            err_msg = _sanitize_twelvedata_error(
                payload.get("message") or "API error", resolved_key
            )
            if str(err_code) == "429" and attempt == 0:
                last_err = f"code=429 {err_msg}"
                do_sleep(32)
                continue
            raise RuntimeError(f"Twelve Data {symbol} error {err_code}: {err_msg}")
        break

    values = payload.get("values") if isinstance(payload, dict) else []
    if not isinstance(values, list) or not values:
        raise RuntimeError(
            f"Twelve Data {symbol}: respuesta sin velas ({last_err or 'vacía'})."
        )

    deduped: dict[str, float] = {}
    for row in values:
        if not isinstance(row, dict):
            continue
        raw_dt = str(row.get("datetime") or "").strip()[:10]
        if len(raw_dt) != 10:
            continue
        try:
            datetime.strptime(raw_dt, "%Y-%m-%d")
        except ValueError:
            continue
        try:
            close_val = float(row.get("close"))
        except (TypeError, ValueError):
            continue
        if not math.isfinite(close_val) or close_val <= 0:
            continue
        deduped[raw_dt] = close_val

    return sorted(deduped.items(), key=lambda item: item[0])


def build_dashboard_payload(
    output_path: str | Path = "macro_dashboard_data.json",
    lookback_days: int = 520,
    series_days: int = 252,
) -> dict[str, Any]:
    """Orquesta descarga live (FRED + Yahoo + Twelve Data Spot + 5 contratos CFTC COT) y guarda payload JSON."""
    np, pd, requests, _ = _import_live_dependencies()
    out_path = Path(output_path)

    previous_payload: dict[str, Any] = {}
    if out_path.exists():
        try:
            previous_payload = json.loads(out_path.read_text(encoding="utf-8"))
        except Exception:
            previous_payload = {}

    from datetime import timedelta

    start_date = (datetime.now(timezone.utc) - timedelta(days=lookback_days)).strftime("%Y-%m-%d")
    warnings: list[str] = []

    with requests.Session() as session:
        real_yield_10y = fetch_fred_series("DFII10", start_date, session=session)
        breakeven_10y = fetch_fred_series("T10YIE", start_date, session=session)
        mkt, market_sources = fetch_market_data(start_date)

        td_key = (
            os.getenv("TWELVE_DATA_API_KEY")
            or os.getenv("TWELVEDATA_API_KEY")
            or os.getenv("TWELVE_API_KEY")
            or os.getenv("TWELVE_DATA_KEY")
            or ""
        ).strip()
        if td_key:
            try:
                spot_points = fetch_twelvedata_daily_points(
                    "XAU/USD",
                    outputsize=min(max(lookback_days + 60, series_days + 120, 500), 5000),
                    api_key=td_key,
                    session=session,
                )
                if len(spot_points) >= 30:
                    td_idx = (
                        pd.to_datetime([dt for dt, _ in spot_points])
                        .tz_localize(None)
                        .normalize()
                    )
                    td_series = pd.Series(
                        [val for _, val in spot_points], index=td_idx, dtype="float64"
                    )
                    td_series = td_series[~td_series.index.duplicated(keep="last")].sort_index()
                    td_series = td_series[td_series.index >= pd.Timestamp(start_date)].ffill()
                    td_series.name = "XAUUSD"
                    if isinstance(mkt, pd.DataFrame):
                        union_idx = mkt.index.union(td_series.index).sort_values()
                        mkt = mkt.reindex(union_idx)
                        mkt["XAUUSD"] = td_series.reindex(union_idx).ffill()
                        for col in mkt.columns:
                            if col != "XAUUSD":
                                mkt[col] = mkt[col].ffill()
                    else:
                        mkt["XAUUSD"] = td_series
                    market_sources["XAUUSD"] = "Twelve Data (XAU/USD Spot)"
            except Exception as exc:
                safe_err = _sanitize_twelvedata_error(exc, td_key)
                warnings.append(
                    f"No se pudo obtener Spot XAU/USD desde Twelve Data ({safe_err}); usando Yahoo {market_sources.get('XAUUSD', 'GC=F')}."
                )

        if market_sources.get("XAUUSD") and market_sources["XAUUSD"] not in {
            "XAUUSD=X",
            "Twelve Data (XAU/USD Spot)",
        }:
            warnings.append(
                f"Ticker spot XAUUSD=X incompleto en Yahoo Finance; usando fallback {market_sources['XAUUSD']}."
            )
        if market_sources.get("USTECH100") and market_sources["USTECH100"] != "NQ=F":
            warnings.append(
                f"USTECH100 cargado vía índice fallback {market_sources['USTECH100']}."
            )

        cot_summary: dict[str, dict[str, Any]] = {}
        cot_weekly: dict[str, list[dict[str, Any]]] = {}

        for asset_key in ASSETS_ORDER:
            cfg = CFTC_CONTRACTS[asset_key]
            records, dataset_used, warn = fetch_cftc_asset(asset_key, cfg, session=session, limit=120)
            if warn:
                warnings.append(warn)
            if records:
                cot_result = compute_cot_metrics(
                    records,
                    asset_key=asset_key,
                    cfg=cfg,
                    dataset_used=dataset_used,
                    window=52,
                )
                cot_summary[asset_key] = cot_result["summary"]
                cot_weekly[asset_key] = cot_result["weekly"]
            else:
                prev_cot = previous_payload.get("cot", {})
                prev_sum = (prev_cot.get("summary") or {}).get(asset_key)
                prev_wk = (prev_cot.get("weekly") or {}).get(asset_key)
                if prev_sum and prev_wk:
                    cot_summary[asset_key] = prev_sum
                    cot_weekly[asset_key] = prev_wk
                    warnings.append(f"Se mantiene último caché COT disponible para {asset_key}.")
                else:
                    empty_cot = compute_cot_metrics([], asset_key=asset_key, cfg=cfg, window=52)
                    cot_summary[asset_key] = empty_cot["summary"]
                    cot_weekly[asset_key] = []

    df = mkt.join([real_yield_10y, breakeven_10y], how="left").ffill()
    required_cols = [c for c in ["XAUUSD", "DXY", "USTECH100", "US10Y", "DFII10"] if c in df.columns]
    df = df.dropna(subset=required_cols)
    if df.empty:
        raise ValueError("El DataFrame consolidado de mercado/FRED resultó vacío.")

    ry_std = df["DFII10"].rolling(20, min_periods=10).std().replace(0, np.nan)
    ry_mean = df["DFII10"].rolling(20, min_periods=10).mean()
    df["real_yield_z"] = ((df["DFII10"] - ry_mean) / ry_std).fillna(0.0)

    for asset_key in ASSETS_ORDER:
        if asset_key not in df.columns:
            df[f"div_{asset_key}"] = 0.0
            continue
        asset_std = df[asset_key].rolling(20, min_periods=10).std().replace(0, np.nan)
        asset_mean = df[asset_key].rolling(20, min_periods=10).mean()
        asset_z = ((df[asset_key] - asset_mean) / asset_std).fillna(0.0)
        df[f"{asset_key.lower()}_z"] = asset_z
        df[f"div_{asset_key}"] = [
            compute_asset_divergence(asset_key, az, rz)
            for az, rz in zip(asset_z.tolist(), df["real_yield_z"].tolist())
        ]

    df["divergence_score"] = df["div_XAUUSD"]

    for asset_key in ASSETS_ORDER:
        weekly_items = cot_weekly.get(asset_key, [])
        if not weekly_items:
            df[f"COT_{asset_key}_NET"] = None
            df[f"COT_{asset_key}_PCTL"] = None
            continue
        cot_df = pd.DataFrame(weekly_items)
        cot_df["dt"] = pd.to_datetime(cot_df["date"])
        cot_df = cot_df.set_index("dt").sort_index()
        union_idx = df.index.union(cot_df.index).sort_values()
        df[f"COT_{asset_key}_NET"] = cot_df["net"].reindex(union_idx).ffill().reindex(df.index)
        df[f"COT_{asset_key}_PCTL"] = cot_df["percentile_52w"].reindex(union_idx).ffill().reindex(df.index)

    tail_df = df.tail(series_days).copy()

    def _pct_change(col: str) -> Optional[float]:
        if col not in tail_df.columns or len(tail_df) < 2:
            return None
        prev_v = tail_df[col].iloc[-2]
        curr_v = tail_df[col].iloc[-1]
        if pd.isna(prev_v) or pd.isna(curr_v) or float(prev_v) == 0.0:
            return None
        return round(((float(curr_v) - float(prev_v)) / float(prev_v)) * 100.0, 2)

    def _last_num(col: str, digits: int = 2) -> Optional[float]:
        if col not in tail_df.columns or tail_df[col].empty:
            return None
        val = tail_df[col].iloc[-1]
        if pd.isna(val):
            return None
        return round(float(val), digits)

    xau_cot = cot_summary.get("XAUUSD", {})
    kpis = {
        "xauusd": _last_num("XAUUSD", 2),
        "xauusd_chg_pct": _pct_change("XAUUSD"),
        "dxy": _last_num("DXY", 2),
        "dxy_chg_pct": _pct_change("DXY"),
        "ustech100": _last_num("USTECH100", 2),
        "ustech100_chg_pct": _pct_change("USTECH100"),
        "eurusd": _last_num("EURUSD", 4),
        "eurusd_chg_pct": _pct_change("EURUSD"),
        "usdjpy": _last_num("USDJPY", 2),
        "usdjpy_chg_pct": _pct_change("USDJPY"),
        "us10y_nominal": _last_num("US10Y", 3),
        "breakeven_10y": _last_num("T10YIE", 3),
        "real_yield_10y": _last_num("DFII10", 3),
        "real_yield_z": _last_num("real_yield_z", 2),
        "cot_net_xauusd": xau_cot.get("net"),
        "cot_pctl_xauusd": xau_cot.get("percentile_52w"),
    }

    series_records: list[dict[str, Any]] = []
    reset_df = tail_df.reset_index()
    date_col = reset_df.columns[0]
    for row in reset_df.to_dict(orient="records"):
        raw_dt = row.pop(date_col)
        date_str = str(raw_dt)[:10]
        clean_row: dict[str, Any] = {"Date": date_str}
        for key, val in row.items():
            clean_row[key] = sanitize_for_json(val)
        series_records.append(clean_row)

    latest_row = series_records[-1] if series_records else {}
    alerts = detect_macro_alerts(kpis, cot_summary, latest_row)

    payload = {
        "schema_version": 2,
        "data_mode": "live",
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "market_sources": market_sources,
        "warnings": warnings,
        "kpis": kpis,
        "alerts": alerts,
        "cot": {
            "assets_order": ASSETS_ORDER,
            "summary": cot_summary,
            "weekly": cot_weekly,
        },
        "series": series_records,
    }

    atomic_write_json(out_path, payload)
    print(f"Payload generado exitosamente: {out_path} ({len(series_records)} días, 5 contratos COT)")
    return payload


if __name__ == "__main__":
    build_dashboard_payload(Path(__file__).resolve().parent / "macro_dashboard_data.json")
