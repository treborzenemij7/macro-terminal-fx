import { createHash, timingSafeEqual } from "node:crypto";

const DEFAULT_WORKER_URL = "https://tridente-telegram-bot.treborzenemij7.workers.dev";
const DEFAULT_DASHBOARD_URL = "https://treborzenemij7.github.io/macro-terminal-fx/";
const DEFAULT_PAGES_BASE_URL = "https://treborzenemij7.github.io/macro-terminal-fx";
const DEFAULT_GITHUB_OWNER = "treborzenemij7";
const DEFAULT_GITHUB_REPO = "macro-terminal-fx";
const DEFAULT_WORKFLOW_FILE = "session_alerts.yml";
const TELEGRAM_MAX_HTML_CHARS = 3950;

export const BOT_COMMANDS = [
  { command: "start", description: "Activar bot TRIDENTE y menú rápido" },
  { command: "reporte", description: "Último reporte SMC + Albercas" },
  { command: "macro", description: "Sesgo semanal G8 + FRED + COT" },
  { command: "precios", description: "Precios live y yields de la Terminal" },
  { command: "ayuda", description: "Guía rápida de modelos y horarios" },
];

function logStructured(level, event, details = {}) {
  const payload = {
    ts: new Date().toISOString(),
    level,
    service: "tridente-telegram-bot",
    event,
    ...details,
  };
  const line = JSON.stringify(payload);
  if (level === "error") {
    console.error(line);
  } else if (level === "warn") {
    console.warn(line);
  } else {
    console.log(line);
  }
}

export function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export function verifySecretToken(providedToken, expectedSecret) {
  if (typeof providedToken !== "string" || typeof expectedSecret !== "string") {
    return false;
  }
  const provided = providedToken.trim();
  const expected = expectedSecret.trim();
  if (!provided || !expected) {
    return false;
  }
  const digestA = createHash("sha256").update(provided, "utf8").digest();
  const digestB = createHash("sha256").update(expected, "utf8").digest();
  return timingSafeEqual(digestA, digestB);
}

export function parseCommand(text) {
  const raw = String(text ?? "").trim();
  if (!raw) {
    return { command: "", args: [] };
  }
  const parts = raw.split(/\s+/);
  const first = parts[0] || "";
  if (!first.startsWith("/")) {
    return { command: "", args: parts };
  }
  const cmd = first.slice(1).split("@")[0].toLowerCase().trim();
  return { command: cmd, args: parts.slice(1) };
}

function clampTelegramHtml(text, maxChars = TELEGRAM_MAX_HTML_CHARS) {
  const content = String(text ?? "");
  if (content.length <= maxChars) {
    return content;
  }
  const lines = content.split("\n");
  const kept = [];
  let length = 0;
  for (const line of lines) {
    const nextLen = length + line.length + 1;
    if (nextLen > maxChars - 60) {
      break;
    }
    kept.push(line);
    length = nextLen;
  }
  kept.push("\n<i>… (resumen recortado para Telegram; abre la Terminal V2 para detalle completo)</i>");
  return kept.join("\n").slice(0, maxChars);
}

function fmtNumber(value, decimals = 2) {
  const num = Number(value);
  if (!Number.isFinite(num)) {
    return "N/D";
  }
  return num.toLocaleString("en-US", {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  });
}

function fmtPrice(symbol, value) {
  const sym = String(symbol ?? "").toUpperCase();
  if (sym === "EURUSD" || sym === "EUR") {
    return fmtNumber(value, 5);
  }
  if (sym === "DXY" || sym === "USDJPY" || sym === "JPY") {
    return fmtNumber(value, 3);
  }
  return fmtNumber(value, 2);
}

function fmtPct(value) {
  const num = Number(value);
  if (!Number.isFinite(num)) {
    return "N/D";
  }
  const sign = num > 0 ? "+" : "";
  return `${sign}${num.toFixed(2)}%`;
}

function buildQuickKeyboard(env, includeSessionButtons = false) {
  const dashboardUrl = (env?.DASHBOARD_URL || DEFAULT_DASHBOARD_URL).trim();
  const rows = [
    [
      { text: "📊 Precios", callback_data: "cmd:precios" },
      { text: "📑 Reporte SMC", callback_data: "cmd:reporte" },
      { text: "🧭 Macro G8", callback_data: "cmd:macro" },
    ],
  ];
  if (includeSessionButtons) {
    rows.push([
      { text: "🌏 Asia", callback_data: "cmd:asia" },
      { text: "🇬🇧 Londres", callback_data: "cmd:londres" },
      { text: "🇺🇸 Nueva York", callback_data: "cmd:ny" },
    ]);
  }
  const actionRow = [{ text: "📘 Ayuda", callback_data: "cmd:ayuda" }];
  if (env?.GH_WORKFLOW_TOKEN) {
    actionRow.unshift({ text: "⚡ Actualizar Live", callback_data: "dispatch:session:auto" });
  }
  rows.push(actionRow);
  rows.push([{ text: "🌐 Abrir Terminal V2", url: dashboardUrl }]);
  return { inline_keyboard: rows };
}

