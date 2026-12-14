"""Vodafone (https://www.vodafone.co.uk/).

Every URL of the list has a page type (db.EE_PAGE_TYPES, the same four as EE). "Product page" is the
phone journey. For the other types the URL picks what is done on the page; a page it does not know
gets the general capture.
"""
from urllib.parse import urlparse

from ..base import BaseProvider, RunCancelled
from . import bridge, mobile, sim_info

# accordions that only allow one item open at a time on the phone lists
_LIST_ACCORDIONS = ["frequently asked", "faq", "legal", "small print", "terms and conditions"]
_LIST_OPTIONS = {"load_all": True, "accordions_one_by_one": _LIST_ACCORDIONS, "no_loose_banners": True}
# "Product list" addresses of one brand: reached from the phone list by its logo, then Condition: New
_BRANDS = ("apple", "samsung", "google", "honor")


def _path(url):
    return urlparse(url).path.rstrip("/").lower()


# "Standard" pages that need their own steps: path -> (file name, options)
STANDARD_PAGES = {
    "/mobile/deals-and-offers": ("deals_and_offers", {"no_loose_banners": True}),
    "/mobile": ("mobile", {"no_loose_banners": True}),
}
for _name, _url, _options in sim_info.PAGES:
    if not (_options.get("sim_plans") or _options.get("basics_plans")):
        STANDARD_PAGES.setdefault(_path(_url), (_name, _options))


def script_for(u):
    """(script, file name, options) for this row of the URL list."""
    page_type = u.get("page_type")
    path = _path(u["url"])
    if page_type == "product":
        return "phone", "phone", {}
    if page_type == "sim_only":
        if path.endswith("/vodafone-basics"):
            return "basics", "vodafone_basics", {}
        return "sim_plans", "best_sim_only_deals", {}
    if page_type == "list":
        last = path.rsplit("/", 1)[-1]
        if path.startswith("/mobile/pay-monthly-contracts/") and last in _BRANDS:
            return "brand_list", last, dict(_LIST_OPTIONS, brand=last, condition="new")
        return "product_list", "phone_list", dict(_LIST_OPTIONS)
    if not path:
        return "homepage", "homepage", {}
    name, options = STANDARD_PAGES.get(path, ("page", {}))
    return "standard", name, dict(options)


def _phone(page, u):
    # the URL's own Colour replaces the default
    colour = (u.get("colour") or "").strip()
    if (u.get("storage") or "").strip():
        bridge.log("Storage is not chosen on Vodafone phone pages; the page's default is captured")
    mobile.product_journey(page, u["url"], colour or "Black")


def _sim_plans(page, u, plans_option, plans_name):
    """The page itself, then every plan on it through to its basket."""
    sim_info.capture(page, u["url"], {})
    bridge.run_state.name = plans_name
    sim_info.capture(page, u["url"], {plans_option: True})


def _capture(page, u, script, options):
    if script == "homepage":
        mobile.homepage(page, u["url"])
    elif script == "phone":
        _phone(page, u)
    elif script == "sim_plans":
        bridge.run_state.sim_url = u["url"]
        _sim_plans(page, u, "sim_plans", "sim_plans")
    elif script == "basics":
        bridge.run_state.basics_url = u["url"]
        _sim_plans(page, u, "basics_plans", "basics_plans")
    elif script == "brand_list":
        sim_info.capture(page, mobile.PAYM_URL, options)
    else:
        sim_info.capture(page, u["url"], options)


def _fresh_session(page):
    """Forget cookies, storage and the basket, so one page's journey can't affect the next."""
    page.goto("about:blank")
    page.context.clear_cookies()
    session = page.context.new_cdp_session(page)
    session.send("Storage.clearDataForOrigin", {"origin": "https://www.vodafone.co.uk", "storageTypes": "all"})
    session.detach()


class VodafoneProvider(BaseProvider):
    key = "vodafone"
    sections = ["urls"]          # no separate homepage / menu / banner switches: they are part of the pages
    product_options = False      # no accordion / slider / check type columns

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
        script, prefix, options = script_for(u)
        try:
            bridge.start_page(ctx, u, prefix)
            if not getattr(ctx, "vodafone_ready", False):  # once per browser
                mobile.register_popup_handlers(ctx.page)
                ctx.vodafone_ready = True
            bridge.log(f"--- {u['name']}: {u['url']} (script: {script.replace('_', ' ')})")
            before = ctx.shot_count
            try:
                # the main menu only shows on a wide window
                ctx.page.set_viewport_size({"width": 1920, "height": 1080})
                _fresh_session(ctx.page)
                _capture(ctx.page, u, script, options)
                if ctx.shot_count == before:
                    bridge.error("page", RuntimeError("no screenshot was taken on this page"))
            except Exception as exc:  # one bad page must not stop the others
                bridge.error("page", exc)
            finally:
                ctx.page.set_viewport_size({"width": 1440, "height": 900})
        except bridge.Stop as stop:
            if stop.reason:
                raise stop.reason
            raise RunCancelled()
