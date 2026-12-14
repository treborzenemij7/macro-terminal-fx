# Macro Quant Terminal FX

Plataforma macro-cuantitativa de producción para análisis intermercado (Tipos Reales `DFII10`, Breakevens `T10YIE`, Futuros/FX), posicionamiento institucional **CFTC Commitments of Traders (COT)** con percentiles históricos de 52 semanas y flujo operativo disciplinado pre-sesión Nueva York.

## Arquitectura del Proyecto

```text
macro-terminal-fx/
├── server.py                # Backend FastAPI ligero (sirve UI, /api/data, /api/cot, /api/refresh)
├── fetch_macro.py           # Motor FRED + Yahoo Finance + CFTC Socrata (5 activos COT)
├── index.html               # Terminal web oscuro con 3 gráficos ECharts sincronizados + Checklist NY
├── sample_macro_data.json   # Datos semilla realistas (MODO DEMO seguro antes del primer refresh)
├── start_terminal.bat       # Lanzador automático 1-clic para Windows (venv + uvicorn + navegador)
├── requirements.txt         # Dependencias Python de producción
└── tests/
    └── test_macro_terminal.py
```

## Cobertura CFTC COT (Percentiles Históricos de 52 Semanas)

| Activo | Código CFTC | Dataset Primario (Fallback) | Grupo Principal | Nota Técnica |
| :--- | :--- | :--- | :--- | :--- |
| **Oro (`GOLD`)** | `088691` | Disaggregated `72hh-3qpy` (`6dca-aqww`) | Managed Money | Correlación inversa vs `DFII10` |
| **Nasdaq-100 (`USTECH100`)** | `209742` | TFF `gpe5-46if` (`6dca-aqww`) | Leveraged Funds | Correlación inversa vs `DFII10` |
| **US Dollar Index (`DXY`)** | `098662` | TFF `gpe5-46if` (`6dca-aqww`) | Leveraged Funds | Diferencial directo vs `DFII10` |
| **Euro FX (`EURUSD`)** | `099741` | TFF `gpe5-46if` (`6dca-aqww`) | Leveraged Funds | Correlación inversa vs `DFII10` |
| **Japanese Yen (`USDJPY`)** | `097741` | TFF `gpe5-46if` (`6dca-aqww`) | Leveraged Funds | Futuro CME en `JPY/USD` (inverso al spot `USD/JPY`) |

Cada semana calcula:
- **Posición Neta (`Long - Short`)** y **Variación Semanal (`WoW`)**.
- **Percentil Móvil de 52 Semanas (`percentile_52w`)** e **Índice Estocástico COT 52s (`cot_index_52w`)**.
- **% sobre Open Interest (`net_pct_oi`)** y clasificación de régimen (`Extremo Largo ≥ 85%`, `Alcista`, `Neutro`, `Bajista`, `Extremo Corto ≤ 15%`).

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

## Pruebas Locales

```bash
python -m unittest discover -s tests -v
```