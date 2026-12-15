"""Sky pages: the whole page with every collapsible section open, tabs with a buy flow, and the deals tab."""
import re

from ..simplisafe.pages import OPEN_ALL_JS
from . import export


def accept_cookies(ctx):
    """Sky's cookie box is a frame from privacy-mgmt.com; press its "Accept all" button."""
    page = ctx.page
    for _ in range(6):
        for frame in page.frames:
            if "privacy-mgmt.com" not in frame.url:
                continue
            try:
                frame.get_by_role("button", name="Accept all").click(timeout=2000)
                page.wait_for_timeout(1000)
                ctx.log("Dismissed cookie banner")
                return
            except Exception:
                pass
        page.wait_for_timeout(500)


def open_page(ctx, url):
    ctx.goto(url, settle_ms=3000)
    try:
        ctx.page.wait_for_load_state("load", timeout=20000)
    except Exception:
        pass
    accept_cookies(ctx)


def open_everything(ctx):
    """Open every collapsible section of the page (FAQs, "the legal bit" and the like)."""
    n = ctx.page.evaluate(OPEN_ALL_JS)
    ctx.log(f"Opened {n} collapsible section(s)")
    ctx.page.wait_for_timeout(800)


def full_page(ctx, label="full page", section="pages"):
    open_everything(ctx)
    ctx.page.evaluate("window.scrollTo(0, 0)")
    ctx.shot(label, section)


def menus(ctx):
    """Every header menu that opens. Sky's own "open ... menu" buttons are 1 pixel wide (for screen readers), so they
    are pressed with a script; the menu then opens as it does for a visitor. Photograph the window, then close it."""
    page = ctx.page
    page.evaluate("window.scrollTo(0, 0)")
    names = page.evaluate("""() => [...document.querySelectorAll('button')]
        .filter(b => /^open .* menu$/i.test((b.innerText || '').trim()) && b.getBoundingClientRect().top < 100)
        .map(b => b.innerText.trim())""")
    if not names:
        ctx.log("No header menu was found", "WARNING")
    press = """(name) => { const b = [...document.querySelectorAll('button')]
        .find(x => (x.innerText || '').trim() === name); if (b) b.click(); return !!b; }"""
    for name in names:
        ctx.check_cancel()
        label = re.sub(r"^open |\s*menu$", "", name, flags=re.I).strip()
        try:
            page.evaluate(press, name)
            page.wait_for_timeout(1500)
            ctx.shot(f"menu {label}", "menu", full_page=False)
            page.evaluate(press, name)      # the same button closes it
            page.keyboard.press("Escape")
            page.wait_for_timeout(600)
        except Exception as exc:
            if type(exc).__name__ == "RunCancelled":
                raise
            ctx.record_error(f"menu {label}", "urls", exc, url=page.url)


def standard_page(ctx, url):
    from urllib.parse import urlparse
    open_page(ctx, url)
    home = not urlparse(url).path.strip("/")
    full_page(ctx, "full page", "homepage")
    if home:
        menus(ctx)          # the home page also gets every header menu


def deals_tab(ctx, url, tab="Smart Home"):
    """The deals page: press the tab, then the whole page."""
    open_page(ctx, url)
    page = ctx.page
    clicked = False
    for loc in (page.get_by_role("option", name=tab, exact=True), page.get_by_role("tab", name=tab, exact=True),
                page.get_by_role("button", name=tab, exact=True)):
        try:
            loc.first.click(timeout=3000)
            clicked = True
            break
        except Exception:
            continue
    if not clicked:
        raise RuntimeError(f'the "{tab}" tab was not found on the page')
    page.wait_for_timeout(2500)
    full_page(ctx, f"{tab.lower()} tab full page", "tabs")


def close_basket(ctx):
    page = ctx.page
    try:
        page.get_by_role("dialog").get_by_role("button", name=re.compile("^close", re.I)).first.click(timeout=2000)
    except Exception:
        page.keyboard.press("Escape")
    page.wait_for_timeout(800)


def basket_shot(ctx, label):
    """Open the basket in the header (a side panel), wait until it has really loaded, photograph the window."""
    page = ctx.page
    loaded = False
    for attempt in (1, 2):
        page.get_by_role("button", name=re.compile("basket total", re.I)).first.click(timeout=8000)
        try:
            dialog = page.get_by_role("dialog")
            # the panel shows a spinner first; it is ready when the totals are there
            dialog.get_by_text(re.compile("monthly total|upfront total", re.I)).first.wait_for(
                state="visible", timeout=20000)
            try:
                page.wait_for_load_state("networkidle", timeout=5000)
            except Exception:
                pass
            loaded = True
            break
        except Exception:
            if attempt == 1:
                ctx.log("The basket panel is still loading; closing and opening it again", "WARNING")
                close_basket(ctx)
                page.wait_for_timeout(2000)
    if not loaded:
        ctx.log("The basket panel did not finish loading", "WARNING")
    page.wait_for_timeout(1500)
    ctx.shot(label, "basket", full_page=False)
    close_basket(ctx)


