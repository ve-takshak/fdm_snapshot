"""The products sheet of a run: reading an older sheet, comparing it with the run's, and merging in
what the tp-link.com lookup found for the products the Tapo store no longer shows."""
import csv
import io
import os
import re
from datetime import datetime

from . import export
from .export import COLUMNS, MANUFACTURER, PROVIDER

SKU, NAME, CATEGORY = "Model Name (SKU)", "Product Name", "Product Category"
PROMO_PRICE, STD_PRICE, PROMOTION = "Promotional Price", "Standard Price", "Promotion"

OLD_FILE = "old-sheet.csv"              # the sheet the user uploaded, cleaned up
OLD_NAME_FILE = "old-sheet.name"        # the name of the file that was uploaded
LOOKUP_FILE = "tplink-products.csv"     # one row for each product looked up on tp-link.com
ITEMS_FILE = "tplink-items.json"        # the products of the last lookup (what a retry needs)

UNAVAILABLE = ("out of stock", "not ranged")

# heading names that mean one of our columns (compared with everything but letters removed)
_ALIASES = {
    "date": "Date", "provider": "Provider", "manufacturer": "Manufacturer",
    "productname": NAME, "name": NAME,
    "modelnamesku": SKU, "modelname": SKU, "sku": SKU, "model": SKU, "modelsku": SKU,
    "productcategory": CATEGORY, "category": CATEGORY,
    "promotionalprice": PROMO_PRICE, "promoprice": PROMO_PRICE, "saleprice": PROMO_PRICE,
    "standardprice": STD_PRICE, "regularprice": STD_PRICE, "originalprice": STD_PRICE,
    "promotion": PROMOTION, "promotions": PROMOTION,
    "description": "Description",
}


class SheetError(ValueError):
    """The uploaded file cannot be used; the message says why."""


def key(sku):
    """What two spellings of the same model have in common: no extra spaces, no capitals."""
    return re.sub(r"\s+", " ", (sku or "").replace(" ", " ")).strip().lower()


def _decode(raw):
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    try:
        return raw.decode("cp1252")      # what Excel saves as "CSV" on Windows: pound signs are one byte
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def _table(content, filename):
    name = (filename or "").lower()
    if name.endswith(".xlsx"):
        import openpyxl
        try:
            wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        except Exception:
            raise SheetError("This Excel file could not be opened.")
        return [["" if c is None else str(c) for c in row] for row in wb.active.iter_rows(values_only=True)]
    if name.endswith(".csv"):
        text = _decode(content)
        first = text.split("\n", 1)[0]
        delimiter = max(",;\t", key=first.count)
        return list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter))
    raise SheetError("Only .csv and .xlsx files can be compared.")


def _clean_money(value):
    """A pound sign that was saved in the wrong encoding shows as a replacement character."""
    return re.sub(r"^�(?=\d)", "£", value)


def read_rows(content, filename):
    """The rows of a sheet as dicts with all our columns (headings are matched by name, in any order)."""
    table = _table(content, filename)
    for at, cells in enumerate(table[:10]):
        columns = {}
        for i, cell in enumerate(cells):
            mapped = _ALIASES.get(re.sub(r"[^a-z]", "", (cell or "").lower()))
            if mapped and mapped not in columns.values():
                columns[i] = mapped
        if SKU in columns.values():
            break
    else:
        raise SheetError('No "Model Name (SKU)" column was found in this sheet.')
    if PROMO_PRICE not in columns.values() and STD_PRICE not in columns.values():
        raise SheetError("This sheet has no price columns (Promotional Price / Standard Price).")
    rows = []
    for cells in table[at + 1:]:
        row = {c: "" for c in COLUMNS}
        for i, column in columns.items():
            if i < len(cells):
                row[column] = re.sub(r"\s+", " ", (cells[i] or "").replace(" ", " ")).strip() \
                    if column != "Description" else (cells[i] or "").strip()
        row[PROMO_PRICE], row[STD_PRICE] = _clean_money(row[PROMO_PRICE]), _clean_money(row[STD_PRICE])
        if row[SKU]:
            rows.append(row)
    if not rows:
        raise SheetError("This sheet has no products in it.")
    return rows


def is_unavailable(row):
    return any((row.get(c) or "").strip().lower() in UNAVAILABLE for c in (PROMO_PRICE, STD_PRICE))


def compare(today_rows, old_rows):
    """Which products of the old sheet were unavailable, and which of those still need a look elsewhere.

    A product counts as unavailable when every row it has in the old sheet says out of stock or not ranged.
    Whatever today's sheet has (the Tapo store showed it today) is left out, whatever its price says.
    """
    in_today = {key(r[SKU]) for r in today_rows}
    grouped = {}
    for r in old_rows:
        grouped.setdefault(key(r[SKU]), []).append(r)
    unavailable, covered, to_check = [], [], []
    for k, rows in grouped.items():
        if not k or not all(is_unavailable(r) for r in rows):
            continue
        unavailable.append(rows[0])
        (covered if k in in_today else to_check).append(rows[0])
    return {"unavailable": unavailable, "covered": covered, "to_check": to_check, "old_count": len(grouped)}


def lookup_row(old, promotion, store_row=None, today=None):
    """The sheet row for a product looked up on tp-link.com: what the old sheet said, plus what the site showed.

    When the product was found on the Tapo store, that store's row (name, prices, description) is used instead."""
    row = {c: (store_row if store_row is not None else old).get(c, "") for c in COLUMNS}
    row.update({"Date": (today or datetime.now()).strftime("%d/%m/%Y"), "Provider": PROVIDER,
                "Manufacturer": MANUFACTURER, PROMOTION: promotion})
    return row


def write_csv(rows):
    """The rows as the bytes of a CSV that opens correctly in Excel."""
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=COLUMNS, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode("utf-8-sig")


def add_found(out_dir, row):
    """A product found on tp-link.com: remembered in the lookup file and added to the run's sheet itself."""
    export.write_row(out_dir, row, LOOKUP_FILE)
    export.write_row(out_dir, row)


def forget_found(out_dir):
    """Start the lookup over: the products it added leave the run's sheet and the lookup file goes."""
    lookup = os.path.join(out_dir, LOOKUP_FILE)
    sheet = os.path.join(out_dir, export.FILE_NAME)
    if os.path.isfile(lookup) and os.path.isfile(sheet):
        with open(lookup, newline="", encoding="utf-8-sig") as f:
            keys = {key(r.get(SKU)) for r in csv.DictReader(f)}
        with open(sheet, newline="", encoding="utf-8-sig") as f:
            kept = [r for r in csv.DictReader(f) if key(r.get(SKU)) not in keys]
        with open(sheet, "wb") as f:
            f.write(write_csv(kept))
    for name in (LOOKUP_FILE,):
        try:
            os.remove(os.path.join(out_dir, name))
        except OSError:
            pass
    export.forget(out_dir, LOOKUP_FILE)
    export.forget(out_dir)
