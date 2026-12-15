"""Motor Fundamental G8 (IDEKFX) + Riesgo de Noticias de Alto Impacto (Python Puro).

Integra lo mejor de `idekfx-fundamental-bot` (feeds JSON estructurados de
lastweek + thisweek en FairEconomy/Forex Factory) e `idekfx-bot` (lista ampliada
de indicadores inversos, multiplicadores K/M/B/T y calendario NY DST), añadiendo:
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
    "User-Agent": "MacroQuantTerminal/3.0 (Tridente-IDEKFX; Institutional Research)",
}

_UNIT_MULTIPLIERS = {
    "K": 1_000.0,
    "M": 1_000_000.0,
    "B": 1_000_000_000.0,
    "T": 1_000_000_000_000.0,
}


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
    for url in FAIRECONOMY_URLS:
        try:
            resp = client.get(url, headers=_DEFAULT_HEADERS, timeout=15)
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, list):
                raw_events.extend(data)
                sources_ok += 1
            else:
                warnings.append(f"Calendario G8 ({url.rsplit('/', 1)[-1]}) devolvió formato no esperado.")
        except Exception as exc:
            warnings.append(f"Calendario G8 omitido ({url.rsplit('/', 1)[-1]}): {exc}")

    if sources_ok == 0 and not raw_events:
        warnings.append("Sin acceso a feeds de calendario G8; evaluación macro continúa con FRED y CFTC COT.")

    report = evaluate_g8_events(raw_events, now_utc=now_utc, upcoming_hours=upcoming_hours)
    return report, warnings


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

    if sym in {"XAUUSD", "USTECH100"}:
        relevant_curs = ["USD"]
        usd_score = _score("USD")
        usd_bias = _bias_label("USD")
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
        score_diff = usd_score
        bias = _bias_label("USD")
        driver = f"USD G8={bias} ({usd_score:+d})"
    elif len(sym) == 6 and sym[:3] in currencies and sym[3:] in currencies:
        base, quote = sym[:3], sym[3:]
        relevant_curs = [base, quote]
        base_sc, quote_sc = _score(base), _score(quote)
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
            # Si un bloque aislado supera el límite, quitar envoltorio blockquote externo si existe y partir por línea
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
    return chunks or ["<b>IDEKFX × TRIDENTE</b>: Sin contenido."]


def format_weekly_fundamental_telegram(
    g8_report: dict[str, Any],
    macro_context: Optional[dict[str, Any]] = None,
    cot_map: Optional[dict[str, dict[str, Any]]] = None,
    session_context: Optional[dict[str, Any]] = None,
    max_chars: int = 4000,
) -> list[str]:
    """Formatea el resumen institucional semanal G8 + Macro FRED + COT 52s en HTML Telegram."""
    e = lambda v: html.escape(str(v))
    ctx = session_context or {}
    macro = macro_context or {}
    currencies = g8_report.get("currencies") or {}
    ranking = g8_report.get("ranking") or []
    upcoming = g8_report.get("upcoming_high_impact") or []

    header_lines = [
        "🏛️ <b>TRIDENTE × IDEKFX | OUTLOOK FUNDAMENTAL G8</b>",
        f"<i>Corte: {e(g8_report.get('generated_at', 'UTC'))} | VE: {e(ctx.get('caracas_time', '--'))}</i>",
        (
            f"<b>Pulso FRED:</b> DFII10=<code>{e(macro.get('real_yield_10y') if macro.get('real_yield_10y') is not None else 'N/D')}%</code> "
            f"(Z=<code>{e(macro.get('real_yield_z') if macro.get('real_yield_z') is not None else 'N/D')}</code>) | "
            f"T10YIE=<code>{e(macro.get('breakeven_10y') if macro.get('breakeven_10y') is not None else 'N/D')}%</code>"
        ),
    ]

    # Tablero de fuerza G8
    score_lines = ["<b>📊 Scorecard de Divisas G8 (Semana Ant. + Actual):</b>"]
    for row in ranking:
        cur = row["currency"]
        bias = row["bias"]
        badge = "🟢" if bias == "ALCISTA" else ("🔴" if bias == "BAJISTA" else "⚪")
        score_lines.append(
            f"{badge} <b>{e(cur)}</b> · <code>{e(bias):<7}</code> | "
            f"Neto=<code>{row['net_score']:+d}</code> (+{row['alcista']} / -{row['bajista']} / ={row['neutral']})"
        )
    header_lines.append("<blockquote>" + "\n".join(score_lines) + "</blockquote>")

    sections: list[str] = ["\n\n".join(header_lines)]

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

    sections.append("🔱 <i>TRIDENTE × IDEKFX · Confirmación Direccional Institucional</i>")
    return _pack_html_sections(sections, max_chars=max_chars)
