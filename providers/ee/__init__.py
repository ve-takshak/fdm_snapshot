"""EE Limited (https://ee.co.uk/).

Every URL of the list has a page type (db.EE_PAGE_TYPES). "Product page" and "SIM only" each have one
capture script. "Standard" and "Product list" cover pages that differ, so there the URL picks the script;
a page it does not know gets the general one.
"""
from urllib.parse import urlparse

from ..base import BaseProvider, RunCancelled
from . import bridge, galleries, home_mobile, info_pages, safer_sims, sim_only


def _full_page(page, u):
    galleries.capture_page(page, 0, "help_call_abroad", u["url"])  # full page + its sliding cards


def _phone(page, u):
    """A phone's own page: contract lengths and upfront costs, deals, plans, checkout, basket."""
    url = u["url"]
    path = urlparse(url).path.rstrip("/")
    page.goto(url, wait_until="domcontentloaded", timeout=60000)
    home_mobile.wait_for_page(page)
    home_mobile.dismiss_popups(page)
    cfg = dict(home_mobile.PHONE, card_href=path)
    # the URL's own Colour / Storage replaces the default, and it is an error if the page lacks it
    colour = (u.get("colour") or "").strip()
    storage = (u.get("storage") or "").replace(" ", "").upper()
    if storage.isdigit():
        storage += "GB"
    asked = {k: v for k, v in (("colour", colour), ("storage", storage)) if v}
    cfg.update(asked, asked=set(asked))
    home_mobile.capture_device_flow(page, 0, "phone", cfg)


def _script(module, number, name):
    return lambda page, u: module.capture_page(page, number, name, u["url"])


# script -> (what it starts its file names with, the function)
FLOWS = {
    "full_page": ("help_call_abroad", _full_page),
    "homepage": ("homepage", lambda p, u: home_mobile.capture(p, 1, "homepage", u["url"])),
    "mobile": ("mobile", lambda p, u: home_mobile.capture(p, 2, "mobile", u["url"])),
    "phone": ("phone_journey", _phone),
    "ee_one": ("ee_one", _script(sim_only, 3, "ee_one")),
    "sim_only": ("sim_only", _script(sim_only, 4, "sim_only")),
    "safer_sims": ("safer_sims", _script(safer_sims, 5, "safer_sims")),
    "plan_tabs": ("payg_sim_only", _script(info_pages, 6, "payg_sim_only")),
    "length_tabs": ("data_sim", _script(info_pages, 7, "data_sim")),
    "accordions": ("international_calls", _script(info_pages, 9, "international_calls")),
    "help_hub": ("help_roaming", _script(info_pages, 10, "help_roaming")),
    "banners": ("why_ee", _script(info_pages, 11, "why_ee")),
    "product_list": ("payg_phones_gallery", _script(galleries, 14, "payg_phones_gallery")),
    "wearables": ("wearables_gallery", _script(galleries, 16, "wearables_gallery")),
    "tablets": ("tablets_gallery", _script(galleries, 18, "tablets_gallery")),
    "offers_box": ("student_beans_offer", _script(galleries, 19, "student_beans_offer")),
}

# "Standard" pages with a script of their own: path of the URL -> script
STANDARD_PAGES = {
    "": "homepage",
    "/mobile": "mobile",
    "/ee-one": "ee_one",
    "/mobile/safer-sims": "safer_sims",
    "/mobile/pay-as-you-go-sim-only": "plan_tabs",
    "/mobile/data-sim": "length_tabs",
    "/mobile/international/pay-monthly-international-calls": "accordions",
    "/help/mobile/roaming": "help_hub",
    "/why-ee": "banners",
    "/mobile/student-discount/student-beans-offer": "offers_box",
}
# "Product list" pages that need more than going through every page of products
LIST_PAGES = {
    "/smart-tech/pay-monthly-wearables-gallery": "wearables",
    "/computing-tablets/pay-monthly-tablets-gallery": "tablets",
}


def script_for(u):
    """Which of FLOWS captures this row of the URL list."""
    page_type = u.get("page_type")
    path = urlparse(u["url"]).path.rstrip("/").lower()
    if page_type == "product":
        return "phone"
    if page_type == "sim_only":
        return "sim_only"
    if page_type == "list":
        return LIST_PAGES.get(path, "product_list")
    return STANDARD_PAGES.get(path, "full_page")


def _fresh_session(page):
    """Forget cookies, storage and the basket, so one page's journey can't affect the next."""
    page.goto("about:blank")
    page.context.clear_cookies()
    session = page.context.new_cdp_session(page)
    session.send("Storage.clearDataForOrigin", {"origin": "https://ee.co.uk", "storageTypes": "all"})
    session.detach()


class EEProvider(BaseProvider):
    key = "ee"
    sections = ["urls"]          # no separate homepage / menu / banner switches: they are part of the pages
    product_options = False      # no accordion / slider / check type columns
    # EE needs a normal browser identity, not the one a hidden browser sends
    context_options = {"user_agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")}

    def run(self, ctx, urls, options):
        for job in self.jobs(urls, options):
            job(ctx)

    def jobs(self, urls, options):
        """One part per URL."""
        if "urls" not in (options.get("sections") or self.sections):
            return []
        wanted = [n.strip().lower() for n in options.get("pages") or [] if n.strip()]
        todo = [u for u in urls if not wanted or u["name"].lower() in wanted]
        if options.get("limit"):
            todo = todo[: int(options["limit"])]
        return [lambda ctx, u=u: self._job(ctx, u) for u in todo]

    def _job(self, ctx, u):
        try:
            bridge.start_run(ctx)
            # each page remembers only its own screenshots, so the result does not depend on which
            # browser captured which page
            home_mobile.reset_memory()
            info_pages.reset_memory()
            if not getattr(ctx, "ee_ready", False):  # once per browser
                home_mobile.register_popup_handlers(ctx.page)
                ctx.ee_ready = True
            self._capture(ctx, u)
        except bridge.Stop as stop:
            if stop.reason:
                raise stop.reason
            raise RunCancelled()

    def _capture(self, ctx, u):
        script = script_for(u)
        prefix, flow = FLOWS[script]
        bridge.start_page(u, prefix)
        bridge.log(f"--- {u['name']}: {u['url']} (script: {script.replace('_', ' ')})")
        before = ctx.shot_count
        try:
            for attempt in (1, 2):
                try:
                    _fresh_session(ctx.page)
                    flow(ctx.page, u)
                    if ctx.shot_count == before:
                        bridge.error("nothing was captured", RuntimeError("no screenshot was taken on this page"))
                except Exception as exc:  # one bad page must not stop the others
                    # EE's "Something's gone wrong" page usually goes away on a second visit
                    if attempt == 1 and ctx.shot_count == before and bridge.is_error_page(ctx.page):
                        bridge.log(f"EE showed its error page; opening {u['name']} again")
                        continue
                    bridge.error("page", exc)
                break
        finally:
            ctx.page.set_viewport_size({"width": 1440, "height": 900})
