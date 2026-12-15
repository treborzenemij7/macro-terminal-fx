import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

REPO_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_DIR))

import fetch_macro  # noqa: E402
import fundamental_g8  # noqa: E402
import session_alerts  # noqa: E402
import smc_strategy  # noqa: E402


def _linspace(start: float, stop: float, count: int) -> list[float]:
    if count <= 1:
        return [float(start)]
    step = (stop - start) / (count - 1)
    return [float(start + step * i) for i in range(count)]


def _make_ohlcv_bars(
    start_dt: datetime,
    periods: int,
    step_minutes: int,
    closes: list[float],
    spread: float = 2.0,
) -> list[dict]:
    bars = []
    for i in range(periods):
        dt = start_dt + timedelta(minutes=step_minutes * i)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        c = float(closes[i])
        o = float(closes[i - 1]) if i > 0 else c - 0.5
        h = max(o, c) + spread
        l = min(o, c) - spread
        bars.append({"dt": dt, "Open": o, "High": h, "Low": l, "Close": c, "Volume": 100.0})
    return bars


class _DummyResponse:
    def __init__(self, status_code=200, json_data=None, text="", http_err_msg=None):
        self.status_code = status_code
        self._json = json_data
        self.text = text
        self._http_err_msg = http_err_msg

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self._http_err_msg or f"HTTP {self.status_code}")

    def json(self):
        return self._json


class _DummyHttpSession:
    def __init__(self, get_handler=None, post_handler=None):
        self.get_handler = get_handler
        self.post_handler = post_handler
        self.calls = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append(("GET", url, params))
        if self.get_handler:
            return self.get_handler(url, params)
        raise AssertionError(f"Unexpected GET: {url}")

    def post(self, url, json=None, timeout=None):
        self.calls.append(("POST", url, json))
        if self.post_handler:
            return self.post_handler(url, json)
        raise AssertionError(f"Unexpected POST: {url}")

    def close(self):
        pass


class _DuckMultiIndexDF:
    """Simula un pandas.DataFrame con columnas MultiIndex estilo yfinance >= 0.2.50."""

    empty = False
    columns = [("Open", "NQ=F"), ("High", "NQ=F"), ("Low", "NQ=F"), ("Close", "NQ=F"), ("Volume", "NQ=F")]

    def iterrows(self):
        rows = [
            (
                datetime(2026, 3, 10, 12, 0, tzinfo=timezone.utc),
                {
                    ("Open", "NQ=F"): 20000.0,
                    ("High", "NQ=F"): 20025.0,
                    ("Low", "NQ=F"): 19990.0,
                    ("Close", "NQ=F"): 20015.0,
                    ("Volume", "NQ=F"): 1200.0,
                },
            ),
            (
                datetime(2026, 3, 10, 12, 5, tzinfo=timezone.utc),
                {
                    ("Open", "NQ=F"): 20015.0,
                    ("High", "NQ=F"): 20040.0,
                    ("Low", "NQ=F"): 20010.0,
                    ("Close", "NQ=F"): 20030.0,
                    ("Volume", "NQ=F"): 950.0,
                },
            ),
        ]
        return iter(rows)


class TestFredJsonAndFallback(unittest.TestCase):
    def test_parse_fred_observations_and_csv(self):
        obs = [
            {"date": "2026-01-03", "value": "."},
            {"date": "2026-01-02", "value": "2.10"},
            {"date": "2026-01-01", "value": "2.05"},
            {"date": "2026-01-02", "value": "2.12"},
            {"date": "bad-date", "value": "1.0"},
            {"date": "2026-01-04", "value": "NaN"},
        ]
        self.assertEqual(
            fetch_macro.parse_fred_observations(obs),
            [("2026-01-01", 2.05), ("2026-01-02", 2.12)],
        )

        csv_txt = "observation_date,DFII10\n2025-12-31,1.90\n2026-01-02,1.98\n2026-01-03,.\n2026-01-05,2.04\n"
        self.assertEqual(
            fetch_macro.parse_fred_csv(csv_txt, start_date="2026-01-01"),
            [("2026-01-02", 1.98), ("2026-01-05", 2.04)],
        )

    def test_fetch_fred_points_uses_json_api_when_key_present(self):
        def handler(url, params):
            self.assertIn("api.stlouisfed.org/fred/series/observations", url)
            self.assertEqual(params["api_key"], "secret_fred_xyz")
            return _DummyResponse(
                200,
                json_data={
                    "observations": [
                        {"date": "2026-01-02", "value": "2.15"},
                        {"date": "2026-01-03", "value": "."},
                        {"date": "2026-01-05", "value": "2.20"},
                    ]
                },
            )

        sess = _DummyHttpSession(get_handler=handler)
        pts, src = fetch_macro.fetch_fred_points("DFII10", "2026-01-01", session=sess, api_key="secret_fred_xyz")
        self.assertEqual(src, "fred_api_json")
        self.assertEqual(pts, [("2026-01-02", 2.15), ("2026-01-05", 2.20)])

    def test_fetch_fred_points_falls_back_to_csv_on_json_error(self):
        def handler(url, params):
            if "api.stlouisfed.org" in url:
                return _DummyResponse(500)
            return _DummyResponse(
                200,
                text="observation_date,DFII10\n2026-01-02,1.98\n2026-01-05,2.04\n",
            )

        sess = _DummyHttpSession(get_handler=handler)
        pts, src = fetch_macro.fetch_fred_points("DFII10", "2026-01-01", session=sess, api_key="secret_fred_xyz")
        self.assertEqual(src, "fred_csv")
        self.assertEqual(pts[-1], ("2026-01-05", 2.04))


