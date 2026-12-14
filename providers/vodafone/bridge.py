"""Connects the Vodafone capture code to the app: where screenshots go, the run log, errors and Cancel.

A run can use several browsers, each in its own thread, so whatever belongs to "the page being
captured" is kept per thread.
"""
import os
import re
import threading
from pathlib import Path

from ..base import SiteUnavailable, slugify
from ..urlbar import add_url_bar


class Stop(BaseException):
    """Ends the run (cancelled, or the site is down).

    A BaseException on purpose: the capture code carries on after any ordinary Exception.
    """

    def __init__(self, reason=None):
        super().__init__(reason)
        self.reason = reason  # None = cancelled, else the SiteUnavailable


class _RunState(threading.local):
    """What the capture code remembers while it works on one page."""

    def __init__(self):
        self.ctx = None
        self.reset()

    def reset(self, row=None, prefix="", ctx=None):
        self.ctx = ctx or self.ctx
        self.row = row
        self.prefix = prefix            # what the capture code starts this page's file names with
        self.name = prefix              # ... and the step it is on right now
        self.pending = {}               # screenshots being written
        self.accordion = False          # True while accordion items are captured one by one
        self.popups_paused = False      # True while a popup we opened on purpose must stay open
        self.stamp_url = None           # address for the URL bar when it is not the page's (a PDF's)
        self.seen_popups = set()        # plan popups already captured
        self.together_done = False      # Vodafone Together pages captured
        self.sim_url = "https://www.vodafone.co.uk/sim-only/best-sim-only-deals"
        self.basics_url = "https://www.vodafone.co.uk/sim-only/vodafone-basics"


run_state = _RunState()


def start_page(ctx, row, prefix):
    run_state.reset(row, prefix, ctx)


def check_cancel():
    if run_state.ctx.is_cancelled():
        raise Stop()


def log(message=""):
    check_cancel()
    text = str(message).strip()
    if text:
        level = "WARNING" if re.search(r"failed|couldn't|could not|warning", text, re.I) else "INFO"
        run_state.ctx.log(text, level)


_CAPITALS = {"sim": "SIM", "sims": "SIMs", "tv": "TV", "uk": "UK", "eu": "EU", "esim": "eSIM", "pdf": "PDF",
             "iphone": "iPhone", "ipads": "iPads", "payg": "PAYG", "evo": "EVO"}


def _words(text):
    text = re.sub(r"(?<![\d£])\b0+(?=\d)", "", text.replace("_", " "))
    text = " ".join(_CAPITALS.get(w, w) for w in text.split())
    return re.sub(r"(\d+)gb\b", r"\1GB", text).strip()


def describe(page_name):
    """(label, section) of a screenshot, worded and filed the way Tesco's are.

    page_name is what the capture code calls the shot, e.g. "build_your_plan_24_months_upfront_50".
    """
    row, prefix = run_state.row, run_state.prefix
    rest = page_name[len(prefix):] if prefix and page_name.startswith(prefix) else page_name
    rest = rest.strip("_")
    homepage = prefix == "homepage"
    name = "homepage" if homepage else row["name"]

    menu = re.fullmatch(r"menu_\d\d_(.+)", rest)
    if menu:
        title = _words(menu.group(1))
        return f"menu {title[:1].upper()}{title[1:]}", "menu"

    section = "homepage" if homepage and not rest else "urls"
    if run_state.accordion:
        section = "accordion"
    elif re.search(r"(^|_)(basket|plan_chosen)(_|$)", rest):
        section = "basket"
    elif re.search(r"(^|_)(offer|destinations|buy_upfront)(_|$)|popup", rest):
        section = "offers"
    elif re.search(r"_upfront_\d+$|build_your_plan", rest):
        section = "upfront"
        rest = re.sub(r"_upfront_(\d+)$", r"_upfront_£\1", rest)
    elif re.search(r"(^|_)(airtime_plans|sim_plans)(_|$)", rest):
        section = "products"
    elif re.search(r"banner|_\d\d$", rest) and not re.search(r"page_\d\d$", rest):
        section = "banners"   # a banner, or one group of a row of sliding cards
        rest = re.sub(r"banner_(\d\d)", r"banner_slide_\1", rest)
        rest = re.sub(r"(?<!slide)_(?:(?:cards|group)_)?(\d\d)$", r"_slide_\1", rest)
    return f"{name} {_words(rest)}".strip(), section


def new_path(page_name):
    """The file the next screenshot is written to: 012_urls_page-name.png, as for Tesco."""
    check_cancel()
    ctx = run_state.ctx
    label, section = describe(page_name)
    ctx.take_seq()
    path = Path(ctx.out_dir) / f"{ctx.seq:03d}_{section}_{slugify(label)}.png"
    run_state.pending[str(path)] = (ctx.seq, label, section)
    return path


def saved(path, url=None):
    """The screenshot is on disk: add the URL bar and put the file in the run."""
    ctx = run_state.ctx
    item = run_state.pending.pop(str(path), None)
    if item is None:
        return
    seq, label, section = item
    url = url or run_state.stamp_url or ctx.page.url
    add_url_bar(path, url, ctx.log)
    ctx.shot_count += 1
    ctx._consecutive_errors = 0
    ctx.record_shot(seq, os.path.basename(path), label, section, url, False)
    ctx.log(f"Captured {os.path.basename(path)} ({section})")


def discard(path):
    """A screenshot that is going to be taken again."""
    run_state.pending.pop(str(path), None)
    Path(path).unlink(missing_ok=True)


def error(label, exc):
    """Show a failed step in the run, with a Retry button that redoes the page."""
    check_cancel()
    row = run_state.row
    if not isinstance(exc, BaseException):
        exc = RuntimeError(str(exc))
    try:
        run_state.ctx.record_error(f"{row['name']} {label}", "urls", exc, url=row["url"])
    except SiteUnavailable as down:
        raise Stop(down)
