"""Tapo UK store (https://uk.store.tapo.com/).

One part per URL, so several browsers can work at the same time. The home page has its own steps
(providers/tapo/home.py); any other page is captured as a whole, with everything opened.
"""
from urllib.parse import urlparse

from ..base import BaseProvider, RunCancelled
from . import home, sheets, tplink


class TapoProvider(BaseProvider):
    key = "tapo"
    sections = ["urls"]
    product_options = False      # no accordion / slider / check type columns
    product_export = True        # the "Export product details to CSV" setting
    sheet_lookup = True          # compare the sheet with an older one; look missing products up on tp-link.com
    # the store's offers pop-up is not shown to a browser that calls itself "HeadlessChrome"
    context_options = {"user_agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                      "(KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36")}

    def run(self, ctx, urls, options):
        for job in self.jobs(urls, options):
            job(ctx)

    def jobs(self, urls, options):
        if options.get("tplink_items"):     # products of an older sheet to look up on tp-link.com
            return [self._lookup_part(item) for item in options["tplink_items"]]
        if "urls" not in (options.get("sections") or self.sections):
            return []
        if options.get("only_urls"):      # retrying a product page that is not in the URL list
            todo = [{"name": u.rstrip("/").rsplit("/", 1)[-1], "url": u, "page_type": "standard"}
                    for u in options["only_urls"]]
        else:
            wanted = [n.strip().lower() for n in options.get("pages") or [] if n.strip()]
            todo = [u for u in urls if not wanted or u["name"].lower() in wanted]
        if options.get("limit"):
            todo = todo[: int(options["limit"])]
        parts = []
        for u in todo:
            part = lambda ctx, u=u: self._job(ctx, u)
            part.weight = self._weight(u)
            parts.append(part)
        return parts

    def _lookup_part(self, item):
        def part(ctx):
            ctx.stitch_tall = True      # a product page there is long too
            try:
                tplink.lookup(ctx, item)
            except RunCancelled:
                raise
            except Exception as exc:    # one bad product must not stop the others
                ctx.record_error(item[sheets.SKU], tplink.SECTION, exc)
        part.weight = 1
        return part

    @staticmethod
    def _weight(u):
        """Roughly how much longer this page takes than a plain one (for the progress bar)."""
        if not urlparse(u["url"]).path.strip("/"):
            return 4
        return {"collection_products": 50, "collection": 4}.get(u.get("page_type"), 1)

    def _job(self, ctx, u):
        path = urlparse(u["url"]).path.strip("/")
        ctx.log(f"--- {u['name']}: {u['url']} ({'home page' if not path else u.get('page_type') or 'page'})")
        before = ctx.shot_count
        ctx.stitch_tall = True      # product pages are far longer than Chrome can draw in one picture
        ctx.reveal_js = home.REVEAL_JS
        ctx.paste_frames = True     # product descriptions are frames from tp-link.com
        ctx.frame_hide_css = home.HEADER_HIDE_CSS
        try:
            if not path:
                home.homepage(ctx, u["url"])
            elif path.startswith("products/"):
                home.product_page(ctx, u["url"])
            elif u.get("page_type") == "collection":
                home.collection_page(ctx, u["url"])
            elif u.get("page_type") == "collection_products":
                home.collection_with_products(ctx, u["url"])
            else:
                home.standard_page(ctx, u["url"])
            if ctx.shot_count == before:
                raise RuntimeError("no screenshot was taken on this page")
        except RunCancelled:
            raise
        except Exception as exc:  # one bad page must not stop the others
            ctx.record_error(u["name"], "urls", exc, url=u["url"])
