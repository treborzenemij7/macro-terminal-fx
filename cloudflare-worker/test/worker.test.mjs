import test from "node:test";
import assert from "node:assert/strict";

import worker, {
  BOT_COMMANDS,
  escapeHtml,
  verifySecretToken,
  parseCommand,
  formatPreciosMessage,
  formatReporteMessage,
  formatMacroMessage,
  evaluateScheduledDispatch,
  ensureTelegramWebhook,
  handleUpdate,
} from "../src/index.js";

const SECRET = "super-secret-tridente-token";

const SAMPLE_MACRO_DATA = {
  updated_at: "2026-12-15T12:00:00Z",
  data_mode: "live_real",
  market_sources: {
    XAUUSD: "TwelveData",
    USTECH100: "TwelveData",
    DXY: "FRED",
    EURUSD: "TwelveData",
    USDJPY: "TwelveData",
  },
  kpis: {
    xauusd: 2655.4,
    xauusd_chg_pct: 0.42,
    ustech100: 21840.25,
    ustech100_chg_pct: -0.18,
    dxy: 106.825,
    dxy_chg_pct: 0.11,
    eurusd: 1.04925,
    eurusd_chg_pct: -0.15,
    usdjpy: 153.42,
    usdjpy_chg_pct: 0.27,
    us10y_nominal: 4.38,
    breakeven_10y: 2.31,
    real_yield_10y: 2.07,
    real_yield_z: 1.15,
  },
  cot: {
    summary: {
      GOLD: { net: 245100, wow_change: 12400, percentile_52w: 78.5, cot_index_52w: 76.2, regime_label: "Alcista Institucional", report_date: "2026-12-08" },
      NASDAQ: { net: 42150, wow_change: -3100, percentile_52w: 61.0, cot_index_52w: 58.4, regime_label: "Acumulación Moderada", report_date: "2026-12-08" },
      DXY: { net: 18900, wow_change: 950, percentile_52w: 67.2, cot_index_52w: 64.0, regime_label: "Demanda USD", report_date: "2026-12-08" },
      EUR: { net: -28400, wow_change: -4200, percentile_52w: 32.1, cot_index_52w: 30.0, regime_label: "Presión Bajista", report_date: "2026-12-08" },
      JPY: { net: -65200, wow_change: 5100, percentile_52w: 44.3, cot_index_52w: 41.8, regime_label: "Neutral Corto", report_date: "2026-12-08" },
    },
  },
};

const SAMPLE_SESSION_DATA = {
  status: "ok",
  mode: "session",
  risk_profile: "Moderado",
  generated_at: "2026-12-15T08:07:00Z",
  session_context: {
    session: "LONDON",
    session_label: "Apertura Londres",
    caracas_time: "04:07 VET",
    ny_time: "03:07 EST",
  },
  macro_context: {
    real_yield_10y: 2.07,
    breakeven_10y: 2.31,
    real_yield_z: 1.15,
    fred_mode: "live",
  },
  g8_report: {
    fx_market_available: true,
    currencies: {
      GBP: { bias: "ALCISTA", net_score: 1, strength_1d_pct: 0.62, strength_5d_pct: 1.45, strength_power_pct: 94.0 },
      USD: { bias: "ALCISTA", net_score: 4.5, strength_1d_pct: 0.28, strength_5d_pct: 0.85, strength_power_pct: 72.0 },
      EUR: { bias: "BAJISTA", net_score: -2.0, strength_1d_pct: -0.31, strength_5d_pct: -0.64, strength_power_pct: 25.0 },
      JPY: { bias: "BAJISTA", net_score: 0, strength_1d_pct: -0.58, strength_5d_pct: -1.32, strength_power_pct: 5.0 },
    },
    ranking: [
      { currency: "GBP", bias: "ALCISTA", net_score: 1, strength_1d_pct: 0.62, strength_5d_pct: 1.45, strength_power_pct: 94.0 },
      { currency: "USD", bias: "ALCISTA", net_score: 4.5, strength_1d_pct: 0.28, strength_5d_pct: 0.85, strength_power_pct: 72.0 },
      { currency: "EUR", bias: "BAJISTA", net_score: -2.0, strength_1d_pct: -0.31, strength_5d_pct: -0.64, strength_power_pct: 25.0 },
      { currency: "JPY", bias: "BAJISTA", net_score: 0, strength_1d_pct: -0.58, strength_5d_pct: -1.32, strength_power_pct: 5.0 },
    ],
    correlations: {
      window_days: 20,
      strongest_negative: [{ pair: "GBP↔JPY", currencies: ["GBP", "JPY"], corr_pct: -84.5 }],
      strongest_positive: [{ pair: "AUD↔NZD", currencies: ["AUD", "NZD"], corr_pct: 89.2 }],
    },
    pair_recommendations: {
      best_pair: {
        pair: "GBPJPY",
        base: "GBP",
        quote: "JPY",
        action: "COMPRA",
        confidence_pct: 86.4,
        price: 196.425,
        change_1d_pct: 1.2,
        currency_corr_pct: -84.5,
        rationale: "GBP +0.62% vs JPY -0.58% · Spread +1.20% · Corr 20d -85% · 5D alineado",
      },
      best_buy: { pair: "GBPJPY", action: "COMPRA", confidence_pct: 86.4 },
      best_sell: { pair: "EURUSD", action: "VENTA", confidence_pct: 71.2 },
    },
    events: ["US CPI Core m/m", "FOMC Press Conference"],
  },
  assets: [
    {
      symbol: "XAUUSD",
      price: 2655.4,
      change_pct: 0.42,
      verdict: "COMPRA_TRAMPA",
      direction: "LONG",
      entry_model: "Onda 2 + CRT",
      confluence: { score: 8, stars: "★★★★☆" },
      trade_plan: {
        entry: "2648.50",
        stop_loss: "2639.00",
        tp1_irl_be: "2664.00",
        tp2_daily: "2678.00",
      },
      data_source: "TwelveData",
    },
  ],
};

