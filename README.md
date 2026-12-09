# Snapshoting

A local tool that opens a provider's website in a real browser (Playwright) and saves screenshots of its pages.
Python + Flask + SQLite. Runs are always started by hand; nothing is scheduled.

Screenshots are saved as `screenshots/<date>/<provider>/<number>_<section>_<name>.png`
(a second run on the same day goes to `<provider>-run2`, and so on).

## Providers

| Provider | Status |
|---|---|
| Tesco Mobile | URL list, homepage, banners, menus, footer. Product journeys (shop page, product page, basket) come next. |

No postcodes or addresses are used for Tesco Mobile.

## Start it

Double-click `run.bat` (first run installs everything), then open <http://127.0.0.1:5055>.

Manual setup:

```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m playwright install chromium
.venv\Scripts\python app.py
```

## Using it

* **Dashboard** - one card per provider (last run, URL count). Click a card to open the provider page.
* **Provider page** - start a capture (tick what to capture; "only the first N URLs" for a quick test), see its runs, change screenshot settings, and add, edit, switch off or delete URLs.
* **History** - every run, its screenshots and log; delete a run (removes its folder) or clean up old runs.

## Command line

```
.venv\Scripts\python cli.py list
.venv\Scripts\python cli.py run tesco
.venv\Scripts\python cli.py run tesco --sections homepage,menu --headed
.venv\Scripts\python cli.py run tesco --sections urls --limit 3
.venv\Scripts\python cli.py run tesco --sections urls --pages "Sim only products,Clubcard"
```

Sections: `homepage`, `banners`, `menu`, `footer`, `urls`. Exit code 0 = done, 1 = partial, 2 = failed.

## What each section captures (Tesco Mobile)

* **homepage** - full page, with the sliding banner reset to slide 1.
* **banners** - every slide of each visible sliding banner, one screenshot per slide.
* **menu** - each top navigation item hovered open (Phones, SIM only, Help, Business, Why Tesco Mobile).
* **footer** - the footer block.
* **urls** - every enabled URL from the list, full page, with accordions expanded first (see below). Any sliding banner on a page is also captured slide by slide.

## Accordions

On every page the tool finds the accordions (clickable headers that show or hide a section) and tests each group:

* If several items can stay open, all of them are opened before the full-page screenshot. Accordions nested inside another accordion are found and opened too (the page is rescanned after each round).
* If opening one item closes the other (single-open), the first item is left open for the full-page screenshot, then each item is opened in turn and only that accordion is photographed (`..._accordion_<page>-<group>-<item>-<title>.png`).

The headers are found with the `accordion_header_selector` and `accordion_group_selector` set on the provider class.

### Per-URL switches

In the URL list each page has two checkboxes (both on by default):

* **Accordion shots** - only matters for single-open accordions. Off = no separate per-item screenshots for that page (accordions that open all at once are always in the full-page screenshot).
* **Slider shots** - off = no slide-by-slide screenshots of sliders and banners on that page.

Use them to skip pages whose accordions or sliders are the same as another page's.

## Filters

If a page has a "Show filter" control (Tesco listing pages), the tool opens the filter panel and clicks every "Show more" in it before taking the full-page screenshot, so the filter appears open in that one screenshot. There is no separate filter screenshot. The selectors are `filter_toggle_selector` and `filter_panel_selector` on the provider class.

## Product pages

Tick "Product page" on a URL (e.g. `/shop/apple/iphone-17`). On those pages the tool:

1. applies the fixed choices from `PRODUCT_FIXED` in `providers/tesco.py` (Pay monthly, Black, 256GB). Groups are matched by heading; a group that is not on the page is skipped, and if the colour is not found the darkest swatch is used. If the prices have not loaded, the page is reloaded up to 2 times;
2. clicks "Show full overview" in the Overview tab, then takes the full-page screenshot;
3. clicks every "Choose your data" option in turn and takes one full-width screenshot (page top down to the end of the price summary, no footer) for each (section `products`), closing the "extra £ per month with Clubcard" pop-ups first;
The totals are only in the screenshots (the log also lists them per option). Nothing else is saved.

## Adding another provider

1. Put its URL sheet in `docs/` (columns `PAGES`, `URL`) and add an entry to `PROVIDER_SEEDS` in `db.py`.
2. Add a class in `providers/` that subclasses `SiteProvider` (set the menu and carousel selectors, add any journeys) and register it in `providers/__init__.py`.

The seed is only read when the provider is missing from the database; after that, edit URLs in the UI.

## Files

`app.py` web UI - `runner.py` background runs - `cli.py` command line - `db.py` SQLite and seeding -
`providers/base.py` screenshot helpers - `providers/common.py` shared page capture - `providers/tesco.py` Tesco Mobile.
