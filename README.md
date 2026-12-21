# Z-Stocks

A local portfolio planner and research dashboard. Import a list of your holdings from a Moomoo CSV export, compare actual portfolio weights with your targets, and keep ticker notes and market research in one place.

![Z-Stocks Allocation with fictional USD and MYR holdings](docs/allocation.png)

[Try sample data](#try-it-with-sample-data) · [Run locally](#run-locally) · [Import your portfolio](#use-your-own-portfolio)

## Build a portfolio research routine

### Start with the holdings you actually track

Import a Moomoo Positions CSV into the Allocation page. Rather than retyping every symbol, quantity and market value, preview the incoming holdings and check which records will change before replacing your saved positions. USD and MYR values remain separate to avoid mixing currencies.

![Import preview showing three fictional positions and the changes before applying the CSV](docs/import-preview.png)

### Compare current holdings and your plan

The Allocation page keeps actual holdings, a wishlist, target weights and manually recorded deposits separate. Load holdings into the plan, set intended weights, save changes, and revisit them when your holdings change. The app does not change your brokerage positions or make investment decisions for you.

### Keep research alongside the portfolio

Open a ticker to record and revise your own research, organise general notes, and generate a market briefing prompt using saved ticker inputs. Pulse adds a market overview and editable ticker board, with public market data requests disabled until you choose to enable them.

### What each workspace does

| Page | What you can do |
| --- | --- |
| **Allocation** | Import positions, build a wishlist, enter target weights and log deposits. Imports affect Positions only. |
| **Tickers** | Return to saved ticker research, edit notes and review revisions. |
| **Notes** | Write and organise general research notes. |
| **Prompt** | Generate a market briefing from ticker symbols and maintain custom prompts. Review the text before sharing it. |
| **Pulse** | Browse the market overview, sector data and economic calendar, or edit the ticker board. |
| **Setup** | Enable or disable public market feeds. |

## Run locally

You can try Z-Stocks using fictional holdings without connecting a brokerage account. You need Python 3.10 or newer and an internet connection for the initial installation.

1. On GitHub, click the green **Code** button, then **Download ZIP**. Extract the downloaded ZIP and open the extracted project folder.
2. Install [Python 3.10 or newer](https://www.python.org/downloads/). On Windows, select **Add Python to PATH** if the installer offers it.
3. **Windows:** Double-click `Start Z-Stocks.cmd` in the project folder. It installs the required Python packages into the project's own virtual environment and opens the dashboard's Setup page. The first run may take a few minutes.
4. Keep the terminal window open while using the dashboard. If your browser does not open automatically, visit [http://127.0.0.1:8052/setup](http://127.0.0.1:8052/setup).

### macOS or Linux setup

Open your terminal and enter `cd ~/Downloads/z-stocks-main` if you extracted the ZIP there. Change the path to match your project folder (the one containing `app.py`). Run these commands one at a time:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python app.py --open
```

You should see the dashboard's local address printed in the terminal. Open [Setup](http://127.0.0.1:8052/setup) if needed. Press **Ctrl+C** in the terminal to stop the server.

## Try it with sample data

1. On the Setup page, select **Open Allocation**, then select **Download sample CSV**. You can also use [the sample in this repository](examples/moomoo-sample.csv).
2. Select **Import Moomoo CSV** and choose the downloaded file. A preview shows three fictional holdings and their values in USD and MYR.
3. Check the preview and select **Replace positions**. The dashboard now shows your imported positions and the total value in each currency.
4. Scroll to **Shape your portfolio** and select **Load holdings** to add the imported tickers to your plan. Adjust the target weights and select **Save changes**.
5. Under **Money in**, enter a fictional deposit and select **Add deposit**. Use the ticker search to open a ticker page and save a research note.

## Use your own portfolio

Export **Positions** from Moomoo as a CSV with English column headings and UTF-8 encoding. In Z-Stocks, open **Allocation → Import Moomoo CSV**, select the file and review the preview before choosing **Replace positions**. Keep the exported CSV somewhere private.

The preview shows which positions will be added, updated or removed. Confirming replaces the full list of holdings. Symbols missing from the latest file are removed and zero quantities are skipped. A file containing only column headings clears holdings when confirmed. Values stay in their exported currencies and totals are shown separately for each currency. Deposits are recorded manually in MYR.

The importer expects `Symbol`, `Currency`, `Quantity` and `Market Value` columns. It also reads name, average cost, current price and portfolio weight when present. Each symbol and currency pair must be unique. Files are limited to 512 KiB and 1,500 position rows.

## Market data and privacy

Pulse works with an editable board offline. To enable public market data, open **Setup**, check **Allow public market data requests**, select **Save settings** and open **Pulse**. The dashboard fetches quotes and VIX data from Yahoo Finance and loads public sector, calendar and sentiment data. Availability varies by provider. When enabled, providers can see your IP address and may receive ticker symbols for quotes or earnings lookups. Your CSV, quantities, balances and note text stay local. Brokerage access and trade execution are outside the app's scope.

Positions, notes and planning data are stored in the local, unencrypted `data/` directory. The CSV filename and raw file are discarded after processing. Browser storage may also contain draft notes. Stop the server before backing up the data directory and keep your personal CSV files outside the repository.

## Troubleshooting

| Problem | What to do |
| --- | --- |
| The Windows launcher cannot find Python | Install Python 3.10 or newer, then reopen the launcher. |
| The installation fails | Make sure the project is in a folder you can write to and check your internet connection. |
| Port 8052 is in use | On Windows, open `cmd` in the project folder and run `.\.venv\Scripts\python.exe app.py --port 8053 --open`. On macOS or Linux, run `python app.py --port 8053 --open` from the activated environment. |
| The CSV preview shows an error | Check the required columns and duplicate symbol/currency pairs. Correct the file and import it again. |
| Market quotes are unavailable | Check that public market data requests are enabled and try again later. |

## How it works

- **Preview first.** The importer locates columns by header, checks position rows and compares the incoming snapshot with the saved holdings. The preview leaves the database untouched. See [moomoo.py](moomoo.py).
- **Apply safely.** SQLite replaces the snapshot in one transaction. If another tab imports a newer snapshot, the older preview must be refreshed before it can be applied. See [snapshot.py](snapshot.py).
- **Keep research independent.** Target weights, deposits and notes have separate storage. The Flask app runs on loopback, and Setup controls whether Pulse makes public market data requests. See [app.py](app.py).

## Run the tests

Open a terminal in the project folder. On Windows, run `.\.venv\Scripts\python.exe -m unittest -v` after the initial launch. On macOS or Linux, run `python -m unittest -v` in the activated virtual environment.

The [tests](test_app.py) use fictional data and temporary storage. They cover invalid CSVs, stale previews, persistence across restarts, independent planning data and feeds disabled by default. Font notices are included in [static/fonts](static/fonts).