export function formatStartMessage(env = {}) {
  const dashboardUrl = escapeHtml((env.DASHBOARD_URL || DEFAULT_DASHBOARD_URL).trim());
  const dispatchReady = Boolean(env.GH_WORKFLOW_TOKEN);
  const dispatchNote = dispatchReady
    ? "🟢 Despacho bajo demanda conectado con GitHub Actions."
    : "ℹ️ Lectura instantánea conectada a la Terminal V2 (datos en vivo en GitHub Pages).";

  return clampTelegramHtml(
    [
      "🔱 <b>TRIDENTE — Centro de Mando Institucional</b>",
      "",
      "El menú interactivo del bot está activo 24/7 para consultas inmediatas:",
      "• /precios — Cotizaciones de XAUUSD, USTECH100, DXY, EURUSD, USDJPY y Yields",
      "• /reporte — Último análisis SMC, albercas de liquidez y plan operativo",
      "• /macro — Sesgo semanal G8, FRED real yield y posicionamiento CFTC COT",
      "• /londres · /ny · /asia — Ficha de sesión operativa",
      "• /ayuda — Guía rápida de modelos, perfiles y horarios VET",
      "",
      dispatchNote,
      `🌐 Terminal V2: ${dashboardUrl}`,
    ].join("\n"),
  );
}

export function formatHelpMessage(env = {}) {
  const dashboardUrl = escapeHtml((env.DASHBOARD_URL || DEFAULT_DASHBOARD_URL).trim());
  return clampTelegramHtml(
    [
      "📘 <b>TRIDENTE — Guía Rápida y Horarios (VET)</b>",
      "",
      "<b>Comandos disponibles:</b>",
      "• <code>/start</code> — Menú principal con botones rápidos",
      "• <code>/precios</code> — Precios live de mercado, variación % y tasas US10Y/Real Yield",
      "• <code>/reporte</code> — Último reporte SMC + Albercas IRL/ERL",
      "• <code>/londres</code>, <code>/ny</code>, <code>/asia</code> — Consulta o solicita actualización por sesión",
      "• <code>/macro</code> — Matriz G8 + FRED + CFTC COT (percentil 52s)",
      "",
      "<b>Horarios automáticos (hora Caracas / VET):</b>",
      "• 🧭 Macro G8 + COT: Domingos ~18:17 VET · Lun–Vie ~07:17 VET",
      "• 🌏 Asia: 19:00 NY (19:00–20:00 VET según DST)",
      "• 🇬🇧 Londres: 08:00 Londres (03:00–04:00 VET según DST)",
      "• 🇺🇸 Nueva York: 08:23 NY (08:23–09:23 VET según DST)",
      "",
      `🌐 Terminal V2: ${dashboardUrl}`,
    ].join("\n"),
  );
}

export function formatPreciosMessage(macroData, env = {}) {
  if (!macroData || typeof macroData !== "object") {
    return clampTelegramHtml(
      [
        "⚠️ <b>No se pudieron leer las cotizaciones en este momento.</b>",
        "Intenta nuevamente en unos segundos con /precios o abre la Terminal V2.",
      ].join("\n"),
    );
  }

  const kpis = macroData.kpis || {};
  const sources = macroData.market_sources || {};
  const updated = escapeHtml(macroData.updated_at || "N/D");
  const mode = escapeHtml(macroData.data_mode || "live");

  const rows = [
    ["XAUUSD", kpis.xauusd, kpis.xauusd_chg_pct, sources.XAUUSD],
    ["USTECH100", kpis.ustech100, kpis.ustech100_chg_pct, sources.USTECH100],
    ["DXY", kpis.dxy, kpis.dxy_chg_pct, sources.DXY],
    ["EURUSD", kpis.eurusd, kpis.eurusd_chg_pct, sources.EURUSD],
    ["USDJPY", kpis.usdjpy, kpis.usdjpy_chg_pct, sources.USDJPY],
  ];

  const lines = [
    "📊 <b>TRIDENTE — Precios y Tasas en Terminal</b>",
    `<i>Actualizado: ${updated} · Modo: ${mode}</i>`,
    "",
  ];

  for (const [sym, price, chg, src] of rows) {
    const srcTag = src ? ` <code>[${escapeHtml(src)}]</code>` : "";
    lines.push(
      `• <b>${sym}</b>: <code>${escapeHtml(fmtPrice(sym, price))}</code> (${escapeHtml(fmtPct(chg))})${srcTag}`,
    );
  }

  lines.push(
    "",
    "<b>Macro Tasas (FRED):</b>",
    `• US10Y Nominal: <code>${escapeHtml(fmtNumber(kpis.us10y_nominal, 2))}%</code> · Breakeven 10Y: <code>${escapeHtml(fmtNumber(kpis.breakeven_10y, 2))}%</code>`,
    `• Real Yield 10Y: <code>${escapeHtml(fmtNumber(kpis.real_yield_10y, 2))}%</code> (Z: <code>${escapeHtml(fmtNumber(kpis.real_yield_z, 2))}</code>)`,
  );

  const dashboardUrl = (env.DASHBOARD_URL || DEFAULT_DASHBOARD_URL).trim();
  if (dashboardUrl) {
    lines.push("", `🌐 ${escapeHtml(dashboardUrl)}`);
  }
  return clampTelegramHtml(lines.join("\n"));
}

