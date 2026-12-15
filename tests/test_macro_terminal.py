import asyncio
import json
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

REPO_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_DIR))

import fetch_macro  # noqa: E402
import server  # noqa: E402


async def _asgi_request(app, method: str, path: str) -> tuple[int, dict[str, str], bytes]:
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": [(b"host", b"testserver")],
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    }
    status_code = 500
    headers: dict[str, str] = {}
    body_chunks: list[bytes] = []
    request_sent = False
    response_done = asyncio.Event()

    async def receive():
        nonlocal request_sent
        if not request_sent:
            request_sent = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await response_done.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        nonlocal status_code, headers
        if message["type"] == "http.response.start":
            status_code = message["status"]
            headers = {
                k.decode("latin1").lower(): v.decode("latin1")
                for k, v in message.get("headers", [])
            }
        elif message["type"] == "http.response.body":
            body_chunks.append(message.get("body", b""))
            if not message.get("more_body", False):
                response_done.set()

    await app(scope, receive, send)
    return status_code, headers, b"".join(body_chunks)


class TestFetchMacroPure(unittest.TestCase):
    def test_contracts_configuration(self):
        expected = {
            "XAUUSD": ("088691", "72hh-3qpy", False),
            "USTECH100": ("209742", "gpe5-46if", False),
            "DXY": ("098662", "gpe5-46if", False),
            "EURUSD": ("099741", "gpe5-46if", False),
            "USDJPY": ("097741", "gpe5-46if", True),
        }
        self.assertEqual(fetch_macro.ASSETS_ORDER, list(expected.keys()))
        for key, (code, dataset, inv) in expected.items():
            cfg = fetch_macro.CFTC_CONTRACTS[key]
            self.assertEqual(cfg["code"], code)
            self.assertEqual(cfg["primary_dataset"], dataset)
            self.assertEqual(cfg["inverse_to_spot"], inv)
            self.assertEqual(cfg["fallback_dataset"], "6dca-aqww")

    def test_resolve_preferred_ticker_fallbacks(self):
        # XAUUSD=X available with >=30 rows -> prefers spot XAUUSD=X
        self.assertEqual(
            fetch_macro.resolve_preferred_ticker(
                {"XAUUSD=X": 250, "GC=F": 260}, ["XAUUSD=X", "GC=F"], min_rows=30
            ),
            "XAUUSD=X",
        )
        # XAUUSD=X missing/sparse -> falls back to GC=F
        self.assertEqual(
            fetch_macro.resolve_preferred_ticker(
                {"XAUUSD=X": 0, "GC=F": 260}, ["XAUUSD=X", "GC=F"], min_rows=30
            ),
            "GC=F",
        )
        # USTECH100 prefers NQ=F, falls back to ^NDX
        self.assertEqual(
            fetch_macro.resolve_preferred_ticker(
                {"NQ=F": 250, "^NDX": 250}, ["NQ=F", "^NDX"], min_rows=30
            ),
            "NQ=F",
        )
        self.assertEqual(
            fetch_macro.resolve_preferred_ticker(
                {"NQ=F": 2, "^NDX": 250}, ["NQ=F", "^NDX"], min_rows=30
            ),
            "^NDX",
        )

    def test_parse_disaggregated_tff_and_legacy_rows(self):
        # 1) Disaggregated XAUUSD (72hh-3qpy) with duplicate date deduplication
        xau_rows = [
            {
                "report_date_as_yyyy_mm_dd": "2026-12-08T00:00:00.000",
                "m_money_positions_long_all": "250000",
                "m_money_positions_short_all": "50000",
                "prod_merc_positions_long": "40000",
                "prod_merc_positions_short": "220000",
                "open_interest_all": "500000",
                "market_and_exchange_names": "GOLD - COMMODITY EXCHANGE INC.",
            },
            {
                # Duplicate date with smaller OI should be ignored
                "report_date_as_yyyy_mm_dd": "2026-12-08T00:00:00.000",
                "m_money_positions_long_all": "100",
                "m_money_positions_short_all": "50",
                "open_interest_all": "500",
            },
            {
                "report_date_as_yyyy_mm_dd": "2026-12-01T00:00:00.000",
                "m_money_positions_long_all": "240000",
                "m_money_positions_short_all": "60000",
                "open_interest_all": "480000",
            },
        ]
        parsed_xau = fetch_macro.parse_cftc_rows(
            xau_rows, fetch_macro.CFTC_CONTRACTS["XAUUSD"], "72hh-3qpy"
        )
        self.assertEqual(len(parsed_xau), 2)
        self.assertEqual(parsed_xau[0]["date"], "2026-12-01")
        self.assertEqual(parsed_xau[1]["date"], "2026-12-08")
        self.assertEqual(parsed_xau[1]["net"], 200000)
        self.assertEqual(parsed_xau[1]["secondary_net"], -180000)
        self.assertEqual(parsed_xau[1]["net_pct_oi"], 40.0)

        # 2) TFF USTECH100 (gpe5-46if) both non-_all and _all variants
        tff_rows = [
            {
                "report_date_as_yyyy_mm_dd": "2026-12-08",
                "lev_money_positions_long": "85000",
                "lev_money_positions_short": "55000",
                "asset_mgr_positions_long": "110000",
                "asset_mgr_positions_short": "45000",
                "open_interest_all": "250000",
            },
            {
                "report_date_as_yyyy_mm_dd": "2026-12-01",
                "lev_money_positions_long_all": "80000",
                "lev_money_positions_short_all": "60000",
                "asset_mgr_positions_long_all": "105000",
                "asset_mgr_positions_short_all": "45000",
                "open_interest_all": "240000",
            },
        ]
        parsed_nq = fetch_macro.parse_cftc_rows(
            tff_rows, fetch_macro.CFTC_CONTRACTS["USTECH100"], "gpe5-46if"
        )
        self.assertEqual([r["net"] for r in parsed_nq], [20000, 30000])
        self.assertEqual(parsed_nq[1]["secondary_net"], 65000)

        # 3) Legacy fallback (6dca-aqww)
        legacy_rows = [
            {
                "report_date_as_yyyy_mm_dd": "2026-12-08",
                "noncomm_positions_long_all": "70000",
                "noncomm_positions_short_all": "20000",
                "comm_positions_long_all": "30000",
                "comm_positions_short_all": "80000",
                "open_interest_all": "200000",
            }
        ]
        parsed_jpy = fetch_macro.parse_cftc_rows(
            legacy_rows, fetch_macro.CFTC_CONTRACTS["USDJPY"], "6dca-aqww"
        )
        self.assertEqual(parsed_jpy[0]["net"], 50000)
        self.assertEqual(parsed_jpy[0]["secondary_net"], -50000)
        self.assertEqual(parsed_jpy[0]["net_pct_oi"], 25.0)

    def test_compute_cot_metrics_52w_percentile_and_gap(self):
        start = date(2025, 10, 7)
        records = []
        for i in range(60):
            # Insert a >14 day holiday/reporting gap at week 30
            day_shift = i * 7 + (21 if i >= 30 else 0)
            d = (start + timedelta(days=day_shift)).strftime("%Y-%m-%d")
            net = 1000 + i * 100
            records.append(
                {
                    "date": d,
                    "long": 20000 + net,
                    "short": 20000,
                    "net": net,
                    "secondary_net": -net,
                    "open_interest": 100000,
                    "net_pct_oi": round(net / 1000.0, 2),
                    "market_name": "TEST CONTRACT",
                }
            )

        res = fetch_macro.compute_cot_metrics(
            records,
            asset_key="DXY",
            cfg=fetch_macro.CFTC_CONTRACTS["DXY"],
            dataset_used="gpe5-46if",
            window=52,
        )
        self.assertEqual(len(res["weekly"]), 52)
        self.assertEqual(res["summary"]["weeks_available"], 60)
        self.assertEqual(res["summary"]["percentile_52w"], 100.0)
        self.assertEqual(res["summary"]["cot_index_52w"], 100.0)
        self.assertEqual(res["summary"]["regime"], "EXTREME_LONG")
        self.assertEqual(res["summary"]["wow_change"], 100)

        # Verify gap week (index 30 in full records) has wow_change=None
        gap_date = records[30]["date"]
        gap_item = next(x for x in res["weekly"] if x["date"] == gap_date)
        self.assertIsNone(gap_item["wow_change"])

    def test_divergence_and_alerts_and_json_sanitization(self):
        # Inverse asset: DFII10 drops (-1.5) and XAUUSD drops (-1.0) -> bullish +2.5
        self.assertAlmostEqual(fetch_macro.compute_asset_divergence("XAUUSD", -1.0, -1.5), 2.5)
        # Direct asset: DFII10 rises (+1.5) and DXY drops (-0.5) -> bullish +2.0
        self.assertAlmostEqual(fetch_macro.compute_asset_divergence("DXY", -0.5, 1.5), 2.0)

        dirty = {
            "nan_val": float("nan"),
            "inf_val": float("inf"),
            "nested": [1, float("-inf"), {"ok": 3.5}],
        }
        clean = fetch_macro.sanitize_for_json(dirty)
        self.assertIsNone(clean["nan_val"])
        self.assertIsNone(clean["inf_val"])
        self.assertIsNone(clean["nested"][1])
        self.assertEqual(clean["nested"][2]["ok"], 3.5)

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out.json"
            fetch_macro.atomic_write_json(out, dirty)
            loaded = json.loads(out.read_text(encoding="utf-8"))
            self.assertIsNone(loaded["nan_val"])

    def test_sample_seed_payload_integrity(self):
        sample_path = REPO_DIR / "sample_macro_data.json"
        self.assertTrue(sample_path.exists())
        payload = json.loads(sample_path.read_text(encoding="utf-8"))
        self.assertEqual(payload["data_mode"], "sample")
        self.assertEqual(len(payload["series"]), 252)
        self.assertIn("xauusd", payload["kpis"])
        self.assertIn("ustech100", payload["kpis"])
        self.assertEqual(payload["cot"]["assets_order"], fetch_macro.ASSETS_ORDER)
        for asset in fetch_macro.ASSETS_ORDER:
            self.assertIn(asset, payload["cot"]["summary"])
            self.assertEqual(len(payload["cot"]["weekly"][asset]), 52)
            self.assertIsNotNone(payload["cot"]["summary"][asset]["percentile_52w"])


