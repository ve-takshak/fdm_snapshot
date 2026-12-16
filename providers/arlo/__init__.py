"""Arlo UK (https://www.arlo.com/en_gb/home).

One part per URL. The site is behind a Cloudflare check that stops a hidden browser, so this provider is seeded with
the browser window shown (see providers/arlo/pages.py).
"""
from ..base import BaseProvider, RunCancelled
from . import pages


class ArloProvider(BaseProvider):
    key = "arlo"
    sections = ["urls"]
    product_options = False
    site_check = False           # Cloudflare answers that request with 403 while the site is fine
    product_export = True        # the "Export product details to CSV" setting
    campaign_label = "Text put in front of the Promotion column of that CSV (leave empty for none)"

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
        parts = []
        for u in todo:
            part = lambda ctx, u=u: self._job(ctx, u)
            part.weight = 8 if u.get("page_type") == "listing" else 1
            parts.append(part)
        return parts

    def _job(self, ctx, u):
        ctx.log(f"--- {u['name']}: {u['url']}")
        before = ctx.shot_count
        ctx.stitch_tall = True      # long pages: captured in slices and joined
        ctx.label_prefix = u["name"]    # "Service plans - main banner": the screenshot says which page it is from
        try:
            if u.get("page_type") == "plans":
                pages.plans_page(ctx, u["url"])
            elif u.get("page_type") == "listing":
                pages.listing_page(ctx, u["url"])
            else:
                pages.standard_page(ctx, u["url"])
            if ctx.shot_count == before:
                raise RuntimeError("no screenshot was taken on this page")
        except RunCancelled:
            raise
        except Exception as exc:  # one bad page must not stop the others
            ctx.record_error(u["name"], "urls", exc, url=u["url"])
        finally:
            ctx.label_prefix = ""