export function formatReporteMessage(sessionData, requestedSession = "", env = {}) {
  if (!sessionData || typeof sessionData !== "object") {
    return clampTelegramHtml(
      [
        "⚠️ <b>No hay reporte de sesión disponible todavía.</b>",
        "Usa /precios para ver cotizaciones rápidas o ejecuta el workflow en GitHub Actions.",
      ].join("\n"),
    );
  }

  const ctx = sessionData.session_context || {};
  const macro = sessionData.macro_context || {};
  const g8Report = sessionData.g8_report || {};
  const g8Ranking = Array.isArray(g8Report.ranking) ? g8Report.ranking : [];
  const bestPair = g8Report?.pair_recommendations?.best_pair || null;
  const assets = Array.isArray(sessionData.assets) ? sessionData.assets : [];
  const label = escapeHtml(ctx.session_label || ctx.session || "Sesión");
  const carTime = escapeHtml(ctx.caracas_time || "N/D");
  const nyTime = escapeHtml(ctx.ny_time || "N/D");
  const risk = escapeHtml(sessionData.risk_profile || "Moderado");

  const lines = [
    `🔱 <b>TRIDENTE — Reporte SMC (${label})</b>`,
    `<i>VET: ${carTime} · NY: ${nyTime} · Perfil: ${risk}</i>`,
  ];

  const req = String(requestedSession || "").toUpperCase();
  const cachedSess = String(ctx.session || "").toUpperCase();
  if (req && req !== "AUTO" && cachedSess && req !== cachedSess) {
    lines.push(
      `ℹ️ <i>Último snapshot publicado corresponde a ${escapeHtml(cachedSess)} (solicitaste ${escapeHtml(req)}).</i>`,
    );
  }

  lines.push(
    `📉 Real Yield 10Y: <code>${escapeHtml(fmtNumber(macro.real_yield_10y, 2))}%</code> (Z: <code>${escapeHtml(fmtNumber(macro.real_yield_z, 2))}</code>)`,
  );

  if (g8Ranking.length >= 2 && g8Ranking[0]?.strength_1d_pct !== undefined) {
    const strongest = g8Ranking[0];
    const weakest = g8Ranking[g8Ranking.length - 1];
    lines.push(
      `🌍 <b>Semáforo G8:</b> 🟢${escapeHtml(strongest.currency)} <code>${escapeHtml(fmtPct(strongest.strength_1d_pct))}</code> vs 🔴${escapeHtml(weakest.currency)} <code>${escapeHtml(fmtPct(weakest.strength_1d_pct))}</code>`,
    );
  }

  if (bestPair && bestPair.pair) {
    const act = String(bestPair.action || "ESPERAR");
    const aIcon = act === "COMPRA" ? "🟢" : act === "VENTA" ? "🔴" : "⏳";
    const conf = fmtNumber(bestPair.confidence_pct, 0);
    const corr = fmtNumber(bestPair.currency_corr_pct, 0);
    lines.push(
      `🏆 <b>Mejor Par del Día:</b> ${aIcon} <b>${escapeHtml(bestPair.pair)} → ${escapeHtml(act)}</b> (Conf <code>${escapeHtml(conf)}%</code> · Corr <code>${escapeHtml(corr)}%</code>)`,
    );
  }

  lines.push("");

  if (assets.length === 0) {
    lines.push("• Sin activos en este snapshot.");
  } else {
    for (const asset of assets.slice(0, 6)) {
      const sym = escapeHtml(asset.symbol || "ACTIVO");
      const price = escapeHtml(fmtPrice(asset.symbol, asset.price));
      const chg = escapeHtml(fmtPct(asset.change_pct));
      const verdict = escapeHtml(asset.verdict || asset.direction || "ESPERAR");
      const model = escapeHtml(asset.entry_model || "N/D");
      const stars = escapeHtml(asset.confluence?.stars || "");
      const score = asset.confluence?.score !== undefined ? `${asset.confluence.score}/10` : "";
      const plan = asset.trade_plan || {};
      const src = asset.data_source ? ` [${escapeHtml(asset.data_source)}]` : "";

      lines.push(`<b>${sym}</b> · <code>${price}</code> (${chg})${src}`);
      lines.push(`↳ Veredicto: <b>${verdict}</b> · Modelo: ${model} ${stars} ${escapeHtml(score)}`.trim());
      if (plan.entry || plan.stop_loss || plan.tp1_irl_be || plan.tp2_daily) {
        lines.push(
          `↳ Plan: EP <code>${escapeHtml(plan.entry ?? "N/D")}</code> | SL <code>${escapeHtml(plan.stop_loss ?? "N/D")}</code> | TP1 <code>${escapeHtml(plan.tp1_irl_be ?? "N/D")}</code> | TP2 <code>${escapeHtml(plan.tp2_daily ?? "N/D")}</code>`,
        );
      }
      lines.push("");
    }
  }

  const dashboardUrl = (env.DASHBOARD_URL || DEFAULT_DASHBOARD_URL).trim();
  if (dashboardUrl) {
    lines.push(`🌐 ${escapeHtml(dashboardUrl)}`);
  }
  return clampTelegramHtml(lines.join("\n"));
}

