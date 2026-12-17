"""Editing the URL list: saving the grouped list from the UI, and importing a CSV / Excel file into a group."""
import csv
import io

import db

# file column header (lower case) -> field
COLUMNS = {
    "page name": "name", "name": "name", "pages": "name",
    "url": "url",
    "type": "page_type", "page type": "page_type",
    "colour": "colour", "color": "colour",
    "storage": "storage", "variant": "storage",
    "check type": "check_type", "checks": "check_type",
    "accordion": "accordion", "slider": "slider",
    "enabled": "enabled", "on": "enabled",
}
YES = {"yes", "y", "1", "true", "on"}
NO = {"no", "n", "0", "false", "off"}

SAMPLE_ROWS = [
    ["Page name", "URL", "Type", "Check type", "Colour", "Storage", "Accordion", "Slider", "Enabled"],
    ["Shop Apple Products", "https://www.tescomobile.com/shop/pay-monthly?manufacturer=Apple",
     "Standard", "", "", "", "No", "No", "Yes"],
    ["iPhone 17 Black 256GB", "https://www.tescomobile.com/shop/apple/iphone-17",
     "Product page", "Full checks", "Black", "256GB", "No", "No", "Yes"],
    ["iPhone 17 White 256GB", "https://www.tescomobile.com/shop/apple/iphone-17",
     "Product page", "Basic", "White", "256GB", "No", "No", "Yes"],
]

STALE = "The list was changed somewhere else. Reload the page and try again."


EE_SAMPLE_ROWS = [
    ["Page name", "URL", "Type", "Colour", "Storage", "Enabled"],
    ["Plans and packs", "https://ee.co.uk/mobile/plans-and-packs", "Standard", "", "", "Yes"],
    ["iPhone 17 (256GB)", "https://ee.co.uk/mobile/pay-monthly-phones-gallery/iphone-17-details",
     "Product page", "Black", "256GB", "Yes"],
    ["Tablets", "https://ee.co.uk/computing-tablets/pay-monthly-tablets-gallery", "Product list", "", "", "Yes"],
]


VODAFONE_SAMPLE_ROWS = [
    ["Page name", "URL", "Type", "Colour", "Storage", "Enabled"],
    ["Network", "https://www.vodafone.co.uk/network", "Standard", "", "", "Yes"],
    ["iPhone 17", "https://www.vodafone.co.uk/mobile/pay-monthly-contracts/apple/iphone-17",
     "Product page", "Black", "", "Yes"],
    ["Samsung phones", "https://www.vodafone.co.uk/mobile/pay-monthly-contracts/samsung",
     "Product list", "", "", "Yes"],
]
SAMPLES = {"ee": EE_SAMPLE_ROWS, "vodafone": VODAFONE_SAMPLE_ROWS}


def sample_csv(provider_key=""):
    out = io.StringIO()
    csv.writer(out).writerows(SAMPLES.get(provider_key, SAMPLE_ROWS))
    return "﻿" + out.getvalue()  # the BOM makes Excel read it as UTF-8


