# AGENTS.md — Macro Quant Terminal FX (`macro-terminal-fx`)

Guía operativa, reglas de seguridad y compuertas de verificación para cualquier agente o desarrollador en `treborzenemij7/macro-terminal-fx`.

## 1. Arquitectura del Proyecto

- **Backend & Feeds Python:** `server.py` (FastAPI), `fetch_macro.py` (FRED `DFII10`/`T10YIE` + Yahoo Finance + CFTC COT 52s), `fundamental_g8.py` (G8), `smc_strategy.py` (SMC + Albercas + Tridentes + confluencia) y `session_alerts.py` (alertas Telegram `TRIDENTE7_bot`).
- **Frontend & Edge:** `index.html` (ECharts) y `cloudflare-worker/` (Worker).
- **CI/Cron & Tests:** `.github/workflows/session_alerts.yml` y `tests/` (`test_macro_terminal.py`, `test_smc_session_alerts.py`).

## 2. Regla Cero Secretos

- **Prohibido** leer, imprimir o hardcodear `FRED_API_KEY`, `TWELVE_DATA_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, credenciales de Cloudflare o archivos `.env`.
- Usa variables de entorno o secretos de GitHub Actions. En pruebas locales usa siempre `--dry-run` antes de enviar mensajes reales a Telegram.

## 3. Antigravity Security Harness (`.agents/`)

- **Compuerta determinista `PreToolUse`:** `.agents/hooks.json` ejecuta `.agents/scripts/security-guard.mjs`:
  - **`deny`:** comandos destructivos (`rm -rf`, `Remove-Item -Recurse -Force`, `git push --force`, `git reset --hard`, `DROP TABLE`), instaladores ciegos (`curl | bash`, `irm | iex`), acceso a `.env`/credenciales y fuga de tokens (incluyendo tokens de Telegram `^\d{8,10}:...`, AWS, GitHub, API keys).
  - **`force_ask` (HITL):** deploys de Cloudflare Worker (`wrangler deploy` / `cf deploy`), `sudo`/`chmod`/`chown`, operaciones IAM/billing/delete y escritura sobre `.env*`.
- **Skills curadas (`.agents/skills/`):** `diagram-design` + 5 skills defensivas (`securing-agentic-ai-tool-invocation`, `auditing-mcp-servers-for-tool-poisoning`, `detecting-indirect-prompt-injection`, `implementing-secret-scanning-with-gitleaks`, `detecting-aws-credential-exposure-with-trufflehog`).

## 4. Verification Gates & Memoria Local (Fase 2)

1. **Pruebas obligatorias antes de PR:**
   - `python3 -m unittest discover -s tests -v` (o `pytest` según entorno).
   - Pruebas en seco de alertas: `python3 session_alerts.py --mode session --session NY --watchlist XAUUSD,USTECH100 --dry-run`.
2. **Prueba roja obligatoria:** Valida `.agents/scripts/security-guard.mjs` con entradas inválidas (`deny`) antes de confiar en verde; nunca ocultes exit codes detrás de pipes (`cmd | head`).
3. **Memoria Persistente Fase 2 (Opt-In):** Usa `agentmemory` en modo local sin API key (`127.0.0.1:3111`, plantillas en `.agents/agentmemory.env.example` y `.agents/mcp_config.agentmemory.example.json`) con `project: "macro-terminal-fx"`. No actives `OpenViking` en paralelo. Kill-switch: `npx -y @agentmemory/agentmemory@0.9.40 stop`.