export function formatMacroMessage(macroData, sessionData, env = {}) {
  if (!macroData && !sessionData) {
    return clampTelegramHtml(
      "⚠️ <b>No se pudo recuperar el pulso Macro G8 + COT en este momento.</b>",
    );
  }

  const kpis = macroData?.kpis || {};
  const macroCtx = sessionData?.macro_context || {};
  const g8Report = sessionData?.g8_report || {};
  const g8Currencies = g8Report.currencies || {};
  const g8Ranking = Array.isArray(g8Report.ranking) ? g8Report.ranking : [];
  const g8Corrs = g8Report.correlations || {};
  const pairRecs = g8Report.pair_recommendations || {};
  const g8Upcoming = Array.isArray(g8Report.upcoming_high_impact)
    ? g8Report.upcoming_high_impact
    : Array.isArray(g8Report.events)
      ? g8Report.events
      : [];
  const cotSummary = macroData?.cot?.summary || {};

  const realYield = macroCtx.real_yield_10y ?? kpis.real_yield_10y;
  const breakeven = macroCtx.breakeven_10y ?? kpis.breakeven_10y;
  const realZ = macroCtx.real_yield_z ?? kpis.real_yield_z;

  const lines = [
    "🧭 <b>TRIDENTE — Sesgo Semanal G8 + FRED + COT</b>",
    `<i>Actualizado: ${escapeHtml(macroData?.updated_at || sessionData?.generated_at || "N/D")}</i>`,
    "",
    "<b>Tasas Reales (FRED):</b>",
    `• US10Y Real: <code>${escapeHtml(fmtNumber(realYield, 2))}%</code> · Breakeven: <code>${escapeHtml(fmtNumber(breakeven, 2))}%</code> · Z: <code>${escapeHtml(fmtNumber(realZ, 2))}</code>`,
  ];

  const orderedG8 =
    g8Ranking.length > 0
      ? g8Ranking.map((row) => [row.currency, g8Currencies[row.currency] || row])
      : Object.entries(g8Currencies);

  if (orderedG8.length > 0) {
    lines.push("", "<b>Semáforo Fundamental G8 (Fuerza %):</b>");
    for (const [code, info] of orderedG8.slice(0, 8)) {
      const bias = String(info?.bias || "NEUTRO").toUpperCase();
      const dot = bias === "ALCISTA" ? "🟢" : bias === "BAJISTA" ? "🔴" : "⚪";
      if (info?.strength_1d_pct !== undefined) {
        const s1d = fmtPct(info.strength_1d_pct);
        const s5d = info?.strength_5d_pct !== undefined ? ` · 5D: <code>${escapeHtml(fmtPct(info.strength_5d_pct))}</code>` : "";
        const pwr = fmtNumber(info?.strength_power_pct ?? 50, 0);
        lines.push(
          `${dot} <b>${escapeHtml(code)}</b>: <code>${escapeHtml(s1d)}</code> (Poder <code>${escapeHtml(pwr)}%</code>${s5d})`,
        );
      } else {
        const score = info?.net_score !== undefined ? fmtNumber(info.net_score, 1) : "N/D";
        lines.push(`${dot} <b>${escapeHtml(code)}</b>: ${escapeHtml(bias)} (Score: <code>${escapeHtml(score)}</code>)`);
      }
    }
  }

  const negCorrs = Array.isArray(g8Corrs.strongest_negative) ? g8Corrs.strongest_negative : [];
  const posCorrs = Array.isArray(g8Corrs.strongest_positive) ? g8Corrs.strongest_positive : [];
  if (negCorrs.length > 0 || posCorrs.length > 0) {
    const winDays = g8Corrs.window_days || 20;
    lines.push("", `<b>Correlaciones de Divisas G8 (${escapeHtml(winDays)}d):</b>`);
    if (negCorrs.length > 0) {
      const invTxt = negCorrs
        .slice(0, 3)
        .map((r) => `${r.pair} ${fmtNumber(r.corr_pct, 0)}%`)
        .join(" · ");
      lines.push(`• Inversas: <code>${escapeHtml(invTxt)}</code>`);
    }
    if (posCorrs.length > 0) {
      const dirTxt = posCorrs
        .slice(0, 3)
        .map((r) => `${r.pair} ${fmtNumber(r.corr_pct, 0)}%`)
        .join(" · ");
      lines.push(`• Directas: <code>${escapeHtml(dirTxt)}</code>`);
    }
  }

  const bestPair = pairRecs.best_pair;
  if (bestPair && bestPair.pair) {
    const act = String(bestPair.action || "ESPERAR");
    const aIcon = act === "COMPRA" ? "🟢" : act === "VENTA" ? "🔴" : "⏳";
    const conf = fmtNumber(bestPair.confidence_pct, 0);
    const chg1d = fmtPct(bestPair.change_1d_pct);
    const corrPct = fmtNumber(bestPair.currency_corr_pct, 0);
    lines.push(
      "",
      "<b>🏆 Mejor Par del Día (COMPRA / VENTA):</b>",
      `${aIcon} <b>${escapeHtml(bestPair.pair)} → ${escapeHtml(act)}</b> (Conf: <code>${escapeHtml(conf)}%</code> | Px: <code>${escapeHtml(bestPair.price ?? "N/D")}</code> <code>${escapeHtml(chg1d)}</code> | Corr: <code>${escapeHtml(corrPct)}%</code>)`,
    );
    if (bestPair.rationale) {
      lines.push(`↳ <i>${escapeHtml(bestPair.rationale)}</i>`);
    }
    const alt = act === "COMPRA" ? pairRecs.best_sell : pairRecs.best_buy;
    if (alt && alt.pair && alt.pair !== bestPair.pair) {
      lines.push(
        `• Alt. ${escapeHtml(alt.action)}: <b>${escapeHtml(alt.pair)}</b> (Conf <code>${escapeHtml(fmtNumber(alt.confidence_pct, 0))}%</code>)`,
      );
    }
  }

  const cotEntries = Object.entries(cotSummary);
  if (cotEntries.length > 0) {
    lines.push("", "<b>Posicionamiento CFTC COT (52 semanas):</b>");
    for (const [sym, info] of cotEntries.slice(0, 5)) {
      const net = info?.net !== undefined ? Number(info.net).toLocaleString("en-US") : "N/D";
      const wow = info?.wow_change !== undefined ? Number(info.wow_change).toLocaleString("en-US") : "N/D";
      const pct = fmtNumber(info?.percentile_52w, 1);
      const regime = escapeHtml(info?.regime_label || "");
      lines.push(
        `• <b>${escapeHtml(sym)}</b>: Net <code>${escapeHtml(net)}</code> (WoW <code>${escapeHtml(wow)}</code>) · P52w: <code>${escapeHtml(pct)}%</code> ${regime}`.trim(),
      );
    }
  }

  if (g8Upcoming.length > 0) {
    lines.push("", "<b>Eventos de Alto Impacto:</b>");
    for (const ev of g8Upcoming.slice(0, 4)) {
      const title =
        typeof ev === "string"
          ? ev
          : ev?.country && ev?.title
            ? `${ev.country} · ${ev.title}${ev.caracas_time ? ` (${ev.caracas_time})` : ""}`
            : ev?.title || ev?.event || JSON.stringify(ev);
      lines.push(`• ${escapeHtml(title)}`);
    }
  }

  const dashboardUrl = (env.DASHBOARD_URL || DEFAULT_DASHBOARD_URL).trim();
  if (dashboardUrl) {
    lines.push("", `🌐 ${escapeHtml(dashboardUrl)}`);
  }
  return clampTelegramHtml(lines.join("\n"));
}

