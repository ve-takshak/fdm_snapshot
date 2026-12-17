# Snapshoting

A local tool that opens a provider's website in a real browser (Playwright) and saves screenshots of its pages.
Python + Flask + SQLite. Runs are always started by hand; nothing is scheduled.

Screenshots are saved as `screenshots/<date>/<provider>-run<run id>/<number>_<section>_<name>.png`


## Providers

| Provider | Status |
|---|---|
| Tesco Mobile | URL list, homepage, banners, menus. Product journeys (shop page, product page, basket) come next. |

No postcodes or addresses are used for Tesco Mobile.

## Installation

A pull gives you the code only. The Python packages and the browser have to be installed once on each computer.

### 1. Install these first

* [Python 3](https://www.python.org/downloads/) (developed on 3.14). On Windows, tick **Add python.exe to PATH** in the installer.
* [Git](https://git-scm.com/downloads).
* [Google Chrome](https://www.google.com/chrome/). Several providers are set to capture with Chrome.

### 2. Get the code

```
git clone https://github.com/ve-takshak/fdm_snapshot.git
cd fdm_snapshot
```

### 3. Install and start

**Windows, the easy way:** double-click `run.bat`. The first time it creates the virtual environment, installs the packages and the Playwright browser (this takes a few minutes), then starts the app.

**Windows, by hand:**

```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m playwright install chromium
.venv\Scripts\python app.py
```

**Mac / Linux** (day-to-day work is done on Windows):

```
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m playwright install --with-deps chromium
.venv/bin/python app.py
```

Then open <http://127.0.0.1:5055>.

### 4. After a later `git pull`

1. Close the app (and make sure no run is going or paused).
2. `git pull`
3. If `requirements.txt` changed: `.venv\Scripts\python -m pip install -r requirements.txt`
4. Start the app again.

Or, instead of steps 2 and 3: open **Settings** in the app, click **Check for updates**, then close the app and start it again.

### Notes

* If the first `run.bat` was interrupted (for example no internet), delete the `.venv` folder and run it again.
* The URL lists and settings are in `config/` (see below) and come with the code. Run history is in `data/snapshoting.db`, which is not in git: each computer has its own, created on first start.
* Screenshots are not in git. They stay on the computer that took them.
* Some sites check for bots. For those, untick **Hide the browser window** in the provider's settings, or use `start-chrome-for-tool.bat` and pass the check yourself.

## Where URLs and settings are kept

* `config/providers/<key>.json` - one file per provider: its name, settings, URL groups and URLs.
* `config/app.json` - settings shared by every provider (browsers per run).

These files are tracked by git. Changing a URL or a setting in the app writes the file, so to give the change to everyone, commit and push the file. After a `git pull`, the changed files are loaded into your database when the app starts; run history is not touched. **The file wins:** a change of yours that you did not commit is replaced if the same provider's file arrives changed.

If two people changed the same provider and git reports a conflict, resolve it in the JSON file as with code. A file that is not valid JSON is not loaded and not written to until it is fixed.

## Using it

* **Dashboard** - one card per provider (last run, URL count). Click a card to open the provider page.
* **Provider page** - start a capture (tick what to capture), see its runs, change screenshot settings, and edit the URL list (see below).
* **History** - every run, its screenshots and log; delete a run (removes its folder) or clean up old runs.
* **Settings** - **Browsers per run** (1 to 5, default 2), used by every provider. See below.

## Browsers per run

Each browser captures one page of the URL list at a time (the homepage, with its banners and menus, is one of them), taking the next page as soon as it is free. The steps within a page always run in one browser, in the same order.

When the run ends, the screenshots are numbered in the order of the URL list, so `001`, `002` ... come out the same whatever the number of browsers. While a run is going they appear in the order they are taken.

The number is per run: two providers running at once with 2 browsers each open 4. More browsers need more memory and make a site more likely to block you; if pages start failing, lower it. On the command line: `--browsers 3`.

## URL list

Every provider has two URL lists, picked with the badges above the list: **GPC** and **Full checks**. Each list remembers its own groups, rows, order, what is ticked and the settings of every row; changing one does not change the other. **Start a capture** asks which list to capture, or **All** (both in one run; a row that is the same in both is captured once). On the command line: `--list gpc`, `--list full` or `--list all`.

In a list, URLs are kept in **groups** (for example one for products). Screenshots are taken in the order shown: group by group, top to bottom.

* Drag the handle to reorder rows, move a row to another group, or reorder groups. Groups can be collapsed.
* Each group has its own "+ Add row". Unticking a group skips all its pages. A group can be deleted once it is empty.
* Nothing is stored until you press **Save changes** (import is the exception: it applies at once).
* **Import** (per group) reads a `.csv` or `.xlsx` file and either adds to the group or replaces its rows. "Sample CSV" downloads an example.

| Column | Needed | Values |
|---|---|---|
| Page name | yes | |
| URL | yes | starts with `http://` or `https://` |
| Type | no | `Standard` (default), `Product page`, `SIM only`, `Pay as you go SIM` |
| Check type | no | product pages: `Basic` (default) or `Full checks` |
| Colour | no | product pages, as written on the site, e.g. `Cobalt Violet`. Blank = Black |
| Storage (or Variant) | no | product pages, e.g. `128GB`. Blank = 256GB |
| Accordion, Slider, Enabled | no | `Yes` / `No` |

The same URL can be listed several times with a different colour or storage; give each row its own page name. If any row of a file is wrong, nothing is imported.

## Command line

```
.venv\Scripts\python cli.py list
.venv\Scripts\python cli.py run tesco
.venv\Scripts\python cli.py run tesco --pages "Homepage" --headed
.venv\Scripts\python cli.py run tesco --sections urls --limit 3
.venv\Scripts\python cli.py run tesco --sections urls --pages "Sim only products,Clubcard"
```

Exit code 0 = done, 1 = partial, 2 = failed.

## What is captured (Tesco Mobile)

Every enabled URL from the list, full page, with accordions expanded first (see below). Any sliding banner on a page is also captured slide by slide, one screenshot per slide.

The homepage is a row of the list like the others (the row whose URL is the provider's website address). It also gets each top navigation item hovered open (Phones, SIM only, Help, Business, Why Tesco Mobile).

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

Set "Page type" to "Product page" on a URL (e.g. `/shop/apple/iphone-17`). On those pages the tool:

1. selects Pay monthly and the row's Colour and Storage. If the row leaves them blank, the defaults from `PRODUCT_DEFAULTS` in `providers/tesco.py` are used (Black, else the darkest swatch; 256GB). If a colour or storage you entered is not offered, the run shows an error listing the choices, and the page is captured with what it shows. If the prices have not loaded, the page is reloaded up to 2 times;
2. clicks "Show full overview" in the Overview tab, then takes the full-page screenshot;
3. opens each offer in the list under the product image (the side panel on the right) and takes a screenshot of the page with that panel open, one per offer (section `offers`; offers that are not shown on the page are skipped, and a long panel gets a taller window so all its text is in the shot);
4. clicks every "Choose your data" option in turn (with the "Change" panels for Upfront cost and Contract length opened) and takes one full-width screenshot (page top down to the end of the price summary, no footer) for each (section `products`), closing the "extra £ per month with Clubcard" pop-ups first;
5. for every data option that shows a Clubcard Price, clicks each Upfront cost option in turn (£0, £60, £120, £180, Full price), one screenshot each (section `upfront`). If no option has a Clubcard Price, the Unlimited data option is used instead.
6. adds the chosen option to the basket (the first Clubcard-priced data option, else Unlimited, with £0 upfront and 36 months) and captures each pop-up and the basket page, then empties the basket. If a step fails, the journey is tried again from the product page (up to 3 attempts); screenshots already taken are not repeated.

**Check type** (a column in the URL list) decides which price screenshots are taken. `Basic` (the default) takes steps 4 and 5 above. `Full checks` skips steps 4 and 5 and instead goes through every contract length (section `contract`); "Full price" upfront is never taken there. All other steps are the same for both.

The lengths are done in two blocks: first 12, 18, 30, 42, then 24, 36, 48. £0 upfront for the offer plans at 24 months is taken in both parts of that step, on purpose.

| Contract length | Screenshots |
|---|---|
| 24 months | every data option at £0 upfront; then every upfront cost for each data option with a Clubcard Price (if none, for Unlimited) |
| 36, 48 ... months | every upfront cost for each data option with a Clubcard Price (if none, for Unlimited) |
| 12, 18, 30, 42 ... months | every upfront cost for the first data option |

The totals are only in the screenshots (the log also lists them per option). Nothing else is saved.

## SIM only pages

Set "Page type" to "SIM only" on the SIM only contracts URL (`/shop/sim-only-deals/sim-only-contracts`). The flow is fixed (`providers/tesco/simonly.py`):

1. sorts by lowest price, takes a full-page screenshot, then one screenshot per FAQ;
2. for each contract length in the filter (12, 24, ...) takes a full-page screenshot of its plans;
3. for each plan with a Clubcard Price (if there is none, the cheapest plan) and for the Unlimited plan: adds it to the basket, captures the pop-ups and the basket page with every box opened, then empties the basket;
4. adds the Unlimited plan 4 times, chooses the money-off family perk for each, captures that pop-up and the basket page, then empties the basket.

Each step is tried up to 3 times. Step ids for retrying from the command line: `page`, `12m` (everything for 12 months), `12m-list`, `12m-unlimited-data`, `12m-family`, e.g. `python cli.py run tesco --sections urls --pages "SIM only contracts" --steps 12m-family`.

## Pay as you go SIM pages

Set "Page type" to "Pay as you go SIM" on the Pay as you go essentials URL (`/shop/sim-only-deals/pay-as-you-go-essentials`). The flow is fixed (`providers/tesco/payg.py`):

1. sorts by lowest price and takes a full-page screenshot (`page`);
2. opens each Clubcard offer popover on qualifying plans and screenshots it, then closes it (`offers`);
3. runs a single-item basket journey for each offer plan plus the cheapest non-offer plan (`plan-<slug>`), capturing pop-ups and the basket page with collapsed sections opened, then empties the basket;

Tesco Mobile allows only one Pay as you go item per basket, so there is no multi-plan journey.

Step ids for retrying from the command line: `page`, `offers`, `plan-<slug>`.

The "Are you joining or already with us?" pop-up is the same for every product, so it is captured only once per run.

## Retrying a failed step

If a step fails, the run page shows a "Failed steps" box with a "Retry this step" button for each one. It redoes only that step on that page **inside the same run**: the missing screenshots are added to the run's folder (numbering carries on) and the error entry is removed. The same from the command line, as a separate run: `python cli.py run tesco --pages "Shop Apple iPhone 17" --steps basket` (steps: `page`, `offers`, `prices`, `basket`). Restart the web app after updating so the button works as described.

## Adding another provider

1. Add `config/providers/<key>.json` with its name, `base_url`, settings and URL groups (copy an existing file).
2. Add a class in `providers/` that subclasses `SiteProvider` (set the menu and carousel selectors, add any journeys) and register it in `providers/__init__.py`.

A `SiteProvider` can use several browsers without extra work. A provider with its own flow should implement `jobs()` (see `providers/base.py`): the run as a list of parts that don't depend on each other. Without it, its runs use one browser.

The file is loaded on the next start of the app; after that, URLs can be edited in the UI.

## Files

`app.py` web UI - `runner.py` background runs - `cli.py` command line - `db.py` SQLite - `config_files.py` loads and saves `config/` -
`providers/base.py` screenshot helpers - `providers/urlbar.py` the bar with the page URL across the top of every screenshot (needs Pillow) - `providers/common.py` shared page capture - `providers/tesco/` Tesco Mobile.

## EE Limited

A second provider, with its own URL list, page types and settings. Its capture code is in `providers/ee/` (ported from the stand-alone EE scripts) and does not share any capture code with Tesco.

The page type of a URL decides what is captured:

| Page type | What is captured |
|---|---|
| Standard | any other page: see the list below |
| Product page | a phone's page: 12/24/36/48 months with the default, £50 and £100 upfront, deals, every data option, product tabs, checkout, basket. Colour and Storage choose the variant (blank = Black, 256GB) |
| SIM only | every tab and contract filter, then a basket journey for every 24 month plan on Deals, Standard and Safer SIMs |
| Product list | every page of products; Wearables is also gone through brand by brand |

Some EE pages need their own capture script. It is picked by the URL (`STANDARD_PAGES` and `LIST_PAGES` in `providers/ee/__init__.py`), and the run log names the script used for each page.

| Standard page | What is captured |
|---|---|
| Homepage | full page, banners, deal tabs, sliding cards, every top menu |
| /mobile | full page, banners, deal tabs with the discount off and on, the pay monthly phones list and its Apple filter |
| EE One | full page, banners, tabs, sliding cards |
| Safer SIMs, Pay as you go SIM only, Data SIM | full page plus each other tab |
| International calls | each accordion opened on its own |
| Roaming help | each accordion, then every page it links to, with its FAQs |
| Why EE | full page, each banner, sliding cards |
| Student Beans offer | the full page at each scroll position of the offers box |
| anything else | the full page and its sliding cards |

Screenshots are named and filed the same way as Tesco's. EE uses the installed Google Chrome. Retry redoes the whole page that had the error.

```
.venv\Scripts\python cli.py run ee
.venv\Scripts\python cli.py run ee --pages "iPhone 17 (256GB)"
```

## Vodafone

A third provider, ported from the stand-alone Vodafone scripts into `providers/vodafone/` (`mobile.py` home page, phone lists and phone journey; `sim_info.py` SIM only, terms, help and the other pages). It does not share capture code with Tesco or EE. It has the same four page types as EE:

| Page type | What is captured |
|---|---|
| Standard | the full page with its banners, sliding cards and tabs. Many pages add their own steps (accordions one by one, popups, terms PDFs, offer links); the URL picks them. The homepage also captures every top menu and the pages behind the menu item after "Support" |
| Product page | a phone: its page and offer popups, 24/36/48 months with upfront costs, every airtime plan and data amount, the add-ons page, the basket. Colour chooses the variant (blank = Black); Storage is not used |
| SIM only | the page, then every plan through to its basket (and the Vodafone Together prices) |
| Product list | every product loaded, then the accordions one by one. A brand's address (`.../pay-monthly-contracts/apple`) is the phone list filtered to that brand, condition New |

Vodafone uses the installed Google Chrome. Retry redoes the whole page that had the error.

```
.venv\Scripts\python cli.py run vodafone
.venv\Scripts\python cli.py run vodafone --pages "iPhone 17"
```

## Tapo

Provider `tapo` (https://uk.store.tapo.com/), code in `providers/tapo/`. One URL is one part, so several browsers work.

- **Homepage** (`/`): every collapsible section opened, full page, one screenshot of the offers pop-up (opened with the "Secret Santa" tab on the left, or as it opens by itself; on every other page it is only closed), one screenshot per slide of every slider, and every main-menu item hovered (plus each tab inside a menu).
- **Any other page**: every collapsible section opened, then the full page (one full page for each tab, if the page has tabs, as on Offers).
- **Collection page** (`/collections/...`): everything opened, page 1 whole (footer too), then every following page (`?page=2`, `3`, ... by the page links) only down to the end of the product listing and its page counter (the sections below are the same on every page).
- **Collection + products**: the same collection capture, then every product found on all the pages of the collection (opened, full page each).
- **Products Sheet tab** (run page, shown when the run wrote `products.csv`): the run's sheet, a download button, and "Compare with an older sheet". An older sheet (.csv or .xlsx, read as UTF-8 or Windows-1252, headings matched by name) gives the products that were *Out of stock* / *Not Ranged* there. Those that this run's sheet has (matched by SKU, price ignored) are left out; the rest can be looked up on https://www.tp-link.com/uk/ (provider setting "Products Sheet: look up ...", on by default; the site address is a setting too). For each product: search the model, open its product page (screenshot), and if there is a **Buy Now** button click it (screenshot of the list of shops). One shop gives `Available at <shop>` in the Promotion column, several give `Shop with retailers`; no button leaves `-`; no page found gives `Not found on tp-link.com`. The pictures go in the same run, section "TP-Link site"; every result is added to the run's sheet itself (`products.csv`, marked "TP-Link site" in the tab; `tplink-products.csv` remembers which rows they are), so "Download sheet" has them. A product the Tapo store lists (Brand Store link in the Buy Now list) gets its price, promotion and description from that store page, with its own screenshot. "Start over" takes those rows out of the sheet again. A failed lookup has a Retry button.
- Only these page types exist for now; more are added as their capture steps are decided.
