# Macro Quant Terminal FX

Plataforma macro-cuantitativa de producción para análisis intermercado (Tipos Reales `DFII10`, Breakevens `T10YIE`, Futuros/FX), posicionamiento institucional **CFTC Commitments of Traders (COT)** con percentiles históricos de 52 semanas y flujo operativo disciplinado pre-sesión Nueva York.

## Arquitectura del Proyecto

```text
macro-terminal-fx/
├── server.py                # Backend FastAPI ligero (sirve UI, /api/data, /api/cot, /api/refresh)
├── fetch_macro.py           # Motor FRED (API JSON + CSV) + Yahoo Finance + CFTC Socrata (5 activos COT)
├── fundamental_g8.py        # Motor Fundamental G8 (FairEconomy JSON + noticias HIGH próximas + sesgo por par)
├── smc_strategy.py          # Motor Cuantitativo: Fase 0 + SMC + Albercas + Tridentes + Perfiles + Confluencia
├── session_alerts.py        # Pipeline unificado TRIDENTE -> Alertas HTML exclusivas a Telegram
├── index.html               # Terminal web oscuro con 3 gráficos ECharts sincronizados + Checklist NY
├── sample_macro_data.json   # Datos semilla realistas (MODO DEMO seguro antes del primer refresh)
├── start_terminal.bat       # Lanzador automático 1-clic para Windows (venv + uvicorn + navegador)
├── requirements.txt         # Dependencias Python de producción
├── .github/workflows/
│   └── session_alerts.yml   # Cron automático DST + Outlook Semanal G8 + workflow_dispatch
└── tests/
    ├── test_macro_terminal.py
    └── test_smc_session_alerts.py
```

## Cobertura CFTC COT (Percentiles Históricos de 52 Semanas)

| Activo | Código CFTC | Dataset Primario (Fallback) | Grupo Principal | Nota Técnica |
| :--- | :--- | :--- | :--- | :--- |
| **`XAUUSD`** | `088691` | Disaggregated `72hh-3qpy` (`6dca-aqww`) | Managed Money | Ticker `XAUUSD=X` (fallback `GC=F`); inversa vs `DFII10` |
| **`USTECH100`** | `209742` | TFF `gpe5-46if` (`6dca-aqww`) | Leveraged Funds | Ticker `NQ=F` (fallback `^NDX` / `QQQ`); inversa vs `DFII10` |
| **`DXY`** | `098662` | TFF `gpe5-46if` (`6dca-aqww`) | Leveraged Funds | Diferencial directo vs `DFII10` |
| **`EURUSD`** | `099741` | TFF `gpe5-46if` (`6dca-aqww`) | Leveraged Funds | Correlación inversa vs `DFII10` |
| **`USDJPY`** | `097741` | TFF `gpe5-46if` (`6dca-aqww`) | Leveraged Funds | Futuro CME en `JPY/USD` (inverso al spot `USD/JPY`) |

Cada semana calcula:
- **Posición Neta (`Long - Short`)** y **Variación Semanal (`WoW`)**.
- **Percentil Móvil de 52 Semanas (`percentile_52w`)** e **Índice Estocástico COT 52s (`cot_index_52w`)**.
- **% sobre Open Interest (`net_pct_oi`)** y clasificación de régimen (`Extremo Largo ≥ 85%`, `Alcista`, `Neutro`, `Bajista`, `Extremo Corto ≤ 15%`).

## Alertas Automáticas Unificadas (TRIDENTE -> Telegram)

El flujo `.github/workflows/session_alerts.yml` unifica la lógica macro-cuantitativa y calendario G8 entregando reportes HTML de alta lectura exclusivamente a Telegram (`TRIDENTE7_bot`):

| Disparador / Sesión | Horario Objetivo | Cron UTC (con respaldo +20/+30m) | Alcance Analítico |
| :--- | :--- | :--- | :--- |
| **Informe Macro G8 (`weekly`)** | Dom `18:17 VET` y Lun–Vie `07:17 VET` | `17,47 22 * * 0` y `17,47 11 * * 1-5` | Scorecard G8 completo (`USD..NZD`), eventos `HIGH/MEDIUM`, `DFII10`, COT 52s y calendario |
| **Asia (`ASIA`)** | `19:00 America/New_York` (Dom–Jue) | `7,27 23 * * 0-4` y `7,27 0 * * 1-5` | Apertura de Asia, ARL hasta Frankfurt (`07:00 Europe/London`), Fase 0, G8 y radar de niveles |
| **Londres (`LONDON`)** | `08:00 Europe/London` (Lun–Vie) | `7,27 7,8 * * 1-5` | Barrido ARL / Frankfurt, Tridentes, filtros de liquidez, confluencia `0–100` y POIs LTF |
| **Nueva York (`NY`)** | `08:30 America/New_York` (Lun–Vie) | `23,43 12,13 * * 1-5` | Confirmación pre-NY (`DCE`/`CE`/`IPDA`/`S2B`/`B2S`), riesgo según perfil Tridente, FRED `DFII10` + COT |