function getTzParts(date, timeZone) {
  const formatter = new Intl.DateTimeFormat("en-US", {
    timeZone,
    weekday: "short",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
  const parts = Object.fromEntries(
    formatter.formatToParts(date).map((part) => [part.type, part.value]),
  );
  const hourNum = Number(parts.hour) % 24;
  return {
    weekday: parts.weekday,
    hour: hourNum,
    minute: Number(parts.minute),
  };
}

export function evaluateScheduledDispatch(now = new Date()) {
  const date = now instanceof Date ? now : new Date(now);
  if (Number.isNaN(date.getTime())) {
    return null;
  }

  const caracas = getTzParts(date, "America/Caracas");
  const isWeekdayCaracas = ["Mon", "Tue", "Wed", "Thu", "Fri"].includes(caracas.weekday);

  if (
    (caracas.weekday === "Sun" && caracas.hour === 18 && caracas.minute >= 10 && caracas.minute <= 29) ||
    (isWeekdayCaracas && caracas.hour === 7 && caracas.minute >= 10 && caracas.minute <= 29)
  ) {
    return { mode: "weekly", session: "auto", reason: "macro_g8_schedule" };
  }

  const ny = getTzParts(date, "America/New_York");
  const isAsiaDayNy = ["Sun", "Mon", "Tue", "Wed", "Thu"].includes(ny.weekday);
  if (isAsiaDayNy && ny.hour === 19 && ny.minute >= 0 && ny.minute <= 19) {
    return { mode: "session", session: "ASIA", reason: "asia_open_ny_19" };
  }

  const isWeekdayNy = ["Mon", "Tue", "Wed", "Thu", "Fri"].includes(ny.weekday);
  if (isWeekdayNy && ny.hour === 8 && ny.minute >= 20 && ny.minute <= 39) {
    return { mode: "session", session: "NY", reason: "ny_pre_open_0823" };
  }

  const london = getTzParts(date, "Europe/London");
  const isWeekdayLondon = ["Mon", "Tue", "Wed", "Thu", "Fri"].includes(london.weekday);
  if (isWeekdayLondon && london.hour === 8 && london.minute >= 0 && london.minute <= 19) {
    return { mode: "session", session: "LONDON", reason: "london_open_0800" };
  }

  return null;
}

async function fetchJsonSafe(url, fetchImpl = globalThis.fetch) {
  try {
    const response = await fetchImpl(url, {
      method: "GET",
      headers: {
        Accept: "application/json",
        "Cache-Control": "no-cache",
      },
      signal: AbortSignal.timeout(8000),
    });
    if (!response.ok) {
      logStructured("warn", "pages_json_non_ok", { url, status: response.status });
      return null;
    }
    return await response.json();
  } catch (err) {
    logStructured("error", "pages_json_error", { url, error: err?.message || String(err) });
    return null;
  }
}

async function callTelegramApi(botToken, method, payload, fetchImpl = globalThis.fetch) {
  const url = `https://api.telegram.org/bot${botToken}/${method}`;
  try {
    const response = await fetchImpl(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal: AbortSignal.timeout(8000),
    });
    const data = await response.json().catch(() => null);
    if (!response.ok || (data && data.ok === false)) {
      logStructured("warn", "telegram_api_error", {
        method,
        status: response.status,
        description: data?.description || "unknown",
      });
      return { ok: false, status: response.status, data };
    }
    return { ok: true, status: response.status, data };
  } catch (err) {
    logStructured("error", "telegram_api_exception", {
      method,
      error: err?.message || String(err),
    });
    return { ok: false, error: err?.message || String(err) };
  }
}

export async function dispatchGithubWorkflow(
  env,
  { mode = "session", session = "auto", watchlist = "XAUUSD,USTECH100", riskProfile = "Moderado" } = {},
  deps = {},
) {
  const token = (env?.GH_WORKFLOW_TOKEN || "").trim();
  if (!token) {
    return { ok: false, skipped: true, reason: "missing_gh_workflow_token" };
  }
  const owner = (env?.GITHUB_OWNER || DEFAULT_GITHUB_OWNER).trim();
  const repo = (env?.GITHUB_REPO || DEFAULT_GITHUB_REPO).trim();
  const workflowFile = (env?.WORKFLOW_FILE || DEFAULT_WORKFLOW_FILE).trim();
  const fetchImpl = deps.fetch || globalThis.fetch;

  const url = `https://api.github.com/repos/${owner}/${repo}/actions/workflows/${workflowFile}/dispatches`;
  try {
    const response = await fetchImpl(url, {
      method: "POST",
      headers: {
        Accept: "application/vnd.github+json",
        Authorization: `Bearer ${token}`,
        "User-Agent": "tridente-telegram-bot-worker",
        "X-GitHub-Api-Version": "2022-11-28",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        ref: "main",
        inputs: {
          mode,
          session,
          watchlist,
          risk_profile: riskProfile,
          dry_run: "false",
        },
      }),
      signal: AbortSignal.timeout(8000),
    });
    if (response.status === 204 || response.ok) {
      logStructured("info", "github_workflow_dispatched", { mode, session });
      return { ok: true, status: response.status };
    }
    const text = await response.text().catch(() => "");
    logStructured("warn", "github_workflow_dispatch_failed", {
      status: response.status,
      body: text.slice(0, 200),
    });
    return { ok: false, status: response.status };
  } catch (err) {
    logStructured("error", "github_workflow_dispatch_exception", {
      error: err?.message || String(err),
    });
    return { ok: false, error: err?.message || String(err) };
  }
}

