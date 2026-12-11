"""Connects the EE capture code to the app: where screenshots go, the run log, errors and Cancel.

One EE run is active at a time (the app allows one run per provider), but it can use several browsers,
each in its own thread. So whatever belongs to "the page being captured" is kept per thread.
"""
import os
import re
import threading
from pathlib import Path

from ..base import SiteUnavailable, slugify


class Stop(BaseException):
    """Ends the run (cancelled, or the site is down).

    A BaseException on purpose: the capture code carries on after any ordinary Exception.
    """

    def __init__(self, reason=None):
        super().__init__(reason)
        self.reason = reason  # None = cancelled, else the SiteUnavailable


class PerBrowserDict(threading.local):
    """A dict of which every browser thread has its own copy."""

    def __init__(self, **start):
        self.data = dict(start)

    def __getitem__(self, key):
        return self.data[key]

    def __setitem__(self, key, value):
        self.data[key] = value

    def update(self, **values):
        self.data.update(values)


class PerBrowserSet(threading.local):
    """A set of which every browser thread has its own copy."""

    def __init__(self):
        self.data = set()

    def __contains__(self, item):
        return item in self.data

    def add(self, item):
        self.data.add(item)

    def clear(self):
        self.data.clear()


_run = PerBrowserDict(ctx=None, row=None, prefix="", pending={})


def start_run(ctx):
    _run.update(ctx=ctx, row=None, prefix="", pending={})


def start_page(row, prefix):
    """row = the URL being captured; prefix = what the capture code starts its file names with."""
    _run.update(row=row, prefix=prefix)


def check_cancel():
    if _run["ctx"].is_cancelled():
        raise Stop()


def log(message=""):
    check_cancel()
    ctx = _run["ctx"]
    text = str(message).replace(str(ctx.out_dir) + os.sep, "").strip()
    if text:
        level = "WARNING" if re.search(r"failed|couldn't|could not|never", text, re.I) else "INFO"
        ctx.log(text, level)


def describe(page_name):
    """(label, section) of a screenshot, worded and filed the way Tesco's are.

    page_name is what the capture code calls the shot, e.g. "phone_journey_12m_upfront_30".
    """
    row, prefix = _run["row"], _run["prefix"]
    rest = page_name[len(prefix):] if prefix and page_name.startswith(prefix) else page_name
    rest = rest.strip("_")
    homepage = prefix == "homepage"
    name = "homepage" if homepage else row["name"]

    menu = re.fullmatch(r"menu_\d\d_(.+)", rest)
    if menu and not re.search(r"_(faq_)?\d\d(_|$)", menu.group(1)):
        title = _words(menu.group(1))
        return f"menu {title[0].upper()}{title[1:]}", "menu"

    rest = re.sub(r"^menu_\d\d_", "menu_", rest)  # a page opened from the menu
    section = "homepage" if homepage and not rest else "urls"
    if re.search(r"(^|_)faq_\d\d|legal_bit", rest):
        section = "accordion"
        rest = re.sub(r"faq_0*(\d+)", r"FAQ_1-\1", rest)
    elif re.search(r"basket|checkout|physical_sim|popup_(no_|accessories|continue|plan|physical|choose|spend|inclusive|package)", rest):
        section = "basket"
    elif re.search(r"(^|_)(deal|offer)_|popup", rest):
        section = "offers"
        rest = re.sub(r"(^|_)deal_", r"\1offer_", rest)
    elif re.search(r"_upfront_\d+$", rest):
        section = "upfront"
        rest = re.sub(r"(\d+)m_upfront_(\d+)$", r"\1_months_upfront_£\2", rest)
    elif re.search(r"(^|_)plans_", rest):
        section = "products"
        rest = re.sub(r"(^|_)plans_", r"\1", rest)
        rest = rest.replace("low_to_high", "lowest_price_first").replace("high_to_low", "highest_price_first")
    elif re.search(r"banner_\d\d$", rest):
        section = "banners"
        rest = re.sub(r"banner_(\d\d)$", r"banner_1_slide_\1", rest)
    elif re.search(r"_\d\d$", rest) and not re.search(r"(page|scrolled)_\d\d$", rest):
        section = "banners"  # a row of sliding cards
        rest = re.sub(r"_(\d\d)$", r"_slide_\1", rest)
    return f"{name} {_words(rest)}".strip(), section


_CAPITALS = {"ee": "EE", "sim": "SIM", "sims": "SIMs", "tv": "TV", "uk": "UK", "eu": "EU", "esim": "eSIM",
             "iphone": "iPhone", "iphones": "iPhones"}


def _words(text):
    text = re.sub(r"(?<![\d£])\b0+(?=\d)", "", text.replace("_", " "))
    text = " ".join(_CAPITALS.get(w, w) for w in text.split())
    return re.sub(r"(\d+)gb\b", r"\1GB", text).strip()


def new_path(page_name):
    """The file the next screenshot is written to: 012_urls_page-name.png, as for Tesco."""
    check_cancel()
    ctx = _run["ctx"]
    label, section = describe(page_name)
    ctx.take_seq()
    path = Path(ctx.out_dir) / f"{ctx.seq:03d}_{section}_{slugify(label)}.png"
    _run["pending"][str(path)] = (ctx.seq, label, section)
    return path


def saved(path, url):
    """The screenshot is on disk: add it to the run."""
    ctx = _run["ctx"]
    item = _run["pending"].pop(str(path), None)
    if item is None:
        return
    seq, label, section = item
    if is_error_page(ctx.page):
        Path(path).unlink(missing_ok=True)
        error(label[len(_run["row"]["name"]):].strip() or "page",
              RuntimeError("EE showed its 'Something's gone wrong' page"))
        return
    ctx.shot_count += 1
    ctx._consecutive_errors = 0
    ctx.record_shot(seq, Path(path).name, label, section, url, False)
    ctx.log(f"Captured {Path(path).name} ({section})")


def is_error_page(page):
    """EE's own error page loads like any other page, so it has to be recognised by its heading."""
    try:
        return page.get_by_text(re.compile(r"^\s*Something[\u2019']s gone\s*wrong\s*$", re.I)).first.is_visible()
    except Exception:
        return False


def error(label, exc):
    """Show a failed step in the run, with a Retry button that redoes the page."""
    check_cancel()
    row = _run["row"]
    try:
        _run["ctx"].record_error(f"{row['name']} {label}", "urls", exc, url=row["url"])
    except SiteUnavailable as down:
        raise Stop(down)