### Secretos y Variables en GitHub Actions

Configura estos **4 secretos** en **Settings → Secrets and variables → Actions → Repository secrets** (o dentro del Environment `FRED_API_KEY`):

1. `FRED_API_KEY` — Clave oficial API de FRED (`DFII10`, `T10YIE`).
2. `TWELVE_DATA_API_KEY` — Clave API de Twelve Data (`XAU/USD`, intento `NDX` con fallback automático a `NQ=F` / `QQQ`).
3. `TELEGRAM_BOT_TOKEN` — Token del Bot de Telegram (`BotFather`).
4. `TELEGRAM_CHAT_ID` — ID numérico del chat o canal de Telegram donde recibirás las alertas.

Opcionalmente puedes crear la *Repository variable* `PRICE_ALERTS_JSON` (por ejemplo: `[{"symbol":"XAUUSD","condition":"MAYOR A","price":2700}]`) para disparar alertas predictivas personalizadas estilo **Tridente**.

### Ejecución Manual y Pruebas en Seco

- **Desde GitHub:** pestaña **Actions → Session SMC & Liquidity Telegram Alerts → Run workflow** (elige `mode`: `session` o `weekly`, `session`, `watchlist`, `risk_profile`: `Moderado`/`Conservador`/`Agresivo` y `dry_run`).
- **Desde terminal local:**

```bash
python session_alerts.py --mode session --session NY --watchlist XAUUSD,USTECH100 --risk-profile Moderado --dry-run
python session_alerts.py --mode weekly --watchlist XAUUSD,USTECH100 --dry-run
```

## Endpoints del Backend (`server.py`)

- `GET /` — Sirve `index.html`.
- `GET /api/health` — Estado del servidor, fuente activa (`live` / `sample`), fecha de última actualización y estado del lock de refresco.
- `GET /api/data` (alias `GET /macro_dashboard_data.json`) — Payload completo con KPIs, alertas detectadas, resumen/series COT y últimos 252 días hábiles.
- `GET /api/cot` — Resumen y serie semanal de los 5 contratos COT.
- `POST /api/refresh` — Ejecuta `fetch_macro.build_dashboard_payload()` sin reiniciar el servidor (protegido con `asyncio.Lock`: devuelve `409` si ya hay un refresco en curso y `503` con fallback seguro si falla la red).

## Inicio Rápido en Windows

1. Clona o descarga este repositorio.
2. Haz doble clic en **`start_terminal.bat`**:
   - Crea automáticamente el entorno virtual `.venv` si no existe e instala `requirements.txt`.
   - Arranca `uvicorn server:app --host 127.0.0.1 --port 8000` con descarga inicial en segundo plano (`MACRO_AUTO_REFRESH=1`).
   - Espera a que `/api/health` responda HTTP `200` y abre automáticamente `http://127.0.0.1:8000` en tu navegador.
3. En la interfaz web, usa el botón **`Actualizar en Vivo`** en cualquier momento para recargar FRED, Yahoo Finance y CFTC COT sin reiniciar.

## Módulo Pre-Sesión Nueva York (`localStorage`)

- **Matriz de Sesgo Semanal** (`ALCISTA` / `NEUTRO` / `BAJISTA`) + nivel clave HTF y detector automático de alineación/contradicción frente al percentil COT 52s.
- **Checklist Macro Semanal (6 pasos)** y **Filtro Diario Pre-NY (5 pasos)** con semáforo operativo automático (`LUZ VERDE` / `PRECAUCIÓN` / `NO OPERAR`).
- **Bitácora de Alertas de Divergencia**: permite capturar en 1 clic señales automáticas (`|Z| ≥ 1.5σ` o extremos COT) o registrar notas manuales con instantánea de `DFII10`, divergencia y percentil COT, además de **Exportar / Importar JSON**.

## Bot Interactivo 24/7 en Cloudflare Workers (`cloudflare-worker/`)

El menú interactivo de Telegram responde 24/7 mediante el Cloudflare Worker `tridente-telegram-bot` (`cloudflare-worker/src/index.js`), sin depender de servidores locales:

- **Comandos soportados:** `/start`, `/precios` (precios live y tasas US10Y/Real Yield), `/reporte` (`/londres`, `/ny`, `/asia`), `/macro` (Semáforo G8 con fuerza %, correlaciones 20d y Mejor Par del Día + FRED + COT 52s) y `/ayuda`, además de botones inline (`callback_query`).
- **Auto-registro y seguridad:** verifica `POST /webhook` con `X-Telegram-Bot-Api-Secret-Token` (`timingSafeEqual`) y un cron (`*/10 * * * *`) ejecuta `setWebhook` + `setMyCommands` automáticamente en cuanto `TELEGRAM_BOT_TOKEN` está configurado en Cloudflare Settings (opcionalmente `GH_WORKFLOW_TOKEN` y `TELEGRAM_CHAT_ID` para despacho bajo demanda y lista blanca).

## Pruebas Locales

```bash
node --test cloudflare-worker/test/worker.test.mjs
python -m unittest discover -s tests -v
```