export async function ensureTelegramWebhook(env, deps = {}) {
  const botToken = (env?.TELEGRAM_BOT_TOKEN || "").trim();
  if (!botToken) {
    return { ok: false, skipped: true, reason: "missing_bot_token" };
  }
  const webhookSecret = (env?.TELEGRAM_WEBHOOK_SECRET || "").trim();
  if (!webhookSecret) {
    logStructured("error", "webhook_registration_missing_secret");
    return { ok: false, skipped: true, reason: "missing_webhook_secret" };
  }

  const fetchImpl = deps.fetch || globalThis.fetch;
  const force = Boolean(deps.force);
  const now = deps.now instanceof Date ? deps.now : new Date();
  const baseUrl = (env?.WORKER_PUBLIC_URL || DEFAULT_WORKER_URL).trim().replace(/\/+$/, "");
  const webhookUrl = `${baseUrl}/webhook`;

  const infoRes = await callTelegramApi(botToken, "getWebhookInfo", {}, fetchImpl);
  const currentUrl = infoRes?.data?.result?.url || "";
  const lastError = infoRes?.data?.result?.last_error_message || "";
  const needsWebhookUpdate = force || !infoRes.ok || currentUrl !== webhookUrl || Boolean(lastError);

  let setWebhookResult = { ok: true, skipped: true };
  if (needsWebhookUpdate) {
    setWebhookResult = await callTelegramApi(
      botToken,
      "setWebhook",
      {
        url: webhookUrl,
        secret_token: webhookSecret,
        allowed_updates: ["message", "callback_query"],
        drop_pending_updates: false,
      },
      fetchImpl,
    );
  }

  let setCommandsResult = { ok: true, skipped: true };
  if (needsWebhookUpdate || force || now.getUTCMinutes() < 10) {
    setCommandsResult = await callTelegramApi(
      botToken,
      "setMyCommands",
      { commands: BOT_COMMANDS },
      fetchImpl,
    );
  }

  logStructured("info", "telegram_webhook_ensured", {
    webhook_updated: needsWebhookUpdate,
    webhook_ok: setWebhookResult.ok,
    commands_ok: setCommandsResult.ok,
  });

  return {
    ok: Boolean(setWebhookResult.ok && setCommandsResult.ok),
    webhookUrl,
    webhookUpdated: needsWebhookUpdate,
    commandsSynced: !setCommandsResult.skipped,
  };
}

function isAllowedChat(chatId, env) {
  const allowlistRaw = (env?.TELEGRAM_CHAT_ID || "").trim();
  if (!allowlistRaw) {
    return true;
  }
  const allowed = allowlistRaw
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
  if (allowed.length === 0) {
    return true;
  }
  return allowed.includes(String(chatId));
}