class TestSmcStrategyAndAlbercas(unittest.TestCase):
    def test_normalize_ohlcv_bars_handles_duck_multiindex(self):
        bars = smc_strategy.normalize_ohlcv_bars(_DuckMultiIndexDF())
        self.assertEqual(len(bars), 2)
        self.assertEqual(bars[0]["Close"], 20015.0)
        self.assertEqual(bars[1]["High"], 20040.0)

    def test_fase_mercado_all_6_regimes(self):
        n = 150
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        up = _linspace(100.0, 260.0, n)

        df_up_strong = _make_ohlcv_bars(start, n, 240, up, spread=2.0)
        for b in df_up_strong[-10:]:
            b["High"] += 12.0
            b["Low"] -= 12.0
        self.assertEqual(smc_strategy.summarize_fase_mercado(df_up_strong, symbol="XAUUSD")["fase"], "Alcista Fuerte")

        df_up_weak = _make_ohlcv_bars(start, n, 240, up, spread=8.0)
        for b in df_up_weak[-20:]:
            b["High"] = b["Close"] + 0.3
            b["Low"] = b["Close"] - 0.3
        self.assertEqual(smc_strategy.summarize_fase_mercado(df_up_weak, symbol="XAUUSD")["fase"], "Alcista Débil")

        dn = _linspace(260.0, 100.0, n)
        df_dn_strong = _make_ohlcv_bars(start, n, 240, dn, spread=2.0)
        for b in df_dn_strong[-10:]:
            b["High"] += 12.0
            b["Low"] -= 12.0
        self.assertEqual(smc_strategy.summarize_fase_mercado(df_dn_strong, symbol="XAUUSD")["fase"], "Bajista Fuerte")

        df_dn_weak = _make_ohlcv_bars(start, n, 240, dn, spread=8.0)
        for b in df_dn_weak[-20:]:
            b["High"] = b["Close"] + 0.3
            b["Low"] = b["Close"] - 0.3
        self.assertEqual(smc_strategy.summarize_fase_mercado(df_dn_weak, symbol="XAUUSD")["fase"], "Bajista Débil")

        flat = [200.0] * n
        df_rng_high = _make_ohlcv_bars(start, n, 240, flat, spread=2.0)
        for b in df_rng_high[-10:]:
            b["High"] += 10.0
            b["Low"] -= 10.0
        self.assertEqual(smc_strategy.summarize_fase_mercado(df_rng_high, symbol="XAUUSD")["fase"], "Rango Alto")

        df_rng_low = _make_ohlcv_bars(start, n, 240, flat, spread=6.0)
        for b in df_rng_low[-20:]:
            b["High"] = 200.4
            b["Low"] = 199.6
        self.assertEqual(smc_strategy.summarize_fase_mercado(df_rng_low, symbol="XAUUSD")["fase"], "Rango Bajo")

    def test_filtro_liquidez_nodos(self):
        hit, nearest = smc_strategy.filtro_liquidez_nodos(2655.0, [2600.0, 2660.0, 2720.0], tolerancia=10.0)
        self.assertTrue(hit)
        self.assertEqual(nearest, 2660.0)
        miss, _ = smc_strategy.filtro_liquidez_nodos(2630.0, [2600.0, 2660.0], tolerancia=10.0)
        self.assertFalse(miss)

    def test_tridentes_bullish_and_bearish(self):
        t0 = datetime(2026, 3, 10, 8, 0, tzinfo=timezone.utc)
        bull_bars = [
            {"dt": t0, "Open": 105.0, "High": 107.0, "Low": 104.0, "Close": 105.5},
            {"dt": t0 + timedelta(hours=4), "Open": 102.0, "High": 104.0, "Low": 100.0, "Close": 100.5},
            {"dt": t0 + timedelta(hours=8), "Open": 100.0, "High": 101.0, "Low": 97.5, "Close": 100.2},
            {"dt": t0 + timedelta(hours=12), "Open": 103.0, "High": 108.0, "Low": 99.5, "Close": 107.0},
        ]
        t_bull = smc_strategy.evaluate_tridentes(bull_bars, symbol="XAUUSD")
        self.assertEqual(t_bull["signal"], "TRIDENTE_ALCISTA")
        self.assertTrue(t_bull["locked"])

        bear_bars = [
            {"dt": t0, "Open": 100.0, "High": 101.5, "Low": 99.0, "Close": 101.0},
            {"dt": t0 + timedelta(hours=4), "Open": 101.0, "High": 103.0, "Low": 100.5, "Close": 102.5},
            {"dt": t0 + timedelta(hours=8), "Open": 103.0, "High": 109.0, "Low": 102.0, "Close": 102.8},
            {"dt": t0 + timedelta(hours=12), "Open": 101.0, "High": 103.5, "Low": 98.0, "Close": 98.5},
        ]
        t_bear = smc_strategy.evaluate_tridentes(bear_bars, symbol="XAUUSD")
        self.assertEqual(t_bear["signal"], "TRIDENTE_BAJISTA")

    def test_arl_dst_windows_winter_and_summer(self):
        # Invierno: 2026-01-14 -> 19:00 EST = 00:00 UTC; 07:00 GMT = 07:00 UTC
        t_w = datetime(2026, 1, 13, 22, 0, tzinfo=timezone.utc)
        bars_w = []
        for i in range(24):
            dt = t_w + timedelta(minutes=30 * i)
            in_win = 0 <= dt.hour < 7
            bars_w.append(
                {
                    "dt": dt,
                    "Open": 100.0,
                    "High": 120.0 if in_win else 150.0,
                    "Low": 95.0 if in_win else 85.0,
                    "Close": 105.0,
                }
            )
        daily_w = _make_ohlcv_bars(datetime(2025, 12, 1, tzinfo=timezone.utc), 45, 1440, _linspace(100, 120, 45))
        pools_w = smc_strategy.compute_liquidity_pools(daily_w, bars_w, symbol="XAUUSD")
        self.assertEqual(pools_w["arl_h"], 120.0)
        self.assertEqual(pools_w["arl_l"], 95.0)

        # Verano: 2026-07-14 -> 19:00 EDT = 23:00 UTC; 07:00 BST = 06:00 UTC
        t_s = datetime(2026, 7, 13, 21, 0, tzinfo=timezone.utc)
        bars_s = []
        for i in range(24):
            dt = t_s + timedelta(minutes=30 * i)
            in_win = dt.hour == 23 or (0 <= dt.hour < 6)
            bars_s.append(
                {
                    "dt": dt,
                    "Open": 100.0,
                    "High": 125.0 if in_win else 160.0,
                    "Low": 98.0 if in_win else 80.0,
                    "Close": 105.0,
                }
            )
        daily_s = _make_ohlcv_bars(datetime(2026, 6, 1, tzinfo=timezone.utc), 45, 1440, _linspace(100, 120, 45))
        pools_s = smc_strategy.compute_liquidity_pools(daily_s, bars_s, symbol="XAUUSD")
        self.assertEqual(pools_s["arl_h"], 125.0)
        self.assertEqual(pools_s["arl_l"], 98.0)

    def test_htf_hierarchy_warning_blocks_counter_trend_minor_sweep(self):
        pools = {
            "pwl": 2500.0,
            "pwh": 2700.0,
            "pml": 2450.0,
            "pmh": 2750.0,
            "pdl": 2540.0,
            "pdh": 2600.0,
            "named_high_pools": {"pdh": 2600.0, "pwh": 2700.0},
            "named_low_pools": {"pwl": 2500.0, "pdl": 2540.0},
            "all_levels": [2500.0, 2540.0, 2600.0, 2700.0],
        }
        td = datetime(2026, 3, 1, tzinfo=timezone.utc)
        df_daily = [
            {"dt": td, "Open": 2530.0, "High": 2550.0, "Low": 2510.0, "Close": 2520.0},
            {"dt": td + timedelta(days=1), "Open": 2520.0, "High": 2540.0, "Low": 2490.0, "Close": 2530.0},
            {"dt": td + timedelta(days=2), "Open": 2530.0, "High": 2595.0, "Low": 2520.0, "Close": 2590.0},
        ]
        ti = datetime(2026, 3, 4, 8, 0, tzinfo=timezone.utc)
        df_intra = [
            {"dt": ti, "Open": 2585.0, "High": 2592.0, "Low": 2583.0, "Close": 2590.0},
            {"dt": ti + timedelta(minutes=5), "Open": 2590.0, "High": 2595.0, "Low": 2588.0, "Close": 2594.0},
            {"dt": ti + timedelta(minutes=10), "Open": 2594.0, "High": 2599.0, "Low": 2592.0, "Close": 2598.0},
            {"dt": ti + timedelta(minutes=15), "Open": 2598.0, "High": 2605.0, "Low": 2595.0, "Close": 2596.0},
        ]
        sweeps = smc_strategy.detect_liquidity_sweeps(df_intra, pools, df_daily=df_daily, symbol="XAUUSD")
        self.assertTrue(sweeps["htf_hierarchy_conflict"])
        self.assertIn("ALERTA JERARQUÍA HTF", sweeps["htf_hierarchy_warning"])

        ltf = smc_strategy.detect_ltf_confirmation(df_intra, df_intra, pools, sweeps, "ALCISTA", symbol="XAUUSD")
        self.assertEqual(ltf["model"], "ESPERAR")

    def test_fvg_and_virgin_ob_detection(self):
        t0 = datetime(2026, 3, 10, 8, 0, tzinfo=timezone.utc)
        bars = [
            {"dt": t0, "Open": 103.0, "High": 104.0, "Low": 101.0, "Close": 102.0},
            {"dt": t0 + timedelta(minutes=15), "Open": 102.0, "High": 103.0, "Low": 99.0, "Close": 100.0},
            {"dt": t0 + timedelta(minutes=30), "Open": 100.0, "High": 108.0, "Low": 100.0, "Close": 107.0},
            {"dt": t0 + timedelta(minutes=45), "Open": 107.0, "High": 110.0, "Low": 106.0, "Close": 109.5},
            {"dt": t0 + timedelta(minutes=60), "Open": 109.5, "High": 112.0, "Low": 108.0, "Close": 111.0},
            {"dt": t0 + timedelta(minutes=75), "Open": 111.0, "High": 113.0, "Low": 109.0, "Close": 112.0},
        ]
        infs = smc_strategy.detect_inefficiencies_fvg(bars, symbol="XAUUSD")
        self.assertTrue(len(infs["bullish"]) >= 1)
        self.assertEqual(infs["bullish"][0]["low"], 103.0)
        self.assertEqual(infs["bullish"][0]["high"], 106.0)

        obs = smc_strategy.detect_order_blocks(bars, symbol="XAUUSD")
        self.assertTrue(len(obs["bullish"]) >= 1)
        self.assertTrue(obs["bullish"][0]["virgin"])
        self.assertEqual(obs["bullish"][0]["open_entry"], 102.0)

    def test_evaluate_asset_strategy_end_to_end(self):
        daily = _make_ohlcv_bars(
            datetime(2026, 1, 10, tzinfo=timezone.utc),
            45,
            1440,
            _linspace(2500.0, 2650.0, 45),
            spread=15.0,
        )
        h4 = _make_ohlcv_bars(
            datetime(2026, 2, 1, tzinfo=timezone.utc),
            130,
            240,
            _linspace(2540.0, 2620.0, 130),
            spread=4.0,
        )

        m5_open = [2638, 2636, 2634, 2632, 2634, 2632, 2635, 2641, 2645, 2644, 2646, 2649, 2652, 2651, 2653, 2655, 2656, 2658, 2659, 2660]
        m5_close = [2636, 2634, 2632, 2635, 2631, 2636, 2641, 2645, 2644, 2647, 2650, 2653, 2651, 2654, 2656, 2657, 2659, 2660, 2661, 2663]
        pdl_approx = float(daily[-2]["Low"])
        m5 = []
        t_m5 = datetime(2026, 2, 23, 12, 0, tzinfo=timezone.utc)
        for i in range(20):
            o = float(m5_open[i])
            c = float(m5_close[i])
            h = max(o, c) + 1.0
            l = min(o, c) - 1.0
            if i == 4:
                l = pdl_approx - 3.0
                c = pdl_approx + 1.5
                o = pdl_approx + 3.0
                h = pdl_approx + 4.0
            m5.append({"dt": t_m5 + timedelta(minutes=5 * i), "Open": o, "High": h, "Low": l, "Close": c})

        m15 = session_alerts.resample_ohlcv(m5, "15min")
        res = smc_strategy.evaluate_asset_strategy(
            symbol="XAUUSD",
            df_daily=daily,
            df_h4=h4,
            df_m15=m15,
            df_m5=m5,
            macro_context={"real_yield_10y": 1.85, "real_yield_z": -1.2},
            cot_summary={"net": 195000, "percentile_52w": 78.0, "regime": "Alcista"},
        )
        self.assertEqual(res["symbol"], "XAUUSD")
        self.assertIn(res["entry_model"], {"DCE", "CE", "IPDA", "B2S", "ESPERAR"})
        self.assertEqual(res["macro_cot"]["macro_bias"], "ALCISTA")