# ---- saving from the UI ---------------------------------------------------
def save_layout(conn, provider_id, data, profile=db.DEFAULT_PROFILE):
    """Store one whole URL list (the list of `profile`) as shown on screen.

    data = {"groups": [{"id", "name", "enabled", "rows": [{"id", "name", "url", "enabled",
            "accordion", "slider", "page_type", "check_type", "colour", "storage"}]}],
            "deleted_rows": [id], "deleted_groups": [id]}
    A new group or row has id None. Order in the lists is the capture order. Raises ValueError.
    """
    if not isinstance(data, dict) or not isinstance(data.get("groups"), list):
        raise ValueError("Nothing to save.")
    group_ids = {r["id"] for r in conn.execute("SELECT id FROM url_groups WHERE provider_id=? AND profile=?",
                                               (provider_id, profile))}
    url_ids = {r["id"] for r in db.get_urls(conn, provider_id, profile=profile)}
    types = db.page_types(conn.execute("SELECT key FROM providers WHERE id=?", (provider_id,)).fetchone()["key"])

    for uid in data.get("deleted_rows") or []:
        conn.execute("DELETE FROM provider_urls WHERE id=? AND provider_id=?", (uid, provider_id))

    position = 0
    for group_pos, group in enumerate(data["groups"], 1):
        title = str(group.get("name") or "").strip()
        if not title:
            raise ValueError("Every group needs a name.")
        values = (title, int(bool(group.get("enabled"))), group_pos)
        gid = group.get("id")
        if gid is None:
            gid = conn.execute("INSERT INTO url_groups (name, enabled, sort_order, provider_id, profile) VALUES (?,?,?,?,?)",
                               values + (provider_id, profile)).lastrowid
        elif gid in group_ids:
            conn.execute("UPDATE url_groups SET name=?, enabled=?, sort_order=? WHERE id=?", values + (gid,))
        else:
            raise ValueError(STALE)

        for row in group.get("rows") or []:
            uid = row.get("id")
            name = str(row.get("name") or "").strip()
            url = str(row.get("url") or "").strip()
            if uid is None and not name and not url:
                continue  # an empty new row
            if not name or not url:
                raise ValueError(f'Group "{title}": every row needs both a page name and a URL.')
            position += 1
            page_type = row.get("page_type") if row.get("page_type") in types else "standard"
            check_type = row.get("check_type") if row.get("check_type") in db.CHECK_TYPES else "basic"
            values = (name, url, int(bool(row.get("enabled"))), int(bool(row.get("accordion"))),
                      int(bool(row.get("slider"))), page_type, check_type,
                      str(row.get("colour") or "").strip(), str(row.get("storage") or "").strip(), gid, position)
            if uid is None:
                conn.execute(
                    "INSERT INTO provider_urls (name, url, enabled, accordion_shots, slider_shots, page_type, check_type, "
                    "colour, storage, group_id, sort_order, provider_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    values + (provider_id,))
            elif uid in url_ids:
                conn.execute(
                    "UPDATE provider_urls SET name=?, url=?, enabled=?, accordion_shots=?, slider_shots=?, "
                    "page_type=?, check_type=?, colour=?, storage=?, group_id=?, sort_order=? WHERE id=?", values + (uid,))
            else:
                raise ValueError(STALE)

    for gid in data.get("deleted_groups") or []:
        if gid not in group_ids:
            continue
        if conn.execute("SELECT 1 FROM provider_urls WHERE group_id=?", (gid,)).fetchone():
            raise ValueError("A group can only be deleted when it is empty.")
        conn.execute("DELETE FROM url_groups WHERE id=?", (gid,))


# ---- import ---------------------------------------------------------------
def _read_table(filename, content):
    lower = filename.lower()
    if lower.endswith(".xlsx"):
        import openpyxl
        try:
            wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
        except Exception:
            raise ValueError("The Excel file could not be opened.")
        rows = [["" if v is None else str(v) for v in row] for row in wb.active.iter_rows(values_only=True)]
        wb.close()
        return rows
    if lower.endswith(".csv"):
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = content.decode("cp1252", errors="replace")  # Excel's plain "CSV" format
        return list(csv.reader(io.StringIO(text, newline="")))
    raise ValueError("Only .csv and .xlsx files can be imported.")


def _yes_no(value, default, column, line):
    value = value.lower()
    if not value:
        return default
    if value in YES:
        return 1
    if value in NO:
        return 0
    raise ValueError(f'Row {line}: "{column}" must be Yes or No.')


def _page_type(value, line, types):
    if not value:
        return "standard"
    for key, label in types.items():
        if value.lower() in (key, label.lower()):
            return key
    raise ValueError(f'Row {line}: unknown type "{value}". Use one of: {", ".join(types.values())}.')


def _check_type(value, line):
    if not value:
        return "basic"
    for key, label in db.CHECK_TYPES.items():
        if value.lower() in (key, label.lower()):
            return key
    raise ValueError(f'Row {line}: unknown check type "{value}". Use one of: {", ".join(db.CHECK_TYPES.values())}.')


def _same_page(row):
    """Two rows are duplicates if they capture the same URL in the same colour and storage."""
    return row["url"], row["colour"].lower(), row["storage"].lower().replace(" ", "")


def parse_file(filename, content, provider_key=""):
    """Returns (rows, number of duplicate rows left out). Raises ValueError naming the first bad rows."""
    table = [[str(c).strip() for c in row] for row in _read_table(filename, content)]
    start = next((i for i, row in enumerate(table) if any(row)), None)
    if start is None:
        raise ValueError("The file is empty.")
    fields = [COLUMNS.get(c.lower()) for c in table[start]]
    if "name" not in fields or "url" not in fields:
        raise ValueError('The first row must have the column titles "Page name" and "URL" (see the sample CSV).')

    rows, seen, repeated, problems = [], set(), 0, []
    for line, cells in enumerate(table[start + 1:], start + 2):
        if not any(cells):
            continue
        item = {field: cell for field, cell in zip(fields, cells) if field}
        name, url = item.get("name", ""), item.get("url", "")
        try:
            if not name or not url:
                raise ValueError(f"Row {line}: page name or URL is missing.")
            if not url.lower().startswith(("http://", "https://")):
                raise ValueError(f"Row {line}: the URL must start with http:// or https://.")
            page_type = _page_type(item.get("page_type", ""), line, db.page_types(provider_key))
            extra = 1 if page_type == "standard" else 0  # accordion / slider shots if the file does not say
            row = {"name": name, "url": url, "page_type": page_type,
                   "check_type": _check_type(item.get("check_type", ""), line),
                   "colour": item.get("colour", ""), "storage": item.get("storage", ""),
                   "enabled": _yes_no(item.get("enabled", ""), 1, "Enabled", line),
                   "accordion": _yes_no(item.get("accordion", ""), extra, "Accordion", line),
                   "slider": _yes_no(item.get("slider", ""), extra, "Slider", line)}
        except ValueError as exc:
            problems.append(str(exc))
            continue
        if _same_page(row) in seen:
            repeated += 1
            continue
        seen.add(_same_page(row))
        rows.append(row)

    if problems:
        more = f" (and {len(problems) - 3} more)" if len(problems) > 3 else ""
        raise ValueError(" ".join(problems[:3]) + more)
    if not rows:
        raise ValueError("The file has no rows below the column titles.")
    return rows, repeated


def import_rows(conn, provider_id, group_id, rows, replace):
    """Put the rows into the group, in file order. Returns (added, skipped because already in the group)."""
    if replace:
        conn.execute("DELETE FROM provider_urls WHERE provider_id=? AND group_id=?", (provider_id, group_id))
    present = {_same_page(r) for r in conn.execute(
        "SELECT url, colour, storage FROM provider_urls WHERE group_id=?", (group_id,))}
    position = conn.execute("SELECT COALESCE(MAX(sort_order), 0) FROM provider_urls WHERE group_id=?",
                            (group_id,)).fetchone()[0]
    added = 0
    for row in rows:
        if _same_page(row) in present:
            continue
        added += 1
        conn.execute(
            "INSERT INTO provider_urls (provider_id, group_id, name, url, enabled, accordion_shots, slider_shots, "
            "page_type, check_type, colour, storage, sort_order) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (provider_id, group_id, row["name"], row["url"], row["enabled"], row["accordion"], row["slider"],
             row["page_type"], row["check_type"], row["colour"], row["storage"], position + added))
    return added, len(rows) - added