export async function handleUpdate(update, env, ctx, deps = {}) {
  const fetchImpl = deps.fetch || globalThis.fetch;
  const botToken = (env?.TELEGRAM_BOT_TOKEN || "").trim();
  const pagesBase = (env?.PAGES_BASE_URL || DEFAULT_PAGES_BASE_URL).trim().replace(/\/+$/, "");

  const callbackQuery = update?.callback_query;
  const message = update?.message || update?.edited_message;
  const chatId = callbackQuery?.message?.chat?.id ?? message?.chat?.id;

  if (chatId === undefined || chatId === null) {
    return { ok: true, ignored: true, reason: "no_chat_id" };
  }

  if (!isAllowedChat(chatId, env)) {
    logStructured("warn", "unauthorized_chat_ignored", { chat_id: String(chatId) });
    return { ok: true, ignored: true, reason: "unauthorized_chat" };
  }

  let effectiveCommand = "";
  let args = [];
  let dispatchOverride = null;

  if (callbackQuery) {
    if (botToken && callbackQuery.id) {
      const ackPromise = callTelegramApi(
        botToken,
        "answerCallbackQuery",
        { callback_query_id: callbackQuery.id },
        fetchImpl,
      );
      if (ctx && typeof ctx.waitUntil === "function") {
        ctx.waitUntil(ackPromise);
      } else {
        await ackPromise;
      }
    }
    const cbData = String(callbackQuery.data || "");
    if (cbData.startsWith("cmd:")) {
      effectiveCommand = cbData.slice(4).toLowerCase();
    } else if (cbData.startsWith("dispatch:")) {
      const [, mode = "session", session = "auto"] = cbData.split(":");
      dispatchOverride = { mode, session };
    }
  } else if (typeof message?.text === "string") {
    const parsed = parseCommand(message.text);
    effectiveCommand = parsed.command;
    args = parsed.args;
  }

  let replyHtml = "";
  let replyMarkup = buildQuickKeyboard(env, false);

  if (dispatchOverride) {
    if (env?.GH_WORKFLOW_TOKEN) {
      const job = dispatchGithubWorkflow(env, dispatchOverride, { fetch: fetchImpl });
      if (ctx && typeof ctx.waitUntil === "function") {
        ctx.waitUntil(job);
      } else {
        await job;
      }
      replyHtml = clampTelegramHtml(
        [
          `⚡ <b>Solicitud en vivo enviada a GitHub Actions</b>`,
          `• Modo: <code>${escapeHtml(dispatchOverride.mode)}</code> · Sesión: <code>${escapeHtml(dispatchOverride.session)}</code>`,
          "• Recibirás el reporte completo automáticamente en cuanto finalice la ejecución (~60s).",
        ].join("\n"),
      );
    } else {
      const sessionData = await fetchJsonSafe(`${pagesBase}/session_alert_latest.json`, fetchImpl);
      replyHtml = formatReporteMessage(sessionData, dispatchOverride.session, env);
    }
  } else if (effectiveCommand === "start" || effectiveCommand === "menu") {
    replyHtml = formatStartMessage(env);
    replyMarkup = buildQuickKeyboard(env, true);
  } else if (effectiveCommand === "ayuda" || effectiveCommand === "help" || effectiveCommand === "comandos") {
    replyHtml = formatHelpMessage(env);
  } else if (
    effectiveCommand === "precios" ||
    effectiveCommand === "precio" ||
    effectiveCommand === "prices" ||
    effectiveCommand === "cotizaciones"
  ) {
    const macroData = await fetchJsonSafe(`${pagesBase}/macro_dashboard_data.json`, fetchImpl);
    replyHtml = formatPreciosMessage(macroData, env);
  } else if (effectiveCommand === "macro" || effectiveCommand === "g8" || effectiveCommand === "cot" || effectiveCommand === "fred") {
    const [macroData, sessionData] = await Promise.all([
      fetchJsonSafe(`${pagesBase}/macro_dashboard_data.json`, fetchImpl),
      fetchJsonSafe(`${pagesBase}/session_alert_latest.json`, fetchImpl),
    ]);
    replyHtml = formatMacroMessage(macroData, sessionData, env);
  } else if (
    effectiveCommand === "reporte" ||
    effectiveCommand === "report" ||
    effectiveCommand === "smc" ||
    effectiveCommand === "alerta" ||
    effectiveCommand === "londres" ||
    effectiveCommand === "london" ||
    effectiveCommand === "ny" ||
    effectiveCommand === "newyork" ||
    effectiveCommand === "asia"
  ) {
    let requestedSession = "";
    if (effectiveCommand === "londres" || effectiveCommand === "london") {
      requestedSession = "LONDON";
    } else if (effectiveCommand === "ny" || effectiveCommand === "newyork") {
      requestedSession = "NY";
    } else if (effectiveCommand === "asia") {
      requestedSession = "ASIA";
    } else if (args[0]) {
      const argUpper = args[0].toUpperCase();
      if (argUpper === "LONDRES" || argUpper === "LONDON") {
        requestedSession = "LONDON";
      } else if (argUpper === "NY" || argUpper === "NEWYORK") {
        requestedSession = "NY";
      } else if (argUpper === "ASIA") {
        requestedSession = "ASIA";
      }
    }

    const sessionData = await fetchJsonSafe(`${pagesBase}/session_alert_latest.json`, fetchImpl);
    replyHtml = formatReporteMessage(sessionData, requestedSession, env);
    replyMarkup = buildQuickKeyboard(env, true);

    if (
      env?.GH_WORKFLOW_TOKEN &&
      requestedSession &&
      String(sessionData?.session_context?.session || "").toUpperCase() !== requestedSession
    ) {
      const job = dispatchGithubWorkflow(
        env,
        { mode: "session", session: requestedSession },
        { fetch: fetchImpl },
      );
      if (ctx && typeof ctx.waitUntil === "function") {
        ctx.waitUntil(job);
      } else {
        await job;
      }
    }
  } else {
    replyHtml = formatStartMessage(env);
    replyMarkup = buildQuickKeyboard(env, true);
  }

  let sent = { ok: false, skipped: true };
  if (botToken) {
    sent = await callTelegramApi(
      botToken,
      "sendMessage",
      {
        chat_id: chatId,
        text: replyHtml,
        parse_mode: "HTML",
        disable_web_page_preview: true,
        reply_markup: replyMarkup,
      },
      fetchImpl,
    );
  }

  logStructured("info", "telegram_update_handled", {
    command: effectiveCommand || (dispatchOverride ? `dispatch:${dispatchOverride.mode}` : "fallback"),
    sent_ok: sent.ok,
  });

  return {
    ok: true,
    command: effectiveCommand,
    sent: sent.ok,
    replyHtml,
  };
}