class TestSessionAlertsPipeline(unittest.TestCase):
    def test_schedule_windows_respect_dst(self):
        run_asia_w, sess, _ = session_alerts.should_run_in_schedule_window(
            datetime(2026, 1, 14, 0, 5, tzinfo=timezone.utc)
        )
        self.assertTrue(run_asia_w)
        self.assertEqual(sess, "ASIA")
        skip_asia_w, _, _ = session_alerts.should_run_in_schedule_window(
            datetime(2026, 1, 13, 23, 5, tzinfo=timezone.utc)
        )
        self.assertFalse(skip_asia_w)

        run_lon_w, sess, _ = session_alerts.should_run_in_schedule_window(
            datetime(2026, 1, 14, 8, 5, tzinfo=timezone.utc)
        )
        self.assertTrue(run_lon_w)
        self.assertEqual(sess, "LONDON")
        skip_lon_w, _, _ = session_alerts.should_run_in_schedule_window(
            datetime(2026, 1, 14, 7, 5, tzinfo=timezone.utc)
        )
        self.assertFalse(skip_lon_w)

        run_ny_w, sess, _ = session_alerts.should_run_in_schedule_window(
            datetime(2026, 1, 14, 13, 30, tzinfo=timezone.utc)
        )
        self.assertTrue(run_ny_w)
        self.assertEqual(sess, "NY")
        skip_ny_w, _, _ = session_alerts.should_run_in_schedule_window(
            datetime(2026, 1, 14, 12, 30, tzinfo=timezone.utc)
        )
        self.assertFalse(skip_ny_w)

        run_asia_s, sess, _ = session_alerts.should_run_in_schedule_window(
            datetime(2026, 7, 14, 23, 5, tzinfo=timezone.utc)
        )
        self.assertTrue(run_asia_s)
        self.assertEqual(sess, "ASIA")
        skip_asia_s, _, _ = session_alerts.should_run_in_schedule_window(
            datetime(2026, 7, 15, 0, 5, tzinfo=timezone.utc)
        )
        self.assertFalse(skip_asia_s)

        run_lon_s, sess, _ = session_alerts.should_run_in_schedule_window(
            datetime(2026, 7, 14, 7, 5, tzinfo=timezone.utc)
        )
        self.assertTrue(run_lon_s)
        self.assertEqual(sess, "LONDON")

        run_ny_s, sess, _ = session_alerts.should_run_in_schedule_window(
            datetime(2026, 7, 14, 12, 30, tzinfo=timezone.utc)
        )
        self.assertTrue(run_ny_s)
        self.assertEqual(sess, "NY")

    def test_resample_ohlcv_5m_to_15m_and_1h_to_4h(self):
        bars_5m = _make_ohlcv_bars(
            datetime(2026, 3, 10, 8, 0, tzinfo=timezone.utc),
            6,
            5,
            [100, 102, 101, 103, 106, 104],
            spread=1.0,
        )
        bars_15m = session_alerts.resample_ohlcv(bars_5m, "15min")
        self.assertEqual(len(bars_15m), 2)
        self.assertEqual(bars_15m[0]["Close"], 101.0)
        self.assertEqual(bars_15m[1]["High"], 107.0)

        bars_1h = _make_ohlcv_bars(
            datetime(2026, 3, 10, 0, 0, tzinfo=timezone.utc),
            8,
            60,
            [10, 11, 12, 13, 14, 15, 16, 17],
            spread=1.0,
        )
        bars_4h = session_alerts.resample_ohlcv(bars_1h, "4h")
        self.assertEqual(len(bars_4h), 2)
        self.assertEqual(bars_4h[0]["Close"], 13.0)
        self.assertEqual(bars_4h[1]["Close"], 17.0)

    def test_twelve_data_client_retry_and_secret_redaction(self):
        attempts = {"count": 0}

        def handler(url, params):
            attempts["count"] += 1
            if params["symbol"] == "NDX":
                return _DummyResponse(
                    200,
                    json_data={"status": "error", "code": 403, "message": "NDX requires Pro plan apikey=td_secret_123"},
                )
            if attempts["count"] == 1:
                return _DummyResponse(429)
            return _DummyResponse(
                200,
                json_data={
                    "status": "ok",
                    "values": [
                        {"datetime": "2026-03-10 12:00:00", "open": "2650", "high": "2655", "low": "2648", "close": "2653", "volume": "10"},
                        {"datetime": "2026-03-10 12:05:00", "open": "2653", "high": "2658", "low": "2652", "close": "2656", "volume": "15"},
                    ],
                },
            )

        sess = _DummyHttpSession(get_handler=handler)
        client = session_alerts.TwelveDataClient(
            api_key="td_secret_123",
            session=sess,
            min_interval_seconds=0.0,
            sleep_fn=lambda _: None,
        )
        bars = client.fetch_time_series("XAU/USD", "5min", outputsize=2)
        self.assertEqual(len(bars), 2)
        self.assertEqual(bars[-1]["Close"], 2656.0)

        with self.assertRaises(ValueError) as ctx_err:
            client.fetch_time_series("NDX", "1day", outputsize=10)
        self.assertNotIn("td_secret_123", str(ctx_err.exception))
        self.assertIn("NDX", client.unavailable_symbols)

    def test_fetch_macro_and_cot_context_mocked(self):
        obs_dfii10 = [
            {"date": (datetime(2026, 2, 1) + timedelta(days=i)).strftime("%Y-%m-%d"), "value": f"{2.10 - 0.02 * i:.2f}"}
            for i in range(15)
        ]

        def handler(url, params):
            if "api.stlouisfed.org" in url:
                sid = params.get("series_id")
                if sid == "DFII10":
                    return _DummyResponse(200, json_data={"observations": obs_dfii10})
                return _DummyResponse(200, json_data={"observations": [{"date": "2026-02-15", "value": "2.35"}]})
            if "publicreporting.cftc.gov" in url:
                rows = [
                    {
                        "report_date_as_yyyy_mm_dd": f"2026-01-{10 + i:02d}T00:00:00.000",
                        "open_interest_all": "500000",
                        "m_money_positions_long_all": str(210000 + i * 2000),
                        "m_money_positions_short_all": "70000",
                    }
                    for i in range(6)
                ]
                return _DummyResponse(200, json_data=rows)
            return _DummyResponse(404)

        sess = _DummyHttpSession(get_handler=handler)
        warnings = []
        macro_ctx, cot_map = session_alerts.fetch_macro_and_cot_context(
            watchlist=["XAUUSD"],
            fred_api_key="fred_mock_ok",
            warnings=warnings,
            session=sess,
        )
        self.assertEqual(macro_ctx["fred_mode"], "JSON API Oficial")
        self.assertIsNotNone(macro_ctx["real_yield_10y"])
        self.assertLess(macro_ctx["real_yield_z"], 0.0)
        self.assertAlmostEqual(macro_ctx["breakeven_10y"], 2.35)
        self.assertIn("XAUUSD", cot_map)
        self.assertGreater(cot_map["XAUUSD"]["net"], 100000)

    def test_format_and_send_telegram_messages_escapes_and_chunks(self):
        huge_warning = "Riesgo <alerta> & test " * 250
        report = {
            "session_context": {
                "session": "NY",
                "session_label": "Pre/Apertura Nueva York",
                "ny_time": "2026-03-10 08:30 EDT",
                "london_time": "2026-03-10 12:30 GMT",
                "caracas_time": "2026-03-10 08:30 VET",
            },
            "macro_context": {
                "fred_mode": "JSON API Oficial",
                "real_yield_10y": 1.92,
                "real_yield_z": -1.1,
                "breakeven_10y": 2.34,
            },
            "assets": [
                {
                    "symbol": "XAUUSD",
                    "data_source": "Twelve Data (XAU/USD)",
                    "price": 2655.4,
                    "verdict": "COMPRA (DCE)",
                    "entry_model": "DCE",
                    "risk_pct": 1.0,
                    "trend_mode": "PRO-TENDENCIA (80%)",
                    "fase_0": {"fase": "Alcista Fuerte", "atr_relativo": 1.21, "ema200_slope": 0.14},
                    "macro_cot": {"macro_bias": "ALCISTA", "cot_pctl_52w": 78.5, "cot_regime": "Alcista"},
                    "htf_structure": {
                        "bias": "ALCISTA",
                        "daily": {"last_bos": {"type": "BOS_ALCISTA", "level": 2640.0}},
                        "h4": {"trading_range": {"zone": "DISCOUNT", "position_pct": 35.2}},
                    },
                    "pools": {"pwh": 2700.0, "pwl": 2610.0, "pdh": 2675.0, "pdl": 2635.0, "arl_l": 2642.0, "arl_h": 2658.0},
                    "liquidity_node_filter": {"near_pool": True, "nearest_pool": 2642.0},
                    "sweeps": {"sweeps_bullish": [{"pool": "ARL_L", "level": 2642.0}], "sweeps_bearish": [], "htf_hierarchy_warning": None},
                    "tridente_h4": {"signal": "TRIDENTE_ALCISTA"},
                    "ltf": {
                        "poi": {"type": "OB_ALCISTA", "classification": "Extremo", "open_entry": 2645.0, "eq_50": 2643.5},
                        "inf": {"type": "INF_ALCISTA", "low": 2646.0, "high": 2651.0},
                        "reason": "Sweep ARL_L & BOS <confirmado>",
                    },
                    "trade_plan": {
                        "entry": 2645.0,
                        "entry_eq_50": 2643.5,
                        "stop_loss": 2639.0,
                        "tp1_irl_be": 2654.0,
                        "tp2_daily": 2675.0,
                        "tp3_weekly_erl": 2700.0,
                        "rr_tp2": 5.0,
                        "management": "TP1 + BE",
                    },
                }
            ],
            "warnings": [huge_warning],
        }
        chunks = session_alerts.format_telegram_messages(report, max_chars=4000)
        self.assertGreaterEqual(len(chunks), 2)
        for ch in chunks:
            self.assertLessEqual(len(ch), 4000)
        full_text = "\n".join(chunks)
        self.assertIn("&lt;confirmado&gt;", full_text)
        self.assertIn("&amp;", full_text)

        posted = []

        def post_handler(url, payload):
            posted.append((url, payload))
            return _DummyResponse(200, json_data={"ok": True, "result": {"message_id": len(posted)}})

        sess = _DummyHttpSession(post_handler=post_handler)
        res = session_alerts.send_telegram_messages(
            chunks, bot_token="12345:secret_tg_tok", chat_id="-100998877", session=sess
        )
        self.assertEqual(len(res), len(chunks))
        self.assertEqual(posted[0][1]["parse_mode"], "HTML")
        self.assertEqual(posted[0][1]["chat_id"], "-100998877")

        fail_sess = _DummyHttpSession(
            post_handler=lambda u, p: _DummyResponse(401, http_err_msg=f"401 Unauthorized for url {u}")
        )
        with self.assertRaises(RuntimeError) as err_ctx:
            session_alerts.send_telegram_messages(
                ["hola"], bot_token="12345:secret_tg_tok", chat_id="-100", session=fail_sess
            )
        self.assertNotIn("secret_tg_tok", str(err_ctx.exception))

    def test_telegram_error_description_and_getupdates_discovery(self):
        # 1. HTTP 400 con JSON description de Telegram se muestra sin exponer bot_token
        bad_sess = _DummyHttpSession(
            post_handler=lambda u, p: _DummyResponse(
                400,
                json_data={"ok": False, "error_code": 400, "description": "Bad Request: wrong chat format"},
            ),
            get_handler=lambda u, p: _DummyResponse(200, json_data={"ok": True, "result": []}),
        )
        with self.assertRaises(RuntimeError) as ctx_400:
            session_alerts.send_telegram_messages(
                ["test"], bot_token="8852461941:secret_abc", chat_id="-100111", session=bad_sess
            )
        self.assertIn("Bad Request: wrong chat format", str(ctx_400.exception))
        self.assertNotIn("secret_abc", str(ctx_400.exception))

        # 2. chat_id vacío o igual al ID propio del bot ("8852461941") descubre el chat real vía getUpdates
        for wrong_chat in ("", "8852461941"):
            posted_targets = []

            def get_updates(url, params):
                self.assertIn("/getUpdates", url)
                return _DummyResponse(
                    200,
                    json_data={
                        "ok": True,
                        "result": [
                            {"update_id": 1, "message": {"chat": {"id": 8852461941}, "text": "self"}},
                            {"update_id": 2, "message": {"chat": {"id": 555123456}, "text": "/start"}},
                        ],
                    },
                )

            def post_msg(url, payload):
                posted_targets.append(payload["chat_id"])
                return _DummyResponse(200, json_data={"ok": True, "result": {"message_id": 77}})

            sess = _DummyHttpSession(get_handler=get_updates, post_handler=post_msg)
            res = session_alerts.send_telegram_messages(
                ["Alerta OK"], bot_token="8852461941:secret_abc", chat_id=wrong_chat, session=sess
            )
            self.assertEqual(len(res), 1)
            self.assertEqual(posted_targets, ["555123456"])

    def test_e2e_run_session_pipeline_mocked(self):
        daily = _make_ohlcv_bars(datetime(2026, 1, 1, tzinfo=timezone.utc), 60, 1440, _linspace(2500.0, 2650.0, 60), spread=6.0)
        h4 = _make_ohlcv_bars(datetime(2026, 1, 15, tzinfo=timezone.utc), 130, 240, _linspace(2550.0, 2650.0, 130), spread=4.0)
        m5 = _make_ohlcv_bars(datetime(2026, 3, 1, tzinfo=timezone.utc), 60, 5, _linspace(2640.0, 2660.0, 60), spread=1.5)
        m15 = session_alerts.resample_ohlcv(m5, "15min")

        fixed_now = datetime(2026, 3, 10, 12, 30, tzinfo=timezone.utc)
        g8_mock_events = [
            {
                "country": "USD",
                "title": "Non-Farm Payrolls",
                "impact": "HIGH",
                "date": "2026-03-06T13:30:00+00:00",
                "actual": "140K",
                "forecast": "190K",
                "previous": "200K",
            },
            {
                "country": "USD",
                "title": "CPI m/m",
                "impact": "HIGH",
                "date": "2026-03-10T13:30:00+00:00",
                "actual": "",
                "forecast": "0.3%",
                "previous": "0.3%",
            },
        ]

        posted = []
        commands_synced = []

        def get_handler(url, params):
            if "faireconomy.media" in url:
                return _DummyResponse(200, json_data=g8_mock_events)
            return _DummyResponse(404)

        def post_handler(url, payload):
            if "setMyCommands" in url:
                commands_synced.append(payload)
                return _DummyResponse(200, json_data={"ok": True, "result": True})
            posted.append(payload)
            return _DummyResponse(200, json_data={"ok": True, "result": {"message_id": 99}})

        sess = _DummyHttpSession(get_handler=get_handler, post_handler=post_handler)

        with tempfile.TemporaryDirectory() as tmpdir:
            out_file = Path(tmpdir) / "session_alert_latest.json"
            with (
                patch.dict(
                    os.environ,
                    {
                        "FRED_API_KEY": "fred_demo",
                        "TWELVE_DATA_API_KEY": "td_demo",
                        "TELEGRAM_BOT_TOKEN": "111:tg_demo",
                        "TELEGRAM_CHAT_ID": "999888",
                        "PRICE_ALERTS_JSON": json.dumps(
                            [{"symbol": "XAUUSD", "condition": "MAYOR A", "price": 2650.0}]
                        ),
                    },
                ),
                patch.object(
                    session_alerts,
                    "fetch_macro_and_cot_context",
                    return_value=(
                        {"real_yield_10y": 1.88, "breakeven_10y": 2.31, "real_yield_z": -1.0, "fred_mode": "JSON API Oficial"},
                        {"XAUUSD": {"net": 210000, "percentile_52w": 81.0, "regime": "Alcista"}},
                    ),
                ),
                patch.object(
                    session_alerts,
                    "fetch_asset_multi_tf",
                    side_effect=lambda asset_key, td_client, warnings: {
                        "daily": daily,
                        "h4": h4,
                        "m15": m15,
                        "m5": m5,
                        "source": f"Mock ({asset_key})",
                    },
                ),
            ):
                report = session_alerts.run_session_pipeline(
                    session_name="NY",
                    watchlist=["XAUUSD", "USTECH100"],
                    enforce_window=False,
                    dry_run=False,
                    output_path=out_file,
                    now_utc=fixed_now,
                    http_session=sess,
                    mode="session",
                    risk_profile="Agresivo",
                    sync_commands=True,
                )
                self.assertEqual(report["status"], "OK")
                self.assertEqual(report["mode"], "session")
                self.assertEqual(report["risk_profile"], "Agresivo")
                self.assertTrue(out_file.exists())
                saved = json.loads(out_file.read_text(encoding="utf-8"))
                self.assertEqual(saved["session_context"]["session"], "NY")
                self.assertEqual(len(saved["assets"]), 2)
                self.assertEqual(saved["assets"][0]["fundamental"]["bias"], "ALCISTA")
                self.assertTrue(saved["assets"][0]["fundamental"]["imminent_risk_2h"])
                self.assertEqual(len(saved["assets"][0]["price_alerts"]["triggered"]), 1)
                self.assertTrue(saved["telegram_delivery"]["sent"])
                self.assertGreaterEqual(len(posted), 1)
                self.assertEqual(len(commands_synced), 1)

                # Verifica etiquetas HTML balanceadas y <= 4000 chars en todos los chunks enviados
                for msg_payload in posted:
                    txt = msg_payload["text"]
                    self.assertLessEqual(len(txt), 4000)
                    self.assertNotIn("IDEKFX", txt.upper())
                    for tag in ("b", "i", "code", "blockquote"):
                        self.assertEqual(txt.count(f"<{tag}>"), txt.count(f"</{tag}>"))

                # Test --mode weekly sin consumir fuentes OHLCV
                posted.clear()
                weekly = session_alerts.run_session_pipeline(
                    session_name="ASIA",
                    watchlist=["XAUUSD", "USTECH100"],
                    enforce_window=False,
                    dry_run=True,
                    output_path=out_file,
                    now_utc=fixed_now,
                    http_session=sess,
                    mode="weekly",
                )
                self.assertEqual(weekly["status"], "OK")
                self.assertEqual(weekly["mode"], "weekly")
                self.assertEqual(len(weekly["assets"]), 0)
                self.assertTrue(weekly["telegram_delivery"]["dry_run"])
                self.assertIn("TRIDENTE | OUTLOOK FUNDAMENTAL G8", weekly["telegram_messages_preview"][0])
                self.assertNotIn("IDEKFX", "\n".join(weekly["telegram_messages_preview"]).upper())

                # Test dry_run en sesión
                dry = session_alerts.run_session_pipeline(
                    session_name="LONDON",
                    watchlist=["XAUUSD"],
                    enforce_window=False,
                    dry_run=True,
                    output_path=out_file,
                    now_utc=fixed_now,
                    http_session=sess,
                )
                self.assertTrue(dry["telegram_delivery"]["dry_run"])
                self.assertFalse(dry["telegram_delivery"]["sent"])
                self.assertEqual(len(posted), 0)

                skipped = session_alerts.run_session_pipeline(
                    session_name="auto",
                    watchlist=["XAUUSD"],
                    enforce_window=True,
                    dry_run=False,
                    output_path=out_file,
                    now_utc=datetime(2026, 3, 10, 15, 0, tzinfo=timezone.utc),
                    http_session=sess,
                )
                self.assertEqual(skipped["status"], "SKIPPED_OUTSIDE_WINDOW")
                self.assertEqual(len(posted), 0)

    def test_workflow_yaml_contract(self):
        wf_path = REPO_DIR / ".github" / "workflows" / "session_alerts.yml"
        self.assertTrue(wf_path.exists())
        text = wf_path.read_text(encoding="utf-8")
        for required in (
            'cron: "17,47 22 * * 0"',
            'cron: "17,47 11 * * 1-5"',
            'cron: "7,27 23 * * 0-4"',
            'cron: "7,27 0 * * 1-5"',
            'cron: "7,27 7,8 * * 1-5"',
            'cron: "23,43 12,13 * * 1-5"',
            "--dedup-state-file",
            ".sent_schedule_state.json",
            "workflow_dispatch:",
            "mode:",
            "risk_profile:",
            "PRICE_ALERTS_JSON:",
            "environment: FRED_API_KEY",
            "TELEGRAM_BOT_TOKEN:",
            "TELEGRAM_CHAT_ID:",
            "TWELVE_DATA_API_KEY:",
            "FRED_API_KEY:",
        ):
            self.assertIn(required, text)

    def test_backup_schedule_windows_and_dedup_prevents_duplicates(self):
        # Backup slots invierno (EST / GMT)
        ok_asia_w, s1, _ = session_alerts.should_run_in_schedule_window(
            datetime(2026, 1, 14, 0, 27, tzinfo=timezone.utc)
        )
        self.assertTrue(ok_asia_w)
        self.assertEqual(s1, "ASIA")

        ok_lon_w, s2, _ = session_alerts.should_run_in_schedule_window(
            datetime(2026, 1, 14, 8, 27, tzinfo=timezone.utc)
        )
        self.assertTrue(ok_lon_w)
        self.assertEqual(s2, "LONDON")

        ok_ny_w, s3, _ = session_alerts.should_run_in_schedule_window(
            datetime(2026, 1, 14, 13, 43, tzinfo=timezone.utc)
        )
        self.assertTrue(ok_ny_w)
        self.assertEqual(s3, "NY")

        # Horas fuera de DST siguen bloqueadas
        self.assertFalse(
            session_alerts.should_run_in_schedule_window(
                datetime(2026, 1, 13, 23, 27, tzinfo=timezone.utc)
            )[0]
        )
        self.assertFalse(
            session_alerts.should_run_in_schedule_window(
                datetime(2026, 1, 14, 7, 27, tzinfo=timezone.utc)
            )[0]
        )
        self.assertFalse(
            session_alerts.should_run_in_schedule_window(
                datetime(2026, 1, 14, 12, 23, tzinfo=timezone.utc)
            )[0]
        )

        # Backup slots verano (EDT / BST)
        ok_asia_s, s4, _ = session_alerts.should_run_in_schedule_window(
            datetime(2026, 7, 14, 23, 27, tzinfo=timezone.utc)
        )
        self.assertTrue(ok_asia_s)
        self.assertEqual(s4, "ASIA")
        self.assertFalse(
            session_alerts.should_run_in_schedule_window(
                datetime(2026, 7, 15, 0, 27, tzinfo=timezone.utc)
            )[0]
        )

        ok_lon_s, s5, _ = session_alerts.should_run_in_schedule_window(
            datetime(2026, 7, 14, 7, 27, tzinfo=timezone.utc)
        )
        self.assertTrue(ok_lon_s)
        self.assertEqual(s5, "LONDON")

        ok_ny_s, s6, _ = session_alerts.should_run_in_schedule_window(
            datetime(2026, 7, 14, 12, 43, tzinfo=timezone.utc)
        )
        self.assertTrue(ok_ny_s)
        self.assertEqual(s6, "NY")

        # Deduplicación idempotente para cron session y weekly, pero no para manual (enforce_window=False)
        daily = _make_ohlcv_bars(
            datetime(2026, 1, 1, tzinfo=timezone.utc), 60, 1440, _linspace(2500.0, 2650.0, 60), spread=6.0
        )
        h4 = _make_ohlcv_bars(
            datetime(2026, 1, 15, tzinfo=timezone.utc), 130, 240, _linspace(2550.0, 2650.0, 130), spread=4.0
        )
        m5 = _make_ohlcv_bars(
            datetime(2026, 3, 1, tzinfo=timezone.utc), 60, 5, _linspace(2640.0, 2660.0, 60), spread=1.5
        )
        m15 = session_alerts.resample_ohlcv(m5, "15min")

        posted = []

        def get_handler(url, params):
            return _DummyResponse(200, json_data=[])

        def post_handler(url, payload):
            posted.append(payload)
            return _DummyResponse(200, json_data={"ok": True, "result": {"message_id": len(posted)}})

        sess = _DummyHttpSession(get_handler=get_handler, post_handler=post_handler)

        with tempfile.TemporaryDirectory() as tmpdir:
            out_file = Path(tmpdir) / "alert.json"
            state_file = Path(tmpdir) / "dedup_state.json"
            with (
                patch.dict(
                    os.environ,
                    {
                        "FRED_API_KEY": "fred_demo",
                        "TWELVE_DATA_API_KEY": "td_demo",
                        "TELEGRAM_BOT_TOKEN": "111:tg_demo",
                        "TELEGRAM_CHAT_ID": "999888",
                    },
                ),
                patch.object(
                    session_alerts,
                    "fetch_macro_and_cot_context",
                    return_value=(
                        {"real_yield_10y": 2.79, "breakeven_10y": 2.08, "real_yield_z": -0.7, "fred_mode": "JSON API Oficial"},
                        {"XAUUSD": {"net": 98851, "percentile_52w": 34.6, "regime": "Bajista"}},
                    ),
                ),
                patch.object(
                    session_alerts,
                    "fetch_asset_multi_tf",
                    side_effect=lambda asset_key, td_client, warnings: {
                        "daily": daily,
                        "h4": h4,
                        "m15": m15,
                        "m5": m5,
                        "source": f"Mock ({asset_key})",
                    },
                ),
            ):
                # Primer disparo Londres (08:07 UTC invierno = 08:07 GMT)
                r1 = session_alerts.run_session_pipeline(
                    session_name="auto",
                    watchlist=["XAUUSD"],
                    enforce_window=True,
                    dry_run=False,
                    output_path=out_file,
                    now_utc=datetime(2026, 1, 14, 8, 7, tzinfo=timezone.utc),
                    http_session=sess,
                    mode="session",
                    dedup_state_path=state_file,
                )
                self.assertEqual(r1["status"], "OK")
                cnt_after_r1 = len(posted)
                self.assertGreaterEqual(cnt_after_r1, 1)

                # Segundo disparo backup Londres mismo día (08:27 UTC) -> SKIPPED_ALREADY_SENT
                r2 = session_alerts.run_session_pipeline(
                    session_name="auto",
                    watchlist=["XAUUSD"],
                    enforce_window=True,
                    dry_run=False,
                    output_path=out_file,
                    now_utc=datetime(2026, 1, 14, 8, 27, tzinfo=timezone.utc),
                    http_session=sess,
                    mode="session",
                    dedup_state_path=state_file,
                )
                self.assertEqual(r2["status"], "SKIPPED_ALREADY_SENT")
                self.assertEqual(len(posted), cnt_after_r1)

                # Primer disparo Macro G8 matutino (11:17 UTC)
                w1 = session_alerts.run_session_pipeline(
                    session_name="ASIA",
                    watchlist=["XAUUSD"],
                    enforce_window=True,
                    dry_run=False,
                    output_path=out_file,
                    now_utc=datetime(2026, 1, 14, 11, 17, tzinfo=timezone.utc),
                    http_session=sess,
                    mode="weekly",
                    dedup_state_path=state_file,
                )
                self.assertEqual(w1["status"], "OK")
                cnt_after_w1 = len(posted)
                self.assertGreater(cnt_after_w1, cnt_after_r1)

                # Backup Macro G8 mismo día (11:47 UTC) -> SKIPPED_ALREADY_SENT
                w2 = session_alerts.run_session_pipeline(
                    session_name="ASIA",
                    watchlist=["XAUUSD"],
                    enforce_window=True,
                    dry_run=False,
                    output_path=out_file,
                    now_utc=datetime(2026, 1, 14, 11, 47, tzinfo=timezone.utc),
                    http_session=sess,
                    mode="weekly",
                    dedup_state_path=state_file,
                )
                self.assertEqual(w2["status"], "SKIPPED_ALREADY_SENT")
                self.assertEqual(len(posted), cnt_after_w1)

                # Disparo manual sin enforce_window sigue enviando libremente
                m1 = session_alerts.run_session_pipeline(
                    session_name="LONDON",
                    watchlist=["XAUUSD"],
                    enforce_window=False,
                    dry_run=False,
                    output_path=out_file,
                    now_utc=datetime(2026, 1, 14, 8, 30, tzinfo=timezone.utc),
                    http_session=sess,
                    mode="session",
                )
                self.assertEqual(m1["status"], "OK")
                self.assertGreater(len(posted), cnt_after_w1)