function makeBaseEnv(overrides = {}) {
  return {
    TELEGRAM_BOT_TOKEN: "123456:TEST_BOT_TOKEN",
    TELEGRAM_WEBHOOK_SECRET: SECRET,
    TELEGRAM_CHAT_ID: "99887766",
    GH_WORKFLOW_TOKEN: "ghp_test_workflow_token",
    GITHUB_OWNER: "treborzenemij7",
    GITHUB_REPO: "macro-terminal-fx",
    WORKFLOW_FILE: "session_alerts.yml",
    DASHBOARD_URL: "https://treborzenemij7.github.io/macro-terminal-fx/",
    PAGES_BASE_URL: "https://treborzenemij7.github.io/macro-terminal-fx",
    WORKER_PUBLIC_URL: "https://tridente-telegram-bot.treborzenemij7.workers.dev",
    ...overrides,
  };
}

function makeMockCtx() {
  const pending = [];
  return {
    pending,
    waitUntil(promise) {
      pending.push(promise);
    },
    async flush() {
      await Promise.all(pending);
    },
  };
}

function makeMockFetch(recorded) {
  return async (url, init = {}) => {
    const body = init.body ? JSON.parse(init.body) : null;
    recorded.push({ url: String(url), method: init.method || "GET", body, headers: init.headers });

    if (String(url).endsWith("/macro_dashboard_data.json")) {
      return new Response(JSON.stringify(SAMPLE_MACRO_DATA), { status: 200 });
    }
    if (String(url).endsWith("/session_alert_latest.json")) {
      return new Response(JSON.stringify(SAMPLE_SESSION_DATA), { status: 200 });
    }
    if (String(url).includes("/getWebhookInfo")) {
      return new Response(JSON.stringify({ ok: true, result: { url: "" } }), { status: 200 });
    }
    if (String(url).includes("api.telegram.org")) {
      return new Response(JSON.stringify({ ok: true, result: { message_id: 42 } }), { status: 200 });
    }
    if (String(url).includes("api.github.com")) {
      return new Response(null, { status: 204 });
    }
    return new Response("Not Found", { status: 404 });
  };
}

test("GET /health reports safe configuration flags without leaking secrets", async () => {
  const env = makeBaseEnv();
  const ctx = makeMockCtx();
  const res = await worker.fetch(new Request("https://tridente-telegram-bot.treborzenemij7.workers.dev/health"), env, ctx);
  assert.equal(res.status, 200);
  const raw = await res.text();
  assert.equal(raw.includes(SECRET), false);
  assert.equal(raw.includes("TEST_BOT_TOKEN"), false);
  const data = JSON.parse(raw);
  assert.equal(data.ok, true);
  assert.equal(data.service, "tridente-telegram-bot");
  assert.equal(data.bot_configured, true);
  assert.equal(data.webhook_secret_configured, true);
  assert.equal(data.chat_allowlist_configured, true);
  assert.equal(data.github_dispatch_configured, true);
  assert.deepEqual(data.commands, ["/start", "/reporte", "/macro", "/precios", "/ayuda"]);
});

