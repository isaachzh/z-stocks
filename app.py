"""Run the Z-Stocks dashboard on this computer only."""
import argparse
import json
from pathlib import Path
import threading
import webbrowser

from flask import Flask, jsonify, redirect, render_template, request, send_from_directory
from werkzeug.serving import make_server as serve

from moomoo import MAX_CSV_BYTES, changes_since, parse_csv
from snapshot import APIError, Portfolio
import notes_routes
import planning
import pulse_routes

ROOT = Path(__file__).resolve().parent


def create_app(data_dir):
    data_dir = Path(data_dir)
    store = Portfolio(data_dir / "z-stock.sqlite3")
    flag = data_dir / "enable-public-feeds"
    app = Flask(__name__)
    app.config.update(MAX_CONTENT_LENGTH=6 * MAX_CSV_BYTES + 1024,
                      TRUSTED_HOSTS=["localhost", "127.0.0.1"],
                      MARKET_DATA=flag.is_file())

    def rows():
        return store.snapshot()["positions"]

    def holdings():
        return sorted({row["symbol"].upper() for row in rows()})

    def read(name):
        path = data_dir / name
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def watch():
        wishlist = [row["ticker"] for row in read("want_to_add.json").get("tickers", [])]
        return sorted(set(wishlist + read("prompt_watchlist.json").get("tickers", [])))

    def notes():
        return read("theses.json").get("theses", {})

    app.config["POSITION_ROWS"] = rows
    planning.register(app, data_dir, holdings)
    notes_routes.register(app, data_dir, holdings)
    pulse_routes.register(app, data_dir, holdings, watch, notes)

    @app.before_request
    def local_only():
        origin = request.headers.get("Origin")
        if (origin and origin != request.host_url.rstrip("/")) or request.headers.get("Sec-Fetch-Site") == "cross-site" and request.method != "GET":
            return jsonify(error="Open the local dashboard first."), 403
        if request.method in {"POST", "PUT", "PATCH"} and request.is_json:
            if not isinstance(request.get_json(silent=True), dict):
                return jsonify(error="Expected a JSON object."), 400

    @app.after_request
    def private(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        return response

    @app.errorhandler(APIError)
    def error(exc):
        return jsonify(error=str(exc)), exc.status

    @app.get("/")
    def home():
        return redirect("/allocation")

    @app.get("/healthz")
    def health():
        return jsonify(status="ready")

    @app.get("/allocation")
    def allocation():
        snapshot = store.snapshot()
        return render_template("allocation.html", report={
            **snapshot, "generated_at": snapshot["imported_at"] or ""})

    @app.get("/api/classify/<ticker>")
    def classify(ticker):
        symbol = ticker.upper()
        row = next((x for x in rows() if x["symbol"].upper() == symbol), {})
        return jsonify(ticker=symbol, sector="—", theme="", name=row.get("name") or symbol,
                       price=float(row["current_price"]) if row.get("current_price") else None)

    @app.route("/setup", methods=["GET", "POST"])
    def setup():
        if request.method == "POST":
            enabled = request.form.get("feeds") == "on"
            if enabled:
                flag.touch()
            else:
                flag.unlink(missing_ok=True)
            app.config["MARKET_DATA"] = enabled
            return redirect("/setup?saved=1", code=303)
        return render_template("setup.html", enabled=app.config["MARKET_DATA"])

    @app.get("/sample.csv")
    def sample():
        return send_from_directory(ROOT / "examples", "moomoo-sample.csv", as_attachment=True)

    @app.get("/api/imported-portfolio")
    def current():
        return jsonify(store.snapshot())

    @app.post("/api/imported-portfolio/preview")
    @app.post("/api/imported-portfolio/commit")
    def import_csv():
        body = request.get_json()
        positions, errors, skipped = parse_csv(body.get("csv"))
        if request.path.endswith("/preview"):
            snapshot = store.snapshot()
            return jsonify(revision=snapshot["revision"], positions=positions, errors=errors,
                           skipped_zero_count=skipped, changes=changes_since(snapshot["positions"], positions))
        if errors:
            raise APIError(400, "Fix the CSV errors before replacing your holdings.")
        expected = body.get("expected_revision")
        if type(expected) is not int or not 0 <= expected < 2**53 - 1:
            raise APIError(400, "Preview the CSV before applying it.")
        return jsonify(store.replace_snapshot(expected, positions))

    return app


def make_server(port, data_dir):
    return serve("127.0.0.1", port, create_app(data_dir), threaded=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8052)
    parser.add_argument("--open", action="store_true")
    args = parser.parse_args()
    server = make_server(args.port, ROOT / "data")
    url = f"http://127.0.0.1:{server.server_port}"
    print(f"Z-Stocks is running at {url}  |  Ctrl+C to stop", flush=True)
    if args.open:
        threading.Timer(.5, webbrowser.open, args=(url + "/setup",)).start()
    server.serve_forever()