class TestFundamentalG8AndTridenteEnhancements(unittest.TestCase):
    def test_clean_and_parse_number_units_and_html(self):
        self.assertEqual(fundamental_g8.clean_and_parse_number("<span>+210K</span>"), (210_000.0, "+210K"))
        self.assertEqual(fundamental_g8.clean_and_parse_number("−1.5M"), (-1_500_000.0, "−1.5M"))
        self.assertEqual(fundamental_g8.clean_and_parse_number("2.4B"), (2_400_000_000.0, "2.4B"))
        self.assertEqual(fundamental_g8.clean_and_parse_number("1.2T"), (1_200_000_000_000.0, "1.2T"))
        self.assertEqual(fundamental_g8.clean_and_parse_number(None), (None, "---"))

    def test_evaluate_g8_events_inverse_upcoming_and_asset_mapping(self):
        now = datetime(2026, 3, 10, 12, 0, tzinfo=timezone.utc)
        raw_events = [
            # Inverso: Claims menor a Forecast => ALCISTA para USD
            {
                "country": "USD",
                "title": "Unemployment Claims",
                "impact": "HIGH",
                "date": "2026-03-09T12:30:00+00:00",
                "actual": "205K",
                "forecast": "220K",
                "previous": "218K",
            },
            # Normal: CPI mayor a Forecast => ALCISTA para USD
            {
                "country": "USD",
                "title": "Core CPI m/m",
                "impact": "HIGH",
                "date": "2026-03-10T10:00:00+00:00",
                "actual": "0.4%",
                "forecast": "0.3%",
                "previous": "0.3%",
            },
            # EUR peor a forecast => BAJISTA para EUR
            {
                "country": "EUR",
                "title": "German ZEW Economic Sentiment",
                "impact": "MEDIUM",
                "date": "2026-03-10T09:00:00+00:00",
                "actual": "10.0",
                "forecast": "15.0",
                "previous": "14.0",
            },
            # Evento LOW ignorado
            {
                "country": "USD",
                "title": "Minor Loan Auction",
                "impact": "LOW",
                "date": "2026-03-10T08:00:00+00:00",
                "actual": "1.0%",
                "forecast": "0.5%",
            },
            # Evento futuro HIGH dentro de 1.5h (inminente)
            {
                "country": "USD",
                "title": "FOMC Rate Decision",
                "impact": "HIGH",
                "date": "2026-03-10T13:30:00+00:00",
                "actual": "",
                "forecast": "4.25%",
                "previous": "4.50%",
            },
        ]
        g8 = fundamental_g8.evaluate_g8_events(raw_events, now_utc=now, upcoming_hours=24)
        self.assertEqual(g8["currencies"]["USD"]["bias"], "ALCISTA")
        self.assertEqual(g8["currencies"]["USD"]["net_score"], 2)
        self.assertEqual(g8["currencies"]["EUR"]["bias"], "BAJISTA")
        self.assertEqual(g8["currencies"]["EUR"]["net_score"], -1)
        self.assertEqual(g8["total_upcoming_high"], 1)

        # Mapeo por activo
        xau_fund = fundamental_g8.get_asset_fundamental_bias("XAUUSD", g8)
        self.assertEqual(xau_fund["bias"], "BAJISTA")
        self.assertTrue(xau_fund["imminent_risk_2h"])

        dxy_fund = fundamental_g8.get_asset_fundamental_bias("DXY", g8)
        self.assertEqual(dxy_fund["bias"], "ALCISTA")

        eur_fund = fundamental_g8.get_asset_fundamental_bias("EURUSD", g8)
        self.assertEqual(eur_fund["bias"], "BAJISTA")
        self.assertEqual(eur_fund["score_diff"], -3)

        chunks = fundamental_g8.format_weekly_fundamental_telegram(
            g8_report=g8,
            macro_context={"real_yield_10y": 2.01, "real_yield_z": 0.4, "breakeven_10y": 2.3},
            cot_map={"XAUUSD": {"net": 180000, "percentile_52w": 72.0, "regime": "Alcista"}},
            session_context={"caracas_time": "2026-03-10 08:00 VET"},
        )
        self.assertGreaterEqual(len(chunks), 1)
        for ch in chunks:
            self.assertLessEqual(len(ch), 4000)
            for tag in ("b", "i", "code", "blockquote"):
                self.assertEqual(ch.count(f"<{tag}>"), ch.count(f"</{tag}>"))

    def test_rsi_risk_profiles_confluence_and_price_alerts(self):
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        up_bars = _make_ohlcv_bars(start, 30, 240, _linspace(100.0, 145.0, 30), spread=1.0)
        rsi_up = smc_strategy.compute_rsi(up_bars, period=14)
        self.assertIsNotNone(rsi_up["value"])
        self.assertEqual(rsi_up["state"], "Sobrecompra")

        dn_bars = _make_ohlcv_bars(start, 30, 240, _linspace(145.0, 100.0, 30), spread=1.0)
        rsi_dn = smc_strategy.compute_rsi(dn_bars, period=14)
        self.assertEqual(rsi_dn["state"], "Sobreventa")

        pools = {"named_high_pools": {"pdh": 2700.0, "pwh": 2750.0}, "named_low_pools": {"pdl": 2620.0}}
        alerts = smc_strategy.evaluate_price_alerts(
            symbol="XAUUSD",
            current_price=2660.0,
            pools=pools,
            custom_alerts=[
                {"symbol": "XAUUSD", "condition": "MAYOR A", "price": 2650.0},
                {"symbol": "XAUUSD", "condition": "MENOR A", "price": 2600.0},
            ],
        )
        self.assertEqual(len(alerts["triggered"]), 1)
        self.assertEqual(len(alerts["watching"]), 1)
        self.assertEqual(alerts["next_resistance_pool"]["name"], "PDH")
        self.assertEqual(alerts["next_support_pool"]["name"], "PDL")

        self.assertEqual(smc_strategy.normalize_risk_profile("CONSERVADOR"), "Conservador")
        self.assertEqual(smc_strategy.normalize_risk_profile("agresivo"), "Agresivo")

        conf = smc_strategy.compute_confluence_score(
            direction="COMPRA",
            htf_bias="ALCISTA",
            fase_0={"trend_bias": "ALCISTA"},
            macro_cot={"macro_bias": "ALCISTA", "cot_bias": "ALCISTA"},
            fundamental_ctx={"bias": "ALCISTA", "imminent_risk_2h": False},
            sweeps={"dominant_sweep_direction": "ALCISTA", "htf_hierarchy_conflict": False},
            near_pool=True,
            tridente_h4={"signal": "TRIDENTE_ALCISTA"},
            ltf={"model": "DCE"},
            tr_zone="DISCOUNT",
        )
        self.assertEqual(conf["score"], 100)
        self.assertEqual(conf["stars"], "★★★★★")

    def test_fetch_twelvedata_daily_points_sorting_dedup_retry_and_redaction(self):
        class _Resp:
            def __init__(self, status_code: int, payload: dict):
                self.status_code = status_code
                self._payload = payload

            def raise_for_status(self):
                if self.status_code >= 400:
                    raise RuntimeError(f"HTTP {self.status_code}")

            def json(self):
                return self._payload

        class _RetrySession:
            def __init__(self):
                self.calls = 0

            def get(self, url, params=None, headers=None, timeout=20):
                self.calls += 1
                if self.calls == 1:
                    return _Resp(429, {"status": "error", "code": 429, "message": "rate limit"})
                return _Resp(
                    200,
                    {
                        "status": "ok",
                        "values": [
                            {"datetime": "2026-12-14", "close": "3670.10"},
                            {"datetime": "2026-12-13", "close": "3660.50"},
                            {"datetime": "2026-12-14", "close": "3673.56"},
                            {"datetime": "bad-date", "close": "100.0"},
                            {"datetime": "2026-12-12", "close": "-1.0"},
                        ],
                    },
                )

        sleeps = []
        sess = _RetrySession()
        pts = fetch_macro.fetch_twelvedata_daily_points(
            symbol="XAU/USD",
            outputsize=500,
            api_key="TD_SECRET_XYZ",
            session=sess,
            sleep_fn=sleeps.append,
        )
        self.assertEqual(sess.calls, 2)
        self.assertEqual(len(sleeps), 1)
        self.assertEqual(pts, [("2026-12-13", 3660.5), ("2026-12-14", 3673.56)])

        # Sin API key -> retorna vacío sin tocar red
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(fetch_macro.fetch_twelvedata_daily_points("XAU/USD", session=sess), [])

        # Error HTTP debe redactar apikey y secreto
        class _ErrSession:
            def get(self, url, params=None, headers=None, timeout=20):
                raise RuntimeError(
                    "GET https://api.twelvedata.com/time_series?apikey=TD_SECRET_XYZ failed"
                )

        with self.assertRaises(RuntimeError) as ctx:
            fetch_macro.fetch_twelvedata_daily_points(
                symbol="XAU/USD",
                api_key="TD_SECRET_XYZ",
                session=_ErrSession(),
                sleep_fn=sleeps.append,
            )
        msg = str(ctx.exception)
        self.assertNotIn("TD_SECRET_XYZ", msg)
        self.assertIn("[REDACTED]", msg)

    def test_static_github_pages_fallback_and_workflow_deployment(self):
        html_text = (REPO_DIR / "index.html").read_text(encoding="utf-8")
        self.assertIn("./macro_dashboard_data.json", html_text)
        self.assertIn("isStaticHost", html_text)

        wf_text = (REPO_DIR / ".github" / "workflows" / "session_alerts.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("contents: write", wf_text)
        self.assertIn("python fetch_macro.py", wf_text)
        self.assertIn("gh-pages", wf_text)

    def test_glassy_dashboard_v2_ui_contracts(self):
        html_text = (REPO_DIR / "index.html").read_text(encoding="utf-8")
        for marker in (
            "backdrop-filter",
            'role="tablist"',
            "data-theme",
            "./macro_dashboard_data.json",
            "./session_alert_latest.json",
            "isStaticHost",
            "Actualizar en Vivo",
            "Filtro Diario Pre-NY",
            "macro_terminal_fx_state_v1",
        ):
            self.assertIn(marker, html_text)
        self.assertNotIn("idekfx", html_text.lower())

    def test_cloudflare_worker_telegram_webhook_contracts(self):
        import json
        import session_alerts as session_alerts_mod

        wrangler_path = REPO_DIR / "cloudflare-worker" / "wrangler.jsonc"
        worker_js_path = REPO_DIR / "cloudflare-worker" / "src" / "index.js"
        worker_test_path = REPO_DIR / "cloudflare-worker" / "test" / "worker.test.mjs"

        self.assertTrue(wrangler_path.exists())
        self.assertTrue(worker_js_path.exists())
        self.assertTrue(worker_test_path.exists())

        wrangler_cfg = json.loads(wrangler_path.read_text(encoding="utf-8"))
        self.assertEqual(wrangler_cfg["name"], "tridente-telegram-bot")
        self.assertIn("nodejs_compat", wrangler_cfg["compatibility_flags"])
        self.assertTrue(wrangler_cfg["observability"]["enabled"])
        self.assertTrue(wrangler_cfg["observability"]["traces"]["enabled"])
        self.assertIn("*/10 * * * *", wrangler_cfg["triggers"]["crons"])

        worker_js = worker_js_path.read_text(encoding="utf-8")
        for marker in (
            "timingSafeEqual",
            "evaluateScheduledDispatch",
            "ensureTelegramWebhook",
            "/webhook",
            "/health",
            '"precios"',
            '"reporte"',
            '"macro"',
            '"ayuda"',
        ):
            self.assertIn(marker, worker_js)
        self.assertNotIn("idekfx", worker_js.lower())

        captured = {}

        class _CmdResp:
            status_code = 200
            text = '{"ok":true}'

        class _CmdSession:
            def post(self, url, json=None, timeout=None):
                captured["url"] = url
                captured["commands"] = (json or {}).get("commands", [])
                return _CmdResp()

        ok = session_alerts_mod.sync_telegram_bot_commands("123:DUMMY", session=_CmdSession())
        self.assertTrue(ok)
        cmd_names = [c["command"] for c in captured["commands"]]
        self.assertEqual(cmd_names, ["start", "reporte", "macro", "precios", "ayuda"])

    def test_g8_strength_correlations_and_best_pair_recommendation(self):
        from html.parser import HTMLParser

        class _HtmlTagChecker(HTMLParser):
            VOID_TAGS = {"br", "hr", "img"}

            def __init__(self):
                super().__init__()
                self.stack = []

            def handle_starttag(self, tag, attrs):
                if tag not in self.VOID_TAGS:
                    self.stack.append(tag)

            def handle_endtag(self, tag):
                if tag in self.VOID_TAGS:
                    return
                if not self.stack or self.stack[-1] != tag:
                    raise AssertionError(f"Tag HTML desbalanceado: esperado {self.stack[-1] if self.stack else None}, recibido </{tag}>")
                self.stack.pop()

        def _assert_balanced_html(text: str):
            parser = _HtmlTagChecker()
            parser.feed(text)
            parser.close()
            self.assertEqual(parser.stack, [], f"Tags HTML sin cerrar: {parser.stack}")

        # 1. Mock Yahoo Chart API v8 para fetch_g8_fx_market_closes sin red
        base_ts = int(datetime(2026, 11, 10, 0, 0, tzinfo=timezone.utc).timestamp())
        chart_ts = [base_ts + 86400 * i for i in range(25)]

        def _yahoo_chart_handler(url, params=None):
            close_val = [1.10 + 0.001 * i for i in range(25)]
            if "USDJPY=X" in url:
                close_val = [150.0 + 0.25 * i for i in range(25)]
            return _DummyResponse(
                200,
                json_data={
                    "chart": {
                        "result": [
                            {
                                "timestamp": chart_ts,
                                "indicators": {"quote": [{"close": close_val}]},
                            }
                        ]
                    }
                },
            )

        yahoo_sess = _DummyHttpSession(get_handler=_yahoo_chart_handler)
        fetched_closes, fx_warnings = fundamental_g8.fetch_g8_fx_market_closes(session=yahoo_sess)
        self.assertEqual(set(fetched_closes.keys()), set(fundamental_g8.G8_FX_YAHOO_PAIRS.keys()))
        self.assertEqual(fx_warnings, [])
        self.assertEqual(len(fetched_closes["EURUSD"]), 25)

        # 2. Serie determinista de 25 dias: GBP sube fuerte, JPY cae fuerte (USDJPY sube),
        #    AUD y NZD oscilan fuertemente correlacionados positivamente; EUR/CAD/CHF casi planos.
        dates = [(datetime(2026, 11, 10, tzinfo=timezone.utc) + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(25)]
        closes = {
            "EURUSD": [(dates[0], 1.1000)],
            "GBPUSD": [(dates[0], 1.2500)],
            "AUDUSD": [(dates[0], 0.6600)],
            "NZDUSD": [(dates[0], 0.6000)],
            "USDJPY": [(dates[0], 150.00)],
            "USDCAD": [(dates[0], 1.3800)],
            "USDCHF": [(dates[0], 0.8800)],
        }
        for i in range(1, 25):
            d_step = 0.003 + (0.006 if i % 3 == 0 else 0.0) + (0.004 if i % 4 == 0 else 0.0)
            if i == 24:
                d_step = 0.013
            osc = 0.0045 if i % 2 == 0 else -0.0042

            closes["EURUSD"].append((dates[i], round(closes["EURUSD"][-1][1] * (1.0 + (0.0001 if i % 2 == 0 else -0.0001)), 6)))
            closes["GBPUSD"].append((dates[i], round(closes["GBPUSD"][-1][1] * (1.0 + d_step), 6)))
            closes["AUDUSD"].append((dates[i], round(closes["AUDUSD"][-1][1] * (1.0 + osc), 6)))
            closes["NZDUSD"].append((dates[i], round(closes["NZDUSD"][-1][1] * (1.0 + 0.92 * osc), 6)))
            closes["USDJPY"].append((dates[i], round(closes["USDJPY"][-1][1] * (1.0 + 1.15 * d_step), 6)))
            closes["USDCAD"].append((dates[i], round(closes["USDCAD"][-1][1] * (1.0 + (0.00015 if i % 2 == 0 else -0.00012)), 6)))
            closes["USDCHF"].append((dates[i], round(closes["USDCHF"][-1][1] * (1.0 + (-0.0001 if i % 2 == 0 else 0.00012)), 6)))

        base_g8 = {
            "as_of_utc": "2026-12-15T12:00:00Z",
            "total_released": 0,
            "sources_ok": 1,
            "warnings": [],
            "currencies": {
                cur: {
                    "net_score": 0,
                    "bias": "NEUTRAL",
                    "emoji": "⚪",
                    "bullish_hits": 0,
                    "bearish_hits": 0,
                    "neutral_hits": 0,
                }
                for cur in fundamental_g8.G8_CURRENCIES
            },
            "ranking": list(fundamental_g8.G8_CURRENCIES),
            "upcoming_high_impact": [],
            "recent_surprises": [],
        }

        enriched = fundamental_g8.enrich_g8_report_with_market_strength(base_g8, closes)
        self.assertTrue(enriched["fx_market_available"])
        self.assertEqual(set(enriched["currencies"].keys()), set(fundamental_g8.G8_CURRENCIES))

        for cur in fundamental_g8.G8_CURRENCIES:
            row = enriched["currencies"][cur]
            self.assertIn("strength_1d_pct", row)
            self.assertIn("strength_5d_pct", row)
            self.assertIn("strength_power_pct", row)
            self.assertGreaterEqual(row["strength_power_pct"], 0.0)
            self.assertLessEqual(row["strength_power_pct"], 100.0)

        self.assertGreater(enriched["currencies"]["GBP"]["strength_1d_pct"], 0.0)
        self.assertLess(enriched["currencies"]["JPY"]["strength_1d_pct"], 0.0)

        corrs = enriched["correlations"]
        self.assertEqual(corrs["window_days"], 20)
        self.assertEqual(set(corrs["matrix"].keys()), set(fundamental_g8.G8_CURRENCIES))
        for c1 in fundamental_g8.G8_CURRENCIES:
            self.assertAlmostEqual(corrs["matrix"][c1][c1], 100.0, places=1)
            for c2 in fundamental_g8.G8_CURRENCIES:
                val = corrs["matrix"][c1][c2]
                self.assertGreaterEqual(val, -100.0)
                self.assertLessEqual(val, 100.0)
                self.assertAlmostEqual(val, corrs["matrix"][c2][c1], places=1)

        self.assertGreater(len(corrs["strongest_negative"]), 0)
        self.assertGreater(len(corrs["strongest_positive"]), 0)
        self.assertLess(corrs["matrix"]["GBP"]["JPY"], -50.0)
        self.assertGreater(corrs["matrix"]["AUD"]["NZD"], 70.0)

        recs = enriched["pair_recommendations"]
        self.assertEqual(recs["total_evaluated"], 28)
        self.assertLessEqual(len(recs["top_pairs"]), 5)
        self.assertEqual(recs["best_pair"]["pair"], "GBPJPY")
        self.assertEqual(recs["best_pair"]["action"], "COMPRA")
        self.assertIsNotNone(recs["best_buy"])
        self.assertEqual(recs["best_buy"]["action"], "COMPRA")
        self.assertIsNotNone(recs["best_sell"])
        self.assertEqual(recs["best_sell"]["action"], "VENTA")

        # Penalizacion por noticia HIGH inminente (<2h) sobre GBP reduce la confianza de GBPJPY
        base_g8_news = json.loads(json.dumps(base_g8))
        base_g8_news["upcoming_high_impact"] = [
            {"country": "GBP", "title": "UK CPI y/y", "hours_away": 0.8, "impact": "HIGH"}
        ]
        enriched_news = fundamental_g8.enrich_g8_report_with_market_strength(base_g8_news, closes)
        gbpjpy_clean = next(p for p in recs["top_pairs"] if p["pair"] == "GBPJPY")
        gbpjpy_news = next(p for p in enriched_news["pair_recommendations"]["top_pairs"] if p["pair"] == "GBPJPY")
        self.assertTrue(gbpjpy_news["imminent_news_risk"])
        self.assertLess(gbpjpy_news["confidence_pct"], gbpjpy_clean["confidence_pct"])

        # Inversion COT CME para USDJPY (097741 cotiza JPY/USD inverso al spot USD/JPY)
        closes_usdjpy = {
            "EURUSD": [(dates[0], 1.1000)],
            "GBPUSD": [(dates[0], 1.2500)],
            "AUDUSD": [(dates[0], 0.6600)],
            "NZDUSD": [(dates[0], 0.6000)],
            "USDJPY": [(dates[0], 150.00)],
            "USDCAD": [(dates[0], 1.3800)],
            "USDCHF": [(dates[0], 0.8800)],
        }
        for i in range(1, 25):
            d_step = 0.002 + (0.0025 if i % 3 == 0 else 0.0) + (0.0015 if i % 4 == 0 else 0.0)
            if i == 24:
                d_step = 0.0045
            for p in ("EURUSD", "GBPUSD", "AUDUSD", "NZDUSD"):
                closes_usdjpy[p].append((dates[i], round(closes_usdjpy[p][-1][1] * (1.0 - 0.55 * d_step), 6)))
            for p in ("USDCAD", "USDCHF"):
                closes_usdjpy[p].append((dates[i], round(closes_usdjpy[p][-1][1] * (1.0 + 0.55 * d_step), 6)))
            closes_usdjpy["USDJPY"].append((dates[i], round(closes_usdjpy["USDJPY"][-1][1] * (1.0 + 1.5 * d_step), 6)))

        res_no_cot = fundamental_g8.compute_g8_strength_and_correlations(closes_usdjpy, cot_map=None)
        res_jpy_long_cot = fundamental_g8.compute_g8_strength_and_correlations(
            closes_usdjpy,
            cot_map={"USDJPY": {"percentile_52w": 90.0, "inverse_to_spot": True}},
        )
        res_jpy_short_cot = fundamental_g8.compute_g8_strength_and_correlations(
            closes_usdjpy,
            cot_map={"USDJPY": {"percentile_52w": 10.0, "inverse_to_spot": True}},
        )
        px_no = next(p for p in res_no_cot["pair_recommendations"]["top_pairs"] if p["pair"] == "USDJPY")
        px_long = next(p for p in res_jpy_long_cot["pair_recommendations"]["top_pairs"] if p["pair"] == "USDJPY")
        px_short = next(p for p in res_jpy_short_cot["pair_recommendations"]["top_pairs"] if p["pair"] == "USDJPY")
        self.assertEqual(px_no["action"], "COMPRA")
        self.assertLess(px_long["confidence_pct"], px_no["confidence_pct"])
        self.assertGreater(px_short["confidence_pct"], px_no["confidence_pct"])

        # 3. Formateo Telegram sesion y semanal con HTML valido y <= 4000 chars
        weekly_chunks = fundamental_g8.format_weekly_fundamental_telegram(enriched, max_chars=4000)
        self.assertGreaterEqual(len(weekly_chunks), 1)
        for ch in weekly_chunks:
            self.assertLessEqual(len(ch), 4000)
            _assert_balanced_html(ch)
        weekly_joined = "\n".join(weekly_chunks)
        for token in ("Correlaciones de Divisas G8", "Mejor Par del Día", "GBPJPY", "COMPRA", "%"):
            self.assertIn(token, weekly_joined)

        sess_report = {
            "session_context": {
                "session": "LONDRES",
                "session_label": "Apertura Londres",
                "ny_time": "2026-12-15 03:00 EST",
                "london_time": "2026-12-15 08:00 GMT",
                "caracas_time": "2026-12-15 04:00 VET",
            },
            "macro_context": {
                "fred_mode": "JSON API Oficial",
                "real_yield_10y": 1.95,
                "real_yield_z": -0.5,
                "breakeven_10y": 2.30,
            },
            "g8_report": enriched,
            "assets": [],
            "warnings": [],
        }
        sess_chunks = session_alerts.format_telegram_messages(sess_report, max_chars=4000)
        self.assertGreaterEqual(len(sess_chunks), 1)
        for ch in sess_chunks:
            self.assertLessEqual(len(ch), 4000)
            _assert_balanced_html(ch)
        sess_joined = "\n".join(sess_chunks)
        for token in ("Semáforo Fundamental G8", "Correlación Divisas G8", "Mejor Par del Día", "GBPJPY", "COMPRA"):
            self.assertIn(token, sess_joined)

        # 4. Contrato UI en Glassy Dashboard V2 (index.html)
        html_text = (REPO_DIR / "index.html").read_text(encoding="utf-8")
        for ui_marker in ("g8Panel", "g8BestPairBox", "g8StrengthGrid", "g8CorrelationsBox", "renderG8Matrix"):
            self.assertIn(ui_marker, html_text)


if __name__ == "__main__":
    unittest.main()


