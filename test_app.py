"""HTTP tests against a disposable, synthetic portfolio database."""

import csv
import io
import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from app import make_server

SAMPLE = (Path(__file__).parent / "examples" / "moomoo-sample.csv").read_text(encoding="utf-8")
PORTFOLIO = "/api/imported-portfolio"


class LocalAppTests(unittest.TestCase):
    def setUp(self):
        self.workspace = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.workspace.name) / "new-portfolio"
        self.start()
        self.addCleanup(self.workspace.cleanup)
        self.addCleanup(self.stop)

    def start(self):
        self.server = make_server(0, self.data_dir)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.worker = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .02})
        self.worker.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.worker.join()

    def request(self, path, method="GET", body=None):
        req = Request(
            self.url + path,
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Content-Type": "application/json"} if body is not None else {},
        )
        try:
            with urlopen(req, timeout=3) as response:
                return response.status, json.load(response)
        except HTTPError as err:
            return err.code, json.load(err)

    def example(self):
        code, wishlist = self.request("/api/allocation/wishlist", "POST", {"ticker": "EXAMPLE-A"})
        self.assertEqual(code, 200)
        return wishlist["tickers"][0]

    def test_start_empty_and_serve_local_assets(self):
        for path in ("/", "/notes", "/tickers", "/thesis/DEMO-A", "/thesis/template",
                     "/setup", "/prompt", "/pulse", "/static/style.css", "/static/import.js"):
            with urlopen(self.url + path, timeout=5) as response:
                self.assertEqual(response.status, 200)
                self.assertTrue(response.read())
        for path in ("/plays", "/data/z-stock.sqlite3"):
            with self.assertRaises(HTTPError) as problem:
                urlopen(self.url + path, timeout=3)
            self.assertEqual(problem.exception.code, 404)
        self.assertEqual(self.request("/api/allocation/prompt-watchlist")[1]["tickers"], [])

    def test_local_plan_deposits_and_import_are_independent(self):
        prefix = "/api/allocation/"
        self.assertEqual(self.request(prefix+"targets")[1]["targets"], {})
        targets = {"PLAN": {"pct": 25, "track": True}}
        self.assertEqual(self.request(prefix+"targets", "POST", {"targets": targets})[1]["targets"], targets)
        self.assertEqual(self.request(prefix+"deposits", "POST", {
            "date": "2026-01-01", "amount_myr": 123.45})[0], 200)
        self.assertEqual(self.commit(SAMPLE, 0)[0], 200)
        self.stop()
        self.start()
        self.assertEqual(self.request(prefix+"targets")[1]["targets"], targets)
        self.assertEqual(self.request(prefix+"deposits")[1]["total_myr"], 123.45)

    def test_public_feeds_opt_in_and_offline_board(self):
        from unittest.mock import patch
        with patch("market_pulse._http.get") as external:
            self.assertEqual(self.request("/api/pulse/board", "POST", {"add": "DEMO"})[0], 200)
            self.assertIn({"item": "DEMO", "ok": False}, self.request("/api/pulse")[1]["board"])
            for path in ("risk", "sectors", "valuation", "econ", "earnings", "fed", "sentiment"):
                self.assertEqual(self.request("/api/pulse/"+path)[0], 503)
            external.assert_not_called()
        with patch("market_pulse.snapshot", return_value={"vix": {"price": 12}}) as feed:
            with urlopen(self.url+"/setup", data=b"feeds=on", timeout=3) as response:
                self.assertEqual(response.status, 200)
            self.stop()
            self.start()
            self.assertEqual(self.request("/api/pulse")[1]["vix"]["price"], 12)
            feed.assert_called_once()
            with urlopen(self.url+"/setup", data=b"", timeout=3) as response:
                self.assertEqual(response.status, 200)
            self.assertNotIn("vix", self.request("/api/pulse")[1])

    def test_prompt_includes_symbols_only(self):
        self.example()
        self.assertEqual(self.commit(SAMPLE, 0)[0], 200)
        with urlopen(self.url+"/prompt", timeout=3) as response:
            page = response.read()
        for symbol in (b"DEMO-A", b"EXAMPLE-A"):
            self.assertIn(symbol, page)
        self.assertNotIn(b"1512.5", page)

    def preview(self, source):
        code, data = self.request(PORTFOLIO + "/preview", "POST", {"csv": source})
        self.assertEqual(code, 200)
        return data

    def commit(self, source, revision):
        return self.request(PORTFOLIO + "/commit", "POST", {"csv": source, "expected_revision": revision})

    def test_preview_and_confirm_import_keep_watchlist_separate(self):
        manual = self.example()
        initial = self.request(PORTFOLIO)[1]
        self.assertEqual(initial, {"revision": 0, "imported_at": None, "positions": [], "totals": []})
        pending = self.preview("\ufeff" + SAMPLE)
        report = pending["positions"][0]
        self.assertEqual(report, {
            "symbol": "DEMO-A", "name": "Demo Atlas, Inc.", "currency": "USD",
            "quantity": "12.5", "average_cost": "100.5", "current_price": "121",
            "market_value": "1512.5", "weight_pct": "42.5",
        })
        self.assertEqual(pending["errors"], [])
        self.assertEqual(len(pending["changes"]["added"]), 3)
        self.assertEqual(self.request(PORTFOLIO)[1], initial)
        code, imported = self.commit(SAMPLE, pending["revision"])
        self.assertEqual(code, 200)
        self.assertEqual(imported["revision"], 1)
        self.assertIsNotNone(imported["imported_at"])
        self.assertEqual(imported["totals"], [
            {"currency": "MYR", "market_value": "3200"},
            {"currency": "USD", "market_value": "2387.5"},
        ])
        self.assertNotIn(manual["ticker"], [position["symbol"] for position in imported["positions"]])
        self.assertEqual(self.request("/api/allocation/wishlist")[1]["tickers"], [manual])
        self.assertEqual(self.commit(SAMPLE, 1), (200, imported))

    def test_refresh_reports_diff_preserves_notes_and_persists(self):
        first = self.example()
        note = {"title": "Review", "body": "Synthetic research note"}
        code, saved = self.request("/api/thesis/DEMO-A", "POST", {"thesis": {"notes": [note]}})
        self.assertEqual(code, 200)
        self.assertEqual(self.commit(SAMPLE, 0)[0], 200)
        refresh = (
            "Currency,Market Value,Symbol,Quantity,% of Portfolio,Name\r\n"
            'USD,"1,562.50",DEMO-A,12.5,70%,"Demo Atlas, Inc."\r\n'
            "EUR,670,DEMO-C,6.7,30%,Demo Union\r\n"
            "USD,,DEMO-B,0,0%,Closed demo position\r\n"
        )
        pending = self.preview(refresh)
        self.assertEqual(pending["skipped_zero_count"], 1)
        self.assertEqual([entry["symbol"] for entry in pending["changes"]["added"]], ["DEMO-C"])
        self.assertEqual([entry["symbol"] for entry in pending["changes"]["removed"]], ["DEMO-B", "DEMO-MY"])
        self.assertEqual(pending["changes"]["updated"][0]["previous"]["market_value"], "1512.5")
        code, snapshot = self.commit(refresh, pending["revision"])
        self.assertEqual(code, 200)
        self.assertEqual(self.commit(SAMPLE, pending["revision"])[0], 409)
        self.stop()
        self.start()
        self.assertEqual(self.request(PORTFOLIO)[1], snapshot)
        self.assertEqual(self.request("/api/allocation/wishlist")[1]["tickers"], [first])
        self.assertEqual(self.request("/api/thesis/DEMO-A")[1]["thesis"]["notes"][0]["body"], note["body"])

    def test_bad_import_cannot_replace_good_snapshot(self):
        _, good = self.commit(SAMPLE, 0)
        header = "Name,Symbol,Currency,Quantity,Market Value\n"
        invalid = (
            header + "Bad decimal,DEMO-Z,USD,5x,200\n",
            header + 'Bad grouping,DEMO-Z,USD,5,"1,0"\n',
            header + "Missing currency,DEMO-Z,,5,200\n",
            header + '"Unclosed name,DEMO-Z,USD,5,200\n',
            header + "One,DEMO-Z,USD,1,20\nTwo,demo-z,USD,2,25\n",
            "Ticker,Size\nDEMO-Z,5\n",
            "Symbol,Quantity,Currency,Market Value,Quantity\nDEMO-Z,5,USD,200,5\n",
        )
        for sample in invalid:
            with self.subTest(sample=sample):
                self.assertTrue(self.preview(sample)["errors"])
                self.assertEqual(self.commit(sample, good["revision"])[0], 400)
                self.assertEqual(self.request(PORTFOLIO)[1], good)

    def test_zero_positions_may_be_applied_intentionally_and_keep_manual_watchlist(self):
        manual = self.example()
        self.assertEqual(self.commit(SAMPLE, 0)[0], 200)
        empty = "Symbol,Quantity,Market Value,Currency\n"
        plan = self.preview(empty)
        self.assertEqual(len(plan["changes"]["removed"]), 3)
        self.assertEqual(self.request(PORTFOLIO)[1]["revision"], 1)
        code, cleared = self.commit(empty, plan["revision"])
        self.assertEqual(code, 200)
        self.assertEqual(cleared["positions"], [])
        self.assertEqual(cleared["totals"], [])
        self.assertEqual(self.request("/api/allocation/wishlist")[1]["tickers"], [manual])

    def test_database_stores_only_mapped_fields(self):
        rows = list(csv.reader(io.StringIO(SAMPLE)))
        rows[0].append("Optional broker reference")
        for row in rows[1:]:
            row.append("DEMO-REFERENCE-DO-NOT-STORE")
        raw = io.StringIO(newline="")
        csv.writer(raw).writerows(rows)
        code, snapshot = self.commit(raw.getvalue(), 0)
        self.assertEqual(code, 200)
        self.assertNotIn("Available QTY", json.dumps(snapshot))
        connection = sqlite3.connect(self.data_dir / "z-stock.sqlite3")
        try:
            self.assertNotIn("DEMO-REFERENCE-DO-NOT-STORE", "\n".join(connection.iterdump()))
        finally:
            connection.close()

    def test_bulk_import_requires_same_origin(self):
        req = Request(
            self.url + PORTFOLIO + "/commit", method="POST",
            data=json.dumps({"csv": SAMPLE, "expected_revision": 0}).encode(),
            headers={"Content-Type": "application/json", "Origin": "https://demo.invalid"},
        )
        with self.assertRaises(HTTPError) as problem:
            urlopen(req, timeout=3)
        self.assertEqual(problem.exception.code, 403)
        self.assertEqual(self.request(PORTFOLIO)[1]["positions"], [])


if __name__ == "__main__":
    unittest.main()
