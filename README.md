# Z-Stocks

A local portfolio planner and research dashboard. Import a Moomoo positions snapshot, compare actual weights with your targets, and keep ticker notes and market research in one place.

![Z-Stocks Allocation with fictional USD and MYR holdings](docs/allocation.png)

## Run locally

Download the repository using **Code → Download ZIP** on GitHub and extract it. You need Python 3.10 or newer and an internet connection for the first dependency install.

**Windows** — Double-click `Start Z-Stocks.cmd`. It creates a virtual environment in the project folder and opens Setup in your browser. Keep the terminal running while you use the dashboard.

**macOS or Linux** — Open a terminal in the extracted folder and run:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python app.py --open
```

Open [local Setup](http://127.0.0.1:8052/setup) if the browser does not open. If port 8052 is in use, run `python app.py --port 8053 --open` from the activated environment. Press **Ctrl+C** to stop the server.

## Try it with sample data

1. Open **Allocation** and select **Download sample CSV** or use [the sample in this repository](examples/moomoo-sample.csv).
2. Select **Import Moomoo CSV** and choose the file. Review the three fictional positions and their USD and MYR values.
3. Select **Replace positions** to confirm. The **Positions** table and currency totals now show the imported snapshot.
4. Under **Shape your portfolio**, add a ticker or select **Load holdings** to copy missing targets from the snapshot. Adjust the targets and select **Save changes**.
5. Add a fictional deposit under **Money in**. Use the ticker search to open a ticker page and save a note.

## Use your own portfolio

Export **Positions** from Moomoo as a UTF-8 CSV with English headers. The importer requires `Symbol`, `Currency`, `Quantity` and `Market Value`. It also reads name, average cost, current price and portfolio weight when present. The limit is 512 KiB and 1,500 position rows. Each symbol and currency pair must be unique.

A preview shows added, updated and removed positions. Confirming replaces the full snapshot. Symbols missing from the latest file are removed and zero quantities are skipped. A header-only file clears holdings when confirmed. Values stay in their exported currencies and totals are shown separately for each currency. Deposits are recorded manually in MYR.

| Page | What you can do |
| --- | --- |
| **Allocation** | Import positions, build a wishlist, enter target weights and log deposits. Imports affect Positions only. |
| **Tickers** | Return to saved ticker research, edit notes and review revisions. |
| **Notes** | Write and organise general research notes. |
| **Prompt** | Generate a market briefing from ticker symbols and maintain custom prompts. Review the text before sharing it. |
| **Pulse** | Browse the market overview, sector data and economic calendar, or edit the ticker board. |
| **Setup** | Enable or disable public market feeds. |

## Market data and privacy

Pulse works with an editable board offline. Enable **Allow public market data requests** in Setup to fetch quotes and VIX data from Yahoo Finance and load public sector, calendar and sentiment data. Availability varies by provider. When enabled, providers can see your IP address and may receive ticker symbols for quotes or earnings lookups. Brokerage access and trade execution are outside the app's scope.

Positions, notes and planning data are stored in the local, unencrypted `data/` directory. The CSV filename and raw file are discarded after processing. Browser storage may also contain draft notes. Stop the server before backing up the data directory and keep your personal CSV files outside the repository.

## How it works

- **Preview first.** The importer locates columns by header, checks position rows and compares the incoming snapshot with the saved holdings. The preview leaves the database untouched. See [moomoo.py](moomoo.py).
- **Apply safely.** SQLite replaces the snapshot in one transaction. If another tab imports a newer snapshot, the older preview must be refreshed before it can be applied. See [snapshot.py](snapshot.py).
- **Keep research independent.** Target weights, deposits and notes have separate storage. The Flask app runs on loopback, and Setup controls whether Pulse makes public market data requests. See [app.py](app.py).

## Run the tests

```sh
python -m unittest -v
```

The [tests](test_app.py) use fictional data and temporary storage. They cover invalid CSVs, stale previews, persistence across restarts, independent planning data and feeds disabled by default. Font notices are included in [static/fonts](static/fonts).
