"""Parse Moomoo positions exports without retaining the raw CSV."""

import csv
from decimal import Decimal, localcontext
from io import StringIO
import re

MAX_CSV_BYTES = 512 * 1024
MAX_ROWS = 1_500
SYMBOL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/^+=-]{0,31}")
NUMBER = re.compile(r"[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]{1,12})?")
MISSING = {"", "-", "--", "—", "n/a", "na"}
COLUMNS = {
    "symbol": "symbol",
    "name": "name",
    "currency": "currency",
    "quantity": "quantity",
    "average_cost": "average cost",
    "current_price": "current price",
    "market_value": "market value",
    "weight_pct": "% of portfolio",
}
REQUIRED = {"symbol", "currency", "quantity", "market_value"}


def decimal_text(value):
    return format(value.normalize(), "f") if value else "0"


def number(value, field, *, required=False, percent=False):
    value = value.strip().replace("−", "-")
    if value.casefold() in MISSING:
        if required:
            raise ValueError(f"{field} is required.")
        return None
    if value.startswith("(") and value.endswith(")"):
        value = "-" + value[1:-1].strip()
    if percent and value.endswith("%"):
        value = value[:-1].strip()
    if len(value) > 40 or not NUMBER.fullmatch(value):
        raise ValueError(f"{field} must be a decimal number.")
    result = Decimal(value.replace(",", ""))
    if abs(result) >= 10**15:
        raise ValueError(f"{field} is outside the supported range.")
    return decimal_text(result)


def parse_position(row, index):
    def cell(field):
        return row[index[field]].strip() if field in index else ""

    symbol, currency, name = cell("symbol"), cell("currency").upper(), cell("name")
    if not SYMBOL.fullmatch(symbol):
        raise ValueError("Symbol is missing or has an unsupported format.")
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise ValueError("Currency must be a three-letter code.")
    if len(name) > 200 or any(ord(c) < 32 and c not in "\r\n\t" for c in name):
        raise ValueError("Name is too long or contains a control character.")
    quantity = number(cell("quantity"), "Quantity", required=True)
    return {
        "symbol": symbol,
        "currency": currency,
        "name": " ".join(name.split()),
        "quantity": quantity,
        "average_cost": number(cell("average_cost"), "Average Cost"),
        "current_price": number(cell("current_price"), "Current price"),
        "market_value": number(cell("market_value"), "Market Value", required=quantity != "0"),
        "weight_pct": number(cell("weight_pct"), "% of Portfolio", percent=True),
    }


def position_key(position):
    return position["symbol"].upper(), position["currency"]


def parse_csv(source):
    """Return parsed holdings, row problems and the number of zero-quantity rows."""
    if not isinstance(source, str) or not source.strip("\ufeff\r\n \t"):
        return [], [{"line": 1, "message": "Choose a Moomoo positions CSV."}], 0
    try:
        too_large = len(source.encode("utf-8")) > MAX_CSV_BYTES
    except UnicodeError:
        return [], [{"line": 1, "message": "Use a UTF-8 CSV file."}], 0
    if too_large:
        return [], [{"line": 1, "message": "Choose a CSV no larger than 512 KiB."}], 0

    reader = csv.reader(StringIO(source.removeprefix("\ufeff"), newline=""), strict=True)
    positions, errors, duplicates = [], [], set()
    zero_count = 0
    try:
        header = [" ".join(column.casefold().split()) for column in next(reader)]
        index = {}
        for field, label in COLUMNS.items():
            if header.count(label) > 1:
                return [], [{"line": 1, "message": f"Column {label} appears twice."}], 0
            if label in header:
                index[field] = header.index(label)
        if missing := REQUIRED - index.keys():
            names = ", ".join(COLUMNS[field].title() for field in sorted(missing))
            return [], [{"line": 1, "message": f"Required columns missing: {names}."}], 0
        row_count = 0
        while True:
            line = reader.line_num + 1
            row = next(reader, None)
            if row is None:
                break
            if not any(field.strip() for field in row):
                continue
            row_count += 1
            if row_count > MAX_ROWS:
                errors.append({"line": line, "message": f"Use a snapshot with at most {MAX_ROWS:,} rows."})
                break
            try:
                if len(row) != len(header):
                    raise ValueError("This row has a different column count from the header.")
                position = parse_position(row, index)
                if position["quantity"] == "0":
                    zero_count += 1
                    continue
                key = position_key(position)
                if key in duplicates:
                    raise ValueError("Duplicate symbol and currency. Use one row per position.")
                duplicates.add(key)
                positions.append(position)
            except ValueError as error:
                errors.append({"line": line, "message": str(error)})
    except (csv.Error, StopIteration):
        errors.append({"line": reader.line_num or 1, "message": "The CSV header or quoting is malformed."})
    return sorted(positions, key=position_key), errors, zero_count


def changes_since(previous, pending):
    before = {position_key(item): item for item in previous}
    after = {position_key(item): item for item in pending}
    updated = [
        {"previous": before[key], "current": after[key]}
        for key in sorted(before.keys() & after.keys()) if before[key] != after[key]
    ]
    return {
        "added": [after[key] for key in sorted(after.keys() - before.keys())],
        "updated": updated,
        "removed": [before[key] for key in sorted(before.keys() - after.keys())],
        "unchanged": len(before.keys() & after.keys()) - len(updated),
    }


def currency_totals(positions):
    totals = {}
    with localcontext() as context:
        context.prec = 36
        for position in positions:
            currency = position["currency"]
            totals[currency] = totals.get(currency, Decimal(0)) + Decimal(position["market_value"])
        return [{"currency": key, "market_value": decimal_text(totals[key])} for key in sorted(totals)]