class TestFastAPIServer(unittest.TestCase):
    def test_static_and_read_endpoints(self):
        st, _, raw_home = asyncio.run(_asgi_request(server.app, "GET", "/"))
        self.assertEqual(st, 200)
        html = raw_home.decode("utf-8")
        self.assertIn("Actualizar en Vivo", html)
        self.assertIn("Filtro Diario Pre-NY", html)

        st, _, raw_health = asyncio.run(_asgi_request(server.app, "GET", "/api/health"))
        self.assertEqual(st, 200)
        health = json.loads(raw_health.decode("utf-8"))
        self.assertEqual(health["status"], "ok")
        self.assertEqual(health["assets"], fetch_macro.ASSETS_ORDER)

        st, hdrs, raw_data = asyncio.run(_asgi_request(server.app, "GET", "/api/data"))
        self.assertEqual(st, 200)
        self.assertIn("x-data-source", hdrs)
        data = json.loads(raw_data.decode("utf-8"))
        self.assertEqual(len(data["series"]), 252)

        st, _, _ = asyncio.run(_asgi_request(server.app, "GET", "/macro_dashboard_data.json"))
        self.assertEqual(st, 200)

        st, _, raw_cot = asyncio.run(_asgi_request(server.app, "GET", "/api/cot"))
        self.assertEqual(st, 200)
        cot = json.loads(raw_cot.decode("utf-8"))["cot"]
        for asset in fetch_macro.ASSETS_ORDER:
            self.assertIn(asset, cot["summary"])

    def test_refresh_endpoint_success_error_and_conflict(self):
        sample_payload = json.loads((REPO_DIR / "sample_macro_data.json").read_text(encoding="utf-8"))
        sample_payload["data_mode"] = "live"
        sample_payload["updated_at"] = "2026-12-14 12:00:00"
        sample_payload["warnings"] = []

        with tempfile.TemporaryDirectory() as tmp:
            tmp_live = Path(tmp) / "macro_dashboard_data.json"

            def fake_build(output_path=tmp_live):
                fetch_macro.atomic_write_json(output_path, sample_payload)
                return sample_payload

            with patch.object(server, "LIVE_DATA_FILE", tmp_live), patch.object(
                fetch_macro, "build_dashboard_payload", side_effect=fake_build
            ):
                st_ok, _, raw_ok = asyncio.run(_asgi_request(server.app, "POST", "/api/refresh"))
                self.assertEqual(st_ok, 200)
                body = json.loads(raw_ok.decode("utf-8"))
                self.assertEqual(body["status"], "ok")
                self.assertEqual(body["refreshed_at"], "2026-12-14 12:00:00")
                self.assertTrue(tmp_live.exists())

            # Error path returns 503 safely with has_fallback=True
            with patch.object(server, "LIVE_DATA_FILE", tmp_live), patch.object(
                fetch_macro, "build_dashboard_payload", side_effect=RuntimeError("Network timeout")
            ):
                st_err, _, raw_err = asyncio.run(_asgi_request(server.app, "POST", "/api/refresh"))
                self.assertEqual(st_err, 503)
                err_body = json.loads(raw_err.decode("utf-8"))
                self.assertEqual(err_body["status"], "error")
                self.assertTrue(err_body["has_fallback"])

        # Lock held path returns 409 Conflict
        async def _check_locked():
            await server.refresh_lock.acquire()
            try:
                st_busy, _, raw_busy = await _asgi_request(server.app, "POST", "/api/refresh")
                self.assertEqual(st_busy, 409)
                busy_body = json.loads(raw_busy.decode("utf-8"))
                self.assertEqual(busy_body["status"], "busy")
            finally:
                server.refresh_lock.release()

        asyncio.run(_check_locked())


if __name__ == "__main__":
    unittest.main()