function jsonResponse(payload, status = 200) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
    },
  });
}

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    const path = url.pathname;

    try {
      if (request.method === "GET" && (path === "/" || path === "/health")) {
        return jsonResponse({
          ok: true,
          service: "tridente-telegram-bot",
          status: "ready",
          bot_configured: Boolean((env?.TELEGRAM_BOT_TOKEN || "").trim()),
          webhook_secret_configured: Boolean((env?.TELEGRAM_WEBHOOK_SECRET || "").trim()),
          chat_allowlist_configured: Boolean((env?.TELEGRAM_CHAT_ID || "").trim()),
          github_dispatch_configured: Boolean((env?.GH_WORKFLOW_TOKEN || "").trim()),
          worker_public_url: (env?.WORKER_PUBLIC_URL || DEFAULT_WORKER_URL).trim(),
          dashboard_url: (env?.DASHBOARD_URL || DEFAULT_DASHBOARD_URL).trim(),
          commands: BOT_COMMANDS.map((item) => `/${item.command}`),
        });
      }

      if (request.method === "POST" && path === "/admin/register") {
        const provided = request.headers.get("X-Telegram-Bot-Api-Secret-Token") || "";
        if (!verifySecretToken(provided, env?.TELEGRAM_WEBHOOK_SECRET || "")) {
          logStructured("warn", "admin_register_unauthorized");
          return jsonResponse({ ok: false, error: "unauthorized" }, 401);
        }
        const regResult = await ensureTelegramWebhook(env, { force: true });
        return jsonResponse(regResult, regResult.ok ? 200 : 202);
      }

      if (request.method === "POST" && path === "/webhook") {
        const provided = request.headers.get("X-Telegram-Bot-Api-Secret-Token") || "";
        if (!verifySecretToken(provided, env?.TELEGRAM_WEBHOOK_SECRET || "")) {
          logStructured("warn", "webhook_unauthorized");
          return jsonResponse({ ok: false, error: "unauthorized" }, 401);
        }

        let update;
        try {
          update = await request.json();
        } catch {
          return jsonResponse({ ok: false, error: "invalid_json" }, 400);
        }

        const result = await handleUpdate(update, env, ctx);
        return jsonResponse({
          ok: true,
          ignored: Boolean(result.ignored),
          command: result.command || "",
        });
      }

      return jsonResponse({ ok: false, error: "not_found" }, 404);
    } catch (err) {
      logStructured("error", "fetch_unhandled_error", {
        path,
        error: err?.message || String(err),
      });
      return jsonResponse({ ok: false, error: "internal_error" }, 500);
    }
  },

  async scheduled(controller, env, ctx) {
    try {
      const now = controller?.scheduledTime ? new Date(controller.scheduledTime) : new Date();
      const ensurePromise = ensureTelegramWebhook(env, { now });

      const dispatchPlan = evaluateScheduledDispatch(now);
      let dispatchPromise = Promise.resolve({ ok: false, skipped: true });
      if (dispatchPlan && env?.GH_WORKFLOW_TOKEN) {
        dispatchPromise = dispatchGithubWorkflow(env, {
          mode: dispatchPlan.mode,
          session: dispatchPlan.session,
        });
      }

      const combined = Promise.all([ensurePromise, dispatchPromise]).then(([ensureRes, dispatchRes]) => {
        logStructured("info", "scheduled_tick_completed", {
          cron: controller?.cron || "*/10 * * * *",
          webhook_ok: ensureRes.ok,
          webhook_skipped: Boolean(ensureRes.skipped),
          dispatch_reason: dispatchPlan?.reason || "none",
          dispatch_ok: dispatchRes.ok,
        });
      });

      if (ctx && typeof ctx.waitUntil === "function") {
        ctx.waitUntil(combined);
      } else {
        await combined;
      }
    } catch (err) {
      logStructured("error", "scheduled_unhandled_error", {
        error: err?.message || String(err),
      });
    }
  },
};