test("POST /webhook rejects missing or invalid secret token with 401", async () => {
  const env = makeBaseEnv();
  const ctx = makeMockCtx();

  const resMissing = await worker.fetch(
    new Request("https://tridente-telegram-bot.treborzenemij7.workers.dev/webhook", {
      method: "POST",
      body: JSON.stringify({ message: { chat: { id: 99887766 }, text: "/start" } }),
    }),
    env,
    ctx,
  );
  assert.equal(resMissing.status, 401);

  const resWrong = await worker.fetch(
    new Request("https://tridente-telegram-bot.treborzenemij7.workers.dev/webhook", {
      method: "POST",
      headers: { "X-Telegram-Bot-Api-Secret-Token": "wrong-token" },
      body: JSON.stringify({ message: { chat: { id: 99887766 }, text: "/start" } }),
    }),
    env,
    ctx,
  );
  assert.equal(resWrong.status, 401);
  assert.equal(verifySecretToken(SECRET, SECRET), true);
  assert.equal(verifySecretToken("abc", "abcd"), false);
});

test("parseCommand parses slashes, @botname mentions, and arguments", () => {
  assert.deepEqual(parseCommand("/reporte@tridente_fx_bot londres"), {
    command: "reporte",
    args: ["londres"],
  });
  assert.deepEqual(parseCommand("/Precios"), { command: "precios", args: [] });
  assert.deepEqual(parseCommand("hola bot"), { command: "", args: ["hola", "bot"] });
});

test("TELEGRAM_CHAT_ID allowlist ignores unauthorized chats with HTTP 200 and no outgoing message", async () => {
  const env = makeBaseEnv();
  const ctx = makeMockCtx();
  const calls = [];
  const res = await handleUpdate(
    { message: { chat: { id: 11111111 }, text: "/start" } },
    env,
    ctx,
    { fetch: makeMockFetch(calls) },
  );
  assert.equal(res.ok, true);
  assert.equal(res.ignored, true);
  assert.equal(res.reason, "unauthorized_chat");
  assert.equal(calls.length, 0);
});

test("Commands /start, /precios, /reporte, /londres, /ny, /asia, /macro, /ayuda format HTML cleanly without IDEKFX", async () => {
  const env = makeBaseEnv();
  const commands = ["/start", "/precios", "/reporte", "/londres", "/ny", "/asia", "/macro", "/ayuda"];

  for (const text of commands) {
    const calls = [];
    const ctx = makeMockCtx();
    const res = await handleUpdate(
      { message: { chat: { id: 99887766 }, text } },
      env,
      ctx,
      { fetch: makeMockFetch(calls) },
    );
    await ctx.flush();

    assert.equal(res.ok, true);
    assert.equal(res.sent, true);
    assert.ok(res.replyHtml.length > 40);
    assert.ok(res.replyHtml.length <= 4000, `${text} exceeded max length`);
    assert.equal(res.replyHtml.toUpperCase().includes("IDEKFX"), false);

    const tgSend = calls.find((c) => c.url.includes("/sendMessage"));
    assert.ok(tgSend, `Expected sendMessage for ${text}`);
    assert.equal(tgSend.body.chat_id, 99887766);
    assert.equal(tgSend.body.parse_mode, "HTML");
  }

  const escaped = escapeHtml("<script>alert('x&y')</script>");
  assert.equal(escaped.includes("<"), false);
  assert.ok(formatPreciosMessage(SAMPLE_MACRO_DATA, env).includes("2,655.40"));
  assert.ok(formatReporteMessage(SAMPLE_SESSION_DATA, "NY", env).includes("XAUUSD"));
  assert.ok(formatMacroMessage(SAMPLE_MACRO_DATA, SAMPLE_SESSION_DATA, env).includes("245,100"));
});

