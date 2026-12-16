"""Apple UK (https://www.apple.com/uk/). One part per URL (see providers/apple/pages.py)."""
from ..base import BaseProvider, RunCancelled
from . import pages


class AppleProvider(BaseProvider):
    key = "apple"
    sections = ["urls"]
    product_options = False
    product_export = True        # the "Export product details to CSV" setting
    campaign_label = "Text for the Promotion column of that CSV (leave empty for none)"

    def run(self, ctx, urls, options):
        for job in self.jobs(urls, options):
            job(ctx)

    def jobs(self, urls, options):
        if "urls" not in (options.get("sections") or self.sections):
            return []
        wanted = [n.strip().lower() for n in options.get("pages") or [] if n.strip()]
        todo = [u for u in urls if not wanted or u["name"].lower() in wanted]
        if options.get("limit"):
            todo = todo[: int(options["limit"])]
        # All the listings are one part, run in order in one browser: a product that is on two of them is photographed
        # under the first one only, and the sheet comes out in the order of the screenshots.
        parts, listings = [], []
        for u in todo:
            if u.get("page_type") != "listing":
                parts.append(lambda ctx, u=u: self._job(ctx, u, set()))
            else:
                if not listings:
                    part = lambda ctx: self._listings(ctx, listings)
                    parts.append(part)
                listings.append(u)
        if listings:
            part.weight = 8 * len(listings)
        return parts

    def _listings(self, ctx, listings):
        taken = set()
        for u in listings:
            self._job(ctx, u, taken)

    def _job(self, ctx, u, taken):
        ctx.log(f"--- {u['name']}: {u['url']}")
        before = ctx.shot_count
        ctx.stitch_tall = True
        ctx.label_prefix = u["name"]
        try:
            if u.get("page_type") == "listing":
                pages.listing_page(ctx, u["url"], u["name"], taken)
            else:
                pages.standard_page(ctx, u["url"], with_sliders=u.get("page_type") == "sliders")
            if ctx.shot_count == before:
                raise RuntimeError("no screenshot was taken on this page")
        except RunCancelled:
            raise
        except Exception as exc:  # one bad page must not stop the others
            ctx.record_error(u["name"], "urls", exc, url=u["url"])
        finally:
            ctx.label_prefix = ""