def add_related(ctx):
    """Press every "Add ..." button of the related (pairing) items. Returns how many were added."""
    page = ctx.page
    added = 0
    # buttons whose own text starts with "Add " (not the small +/- icon buttons); once added, the text becomes "Remove ..."
    adders = page.locator("button:visible").filter(has_text=re.compile(r"^\s*Add\s+\S"))
    for _ in range(8):
        ctx.check_cancel()
        btn = adders.first
        try:
            btn.wait_for(state="visible", timeout=2500)
            name = (btn.inner_text() or "").strip()
            btn.click(timeout=4000)
        except Exception:
            break
        added += 1
        ctx.log(f"Added: {name}")
        page.wait_for_timeout(2000)
    return added


CARD_JS = """el => { let c = el;
  for (let i = 0; i < 8 && c.parentElement; i++) { c = c.parentElement; if (/£/.test(c.innerText || '')) break; }
  return (c.innerText || '').trim(); }"""


def collect_items(ctx, items, own=""):
    """Read every product with a "Learn more" pop-up on the page (price from its card, text from the pop-up) into `items`.
    The tab's own product wins over the same product seen as an extra on another tab."""
    if not ctx.setting_on("export_products", False):
        return
    page = ctx.page
    buttons = page.locator("button:visible").filter(has_text=re.compile(r"^\s*Learn more"))
    count = buttons.count()
    for i in range(count):
        ctx.check_cancel()
        try:
            btn = buttons.nth(i)
            card = btn.evaluate(CARD_JS)
            btn.click(timeout=4000)
            page.wait_for_timeout(1200)
            popup = page.get_by_role("dialog").first.inner_text(timeout=4000)
            name, description = export.split_popup(popup)
            close_basket(ctx)
            if not name or "plan" in name.lower():       # the plans are not products
                continue
            heading = next((l.strip() for l in card.splitlines() if l.strip()), "")
            if heading and name.lower() in heading.lower():     # the card says "Extra Indoor Camera", the pop-up "Indoor Camera"
                name = heading
            if name.lower() == "smart doorbell" and "chime" in card.lower():
                name += " with chime"
            is_own = bool(own) and own.lower() in name.lower()
            old = items.get(name)
            if old is None or (is_own and not old["own"]):
                items[name] = {"name": name, "card": card, "description": description, "own": is_own}
        except Exception as exc:
            ctx.log(f"A product pop-up could not be read: {str(exc).splitlines()[0]}", "WARNING")
            close_basket(ctx)


def tabs_buy(ctx, url):
    """Video doorbell page: for each tab: its page, the buy page, the basket, the related items added, the basket again."""
    open_page(ctx, url)
    page = ctx.page
    names = [t.strip() for t in page.locator("[role=tab]").all_inner_texts() if t.strip()]
    if not names:
        raise RuntimeError("no tabs were found on the page")
    ctx.log(f"Tabs: {', '.join(names)}")
    items = {}
    for i, name in enumerate(names):
        ctx.check_cancel()
        ctx.progress(i, len(names), name)
        try:
            if i:
                # a new visitor each time, so the basket of the earlier item does not carry over
                page.context.clear_cookies()
                open_page(ctx, url)
            page.locator("[role=tab]").nth(i).click(timeout=5000)
            page.wait_for_timeout(1200)
            full_page(ctx, f"{name} - tab", "tabs")
            page.locator("a:has-text('Buy now'):visible").first.click(timeout=8000)
            page.wait_for_load_state("load")
            page.wait_for_timeout(3500)
            full_page(ctx, f"{name} - buy now page", "buy")
            collect_items(ctx, items, own=name)
            basket_shot(ctx, f"{name} - basket")
            if add_related(ctx):
                collect_items(ctx, items, own=name)
                full_page(ctx, f"{name} - related items added", "buy")
                basket_shot(ctx, f"{name} - basket with related items")
            else:
                ctx.log(f"{name}: no related item to add", "WARNING")
        except Exception as exc:
            if type(exc).__name__ == "RunCancelled":
                raise
            ctx.record_error(name, "urls", exc, url=page.url)
    export.write_items(ctx, items)
    ctx.progress(len(names), len(names), "")