test("callback_query answers callback and dispatches GitHub workflow_dispatch via ctx.waitUntil", async () => {
  const env = makeBaseEnv();
  const calls = [];
  const ctx = makeMockCtx();

  const res = await handleUpdate(
    {
      callback_query: {
        id: "cb-123",
        data: "dispatch:session:LONDON",
        message: { chat: { id: 99887766 } },
      },
    },
    env,
    ctx,
    { fetch: makeMockFetch(calls) },
  );
  await ctx.flush();

  assert.equal(res.ok, true);
  assert.equal(res.sent, true);
  const ack = calls.find((c) => c.url.includes("/answerCallbackQuery"));
  assert.equal(ack.body.callback_query_id, "cb-123");

  const dispatch = calls.find((c) => c.url.includes("/dispatches"));
  assert.ok(dispatch, "Expected GitHub Actions workflow_dispatch call");
  assert.equal(dispatch.body.ref, "main");
  assert.equal(dispatch.body.inputs.mode, "session");
  assert.equal(dispatch.body.inputs.session, "LONDON");
});

test("evaluateScheduledDispatch handles winter and summer DST accurately", () => {
  // Winter: Dec 15, 2026 (EST = UTC-5, GMT = UTC+0, VET = UTC-4)
  assert.equal(evaluateScheduledDispatch(new Date("2026-12-13T22:17:00Z")).reason, "macro_g8_schedule");
  assert.equal(evaluateScheduledDispatch(new Date("2026-12-15T11:17:00Z")).reason, "macro_g8_schedule");
  assert.equal(evaluateScheduledDispatch(new Date("2026-12-15T00:05:00Z")).session, "ASIA");
  assert.equal(evaluateScheduledDispatch(new Date("2026-12-15T08:05:00Z")).session, "LONDON");
  assert.equal(evaluateScheduledDispatch(new Date("2026-12-15T13:25:00Z")).session, "NY");

  // Summer: Jul 14, 2026 Tue (EDT = UTC-4, BST = UTC+1, VET = UTC-4)
  assert.equal(evaluateScheduledDispatch(new Date("2026-07-14T23:05:00Z")).session, "ASIA");
  assert.equal(evaluateScheduledDispatch(new Date("2026-07-14T07:05:00Z")).session, "LONDON");
  assert.equal(evaluateScheduledDispatch(new Date("2026-07-14T12:25:00Z")).session, "NY");

  // Saturday off-hours
  assert.equal(evaluateScheduledDispatch(new Date("2026-12-12T15:00:00Z")), null);
});

test("ensureTelegramWebhook registers webhook with secret_token and syncs commands", async () => {
  const env = makeBaseEnv();
  const calls = [];
  const res = await ensureTelegramWebhook(env, {
    fetch: makeMockFetch(calls),
    now: new Date("2026-12-15T12:05:00Z"),
  });

  assert.equal(res.ok, true);
  assert.equal(res.webhookUrl, "https://tridente-telegram-bot.treborzenemij7.workers.dev/webhook");
  assert.equal(res.webhookUpdated, true);

  const setHook = calls.find((c) => c.url.includes("/setWebhook"));
  assert.ok(setHook);
  assert.equal(setHook.body.secret_token, SECRET);
  assert.deepEqual(setHook.body.allowed_updates, ["message", "callback_query"]);

  const setCmds = calls.find((c) => c.url.includes("/setMyCommands"));
  assert.ok(setCmds);
  assert.equal(setCmds.body.commands.length, BOT_COMMANDS.length);
  assert.ok(setCmds.body.commands.some((c) => c.command === "precios"));
});

test("formatMacroMessage and formatReporteMessage render G8 percentages, 20D correlations, and best pair", () => {
  const env = makeBaseEnv();
  const macroHtml = formatMacroMessage(SAMPLE_MACRO_DATA, SAMPLE_SESSION_DATA, env);
  assert.ok(macroHtml.length <= 4000);
  assert.equal(macroHtml.toUpperCase().includes("IDEKFX"), false);
  assert.ok(macroHtml.includes("Semáforo Fundamental G8"));
  assert.ok(macroHtml.includes("+0.62%"));
  assert.ok(macroHtml.includes("Poder <code>94%</code>"));
  assert.ok(macroHtml.includes("GBP↔JPY -85%"));
  assert.ok(macroHtml.includes("AUD↔NZD 89%"));
  assert.ok(macroHtml.includes("GBPJPY → COMPRA"));
  assert.ok(macroHtml.includes("Alt. VENTA:"));

  const reporteHtml = formatReporteMessage(SAMPLE_SESSION_DATA, "NY", env);
  assert.ok(reporteHtml.length <= 4000);
  assert.equal(reporteHtml.toUpperCase().includes("IDEKFX"), false);
  assert.ok(reporteHtml.includes("Semáforo G8:"));
  assert.ok(reporteHtml.includes("GBPJPY → COMPRA"));
});

