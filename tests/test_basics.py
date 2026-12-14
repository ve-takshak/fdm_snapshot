"""Offline checks: seeding, URL editing and routes. Run: .venv\\Scripts\\python -m unittest discover tests"""
import io
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import db  # noqa: E402


class BasicsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        db.DATA_DIR = cls.tmp
        db.DB_PATH = os.path.join(cls.tmp, "test.db")
        db.SCREENSHOT_DIR = os.path.join(cls.tmp, "shots")
        db.init_db()
        import app as app_module
        cls.client = app_module.app.test_client()

    def test_tesco_is_seeded_with_urls(self):
        with db.get_db() as conn:
            p = conn.execute("SELECT * FROM providers WHERE key='tesco'").fetchone()
            urls = conn.execute("SELECT name, url FROM provider_urls WHERE provider_id=?", (p["id"],)).fetchall()
        self.assertEqual(p["base_url"], "https://www.tescomobile.com/")
        self.assertEqual(len(urls), 24)
        self.assertTrue(all(u["url"].startswith("https://") for u in urls))
        self.assertIn("Shop page", [u["name"] for u in urls])  # sheet had no URL; fallback filled it in

    def test_no_address_or_postcode_tables(self):
        with db.get_db() as conn:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertFalse({"addresses", "postcodes"} & tables)

    def test_run_can_be_named_and_renamed(self):
        with db.get_db() as conn:
            pid = conn.execute("SELECT id FROM providers WHERE key='tesco'").fetchone()["id"]
            run_id = conn.execute("INSERT INTO runs (provider_id, started_at, status, folder) VALUES (?,?,?,?)",
                                  (pid, db.utcnow(), "done", "x/tesco")).lastrowid
        try:
            self.client.post(f"/runs/{run_id}/rename", data={"run_name": "  iPhone 17   check "})
            for path in (f"/runs/{run_id}", "/runs", "/", "/provider/tesco"):
                self.assertIn("iPhone 17 check", self.client.get(path).get_data(as_text=True), path)
        finally:
            with db.get_db() as conn:
                conn.execute("DELETE FROM runs WHERE id=?", (run_id,))

    def test_browsers_per_run_setting(self):
        with db.get_db() as conn:
            self.assertEqual(db.get_browser_count(conn), 2)  # default
        page = self.client.get("/settings").get_data(as_text=True)
        self.assertIn("Browsers per run", page)
        self.assertIn('href="/settings"', self.client.get("/").get_data(as_text=True))
        try:
            for sent, saved in (("4", 4), ("1", 1), ("5", 5), ("0", 1), ("99", 5), ("abc", 2)):
                self.client.post("/settings", data={"browsers": sent})
                with db.get_db() as conn:
                    self.assertEqual(db.get_browser_count(conn), saved, sent)
        finally:
            with db.get_db() as conn:
                conn.execute("DELETE FROM app_settings")

    def test_start_form_can_override_browsers_for_one_run(self):
        import runner
        seen = []
        real = runner.start_run
        runner.start_run = lambda pid, options=None, name="": seen.append(options) or 1
        try:
            page = self.client.get("/provider/vodafone").get_data(as_text=True)
            self.assertIn('name="browsers"', page)
            self.assertIn("Default (2)", page)
            for key in ("tesco", "ee", "vodafone"):
                for sent, expect in (("", None), ("4", 4), ("99", 5), ("0", 1)):
                    seen.clear()
                    self.client.post("/start", data={"provider": key, "sec_urls": "1", "sec_products": "1",
                                                     "sec_homepage": "1", "browsers": sent})
                    self.assertTrue(seen, (key, sent))
                    self.assertEqual(seen[0].get("browsers"), expect, (key, sent))
            with db.get_db() as conn:
                self.assertEqual(db.get_browser_count(conn), 2)  # Settings value untouched
        finally:
            runner.start_run = real

    def test_numbers_stay_in_list_order_while_browsers_work(self):
        import runner
        conn = db.connect()
        try:
            conn.execute("INSERT INTO runs (provider_id, started_at, status, folder, options, run_date, pid) "
                         "VALUES (1,'x','running','t/x','{}','2026-01-01',0)")
            run_id = conn.execute("SELECT MAX(id) FROM runs").fetchone()[0]
            taken = []
            # page 1 is slow: browser B finishes pages 2 and 3 first
            for job in (1, 2, 1, 0, 0, 2):
                cur = conn.execute("INSERT INTO screenshots (run_id, seq, filename, created_at) VALUES (?,?,?,'x')",
                                   (run_id, len(taken) + 1, f"{len(taken)+1:03d}_a.png"))
                taken.append((job, cur.lastrowid, None))
                runner._number_live(conn, taken, 0)
            rows = conn.execute("SELECT id, seq FROM screenshots WHERE run_id=? ORDER BY seq", (run_id,)).fetchall()
            order = [next(t[0] for t in taken if t[1] == r["id"]) for r in rows]
            self.assertEqual(order, [0, 0, 1, 1, 2, 2])
            self.assertEqual([r["seq"] for r in rows], [1, 2, 3, 4, 5, 6])
        finally:
            conn.execute("DELETE FROM runs WHERE id=?", (run_id,))
            conn.commit()
            conn.close()

    def test_runs_split_into_one_part_per_page(self):
        from providers import get_provider
        urls = [{"name": "A", "url": "https://x/a", "page_type": "standard"},
                {"name": "B", "url": "https://x/b", "page_type": "standard"}]
        options = {"base_url": "https://x/"}
        self.assertEqual(len(get_provider("tesco").jobs(urls, options)), 3)  # homepage + 2 pages
        self.assertEqual(len(get_provider("ee").jobs(urls, options)), 2)

    def test_ee_is_a_separate_provider(self):
        with db.get_db() as conn:
            p = conn.execute("SELECT * FROM providers WHERE key='ee'").fetchone()
            rows = db.get_urls(conn, p["id"])
            groups = [r["name"] for r in conn.execute(
                "SELECT name FROM url_groups WHERE provider_id=? ORDER BY sort_order", (p["id"],))]
        self.assertEqual(p["name"], "EE Limited")
        self.assertEqual(groups, ["General", "Shop & Products"])
        self.assertTrue(all(r["page_type"] in db.EE_PAGE_TYPES for r in rows))
        ee = self.client.get("/provider/ee").get_data(as_text=True)
        tesco = self.client.get("/provider/tesco").get_data(as_text=True)
        self.assertIn("Product list", ee)
        self.assertNotIn("Product list", tesco)
        self.assertNotIn("Pay as you go SIM</option>", ee)
        self.assertIn(".product-col { display: none; }", ee)
        self.assertNotIn(".product-col { display: none; }", tesco)
        self.assertIn("Pay as you go SIM", tesco)

    def test_ee_url_picks_the_script(self):
        from providers.ee import FLOWS, LIST_PAGES, STANDARD_PAGES, script_for
        self.assertLessEqual(set(STANDARD_PAGES.values()) | set(LIST_PAGES.values()), set(FLOWS))
        seed = next(s for s in db.PROVIDER_SEEDS if s["key"] == "ee")
        scripts = {name: script_for({"url": url, "page_type": page_type})
                   for rows in seed["groups"].values() for name, url, page_type in rows}
        self.assertEqual(scripts, {
            "Homepage": "homepage", "Mobile page": "mobile", "EE One": "ee_one", "SIM only contracts": "sim_only",
            "Safer SIMs": "safer_sims", "Pay as you go SIM only": "plan_tabs", "Data SIM": "length_tabs",
            "Plans and packs": "full_page", "International calls": "accordions", "Roaming help": "help_hub",
            "Why EE": "banners", "Inclusive extras": "full_page", "Free SIM": "full_page",
            "Student Beans offer": "offers_box", "Call abroad help": "full_page", "Travel eSIM UK": "full_page",
            "iPhone 17 (256GB)": "phone", "Pay as you go phones": "product_list",
            "Sim free mobile phones": "product_list", "Wearables": "wearables",
            "Smartwatches without data": "product_list", "Tablets": "tablets"})

    def test_ee_old_page_types_are_converted(self):
        old = {"ee_phone": "product", "ee_sim_only": "sim_only", "ee_gallery": "list", "ee_wearables": "list",
               "ee_brand_gallery": "list", "ee_homepage": "standard", "ee_one": "standard"}
        with db.get_db() as conn:
            pid = conn.execute("SELECT id FROM providers WHERE key='ee'").fetchone()["id"]
            ids = {conn.execute("INSERT INTO provider_urls (provider_id, name, url, page_type, enabled) "
                                "VALUES (?,?,?,?,0)", (pid, k, f"https://ee.co.uk/{k}", k)).lastrowid: new
                   for k, new in old.items()}
        try:
            db.init_db()
            with db.get_db() as conn:
                for uid, new in ids.items():
                    row = conn.execute("SELECT page_type FROM provider_urls WHERE id=?", (uid,)).fetchone()
                    self.assertEqual(row["page_type"], new)
        finally:
            with db.get_db() as conn:
                for uid in ids:
                    conn.execute("DELETE FROM provider_urls WHERE id=?", (uid,))

    def test_ee_screenshots_are_named_like_tesco(self):
        from providers.ee import bridge
        bridge.start_page({"name": "iPhone 17 (256GB)", "page_type": "product"}, "phone_journey")
        self.assertEqual(bridge.describe("phone_journey_12m_upfront_30"),
                         ("iPhone 17 (256GB) 12 months upfront £30", "upfront"))
        self.assertEqual(bridge.describe("phone_journey_basket"), ("iPhone 17 (256GB) basket", "basket"))
        bridge.start_page({"name": "Homepage", "page_type": "standard"}, "homepage")
        self.assertEqual(bridge.describe("homepage"), ("homepage", "homepage"))
        self.assertEqual(bridge.describe("homepage_banner_02"), ("homepage banner 1 slide 2", "banners"))
        self.assertEqual(bridge.describe("homepage_menu_02_sim_only"), ("menu SIM only", "menu"))

    def test_vodafone_urls_pick_the_script(self):
        from providers.vodafone import script_for
        seed = next(s for s in db.PROVIDER_SEEDS if s["key"] == "vodafone")
        scripts = {name: script_for({"url": url, "page_type": page_type})
                   for rows in seed["groups"].values() for name, url, page_type in rows}
        self.assertEqual(scripts["Homepage"][0], "homepage")
        self.assertEqual(scripts["iPhone 17"][0], "phone")
        self.assertEqual(scripts["Galaxy S26"][0], "phone")
        self.assertEqual(scripts["Best SIM only deals"][0], "sim_plans")
        self.assertEqual(scripts["Vodafone Basics"][0], "basics")
        self.assertEqual(scripts["Pay monthly phones"][0], "product_list")
        self.assertEqual(scripts["Samsung phones"][2]["brand"], "samsung")
        # every standard page of the list has its own steps; none falls back to the general capture
        self.assertNotIn("page", [prefix for _, prefix, _ in scripts.values()])

    def test_vodafone_is_a_separate_provider(self):
        from providers import get_provider
        with db.get_db() as conn:
            p = conn.execute("SELECT * FROM providers WHERE key='vodafone'").fetchone()
            rows = db.get_urls(conn, p["id"])
        self.assertEqual(p["name"], "Vodafone")
        self.assertEqual(len(get_provider("vodafone").jobs([dict(r) for r in rows], {})), len(rows))
        self.assertTrue(all(r["page_type"] in db.page_types("vodafone") for r in rows))
        page = self.client.get("/provider/vodafone").get_data(as_text=True)
        self.assertIn("Product list", page)
        self.assertNotIn("Pay as you go SIM</option>", page)
        sample = self.client.get("/provider/vodafone/urls/sample.csv")
        self.assertEqual(sample.status_code, 200)
        self.assertIn("vodafone.co.uk", sample.get_data(as_text=True))

    def test_vodafone_screenshots_are_named_like_tesco(self):
        from providers.vodafone import bridge
        bridge.run_state.reset({"name": "iPhone 17", "url": "x"}, "phone")
        self.assertEqual(bridge.describe("build_your_plan_24_months_upfront_50"),
                         ("iPhone 17 build your plan 24 months upfront £50", "upfront"))
        self.assertEqual(bridge.describe("basket"), ("iPhone 17 basket", "basket"))
        bridge.run_state.reset({"name": "Homepage", "url": "x"}, "homepage")
        self.assertEqual(bridge.describe("homepage"), ("homepage", "homepage"))
        self.assertEqual(bridge.describe("homepage_banner_02"), ("homepage banner slide 2", "banners"))
        self.assertEqual(bridge.describe("homepage_menu_02_sim_only"), ("menu SIM only", "menu"))

    def test_pages_render(self):
        for path in ("/", "/provider/tesco", "/runs", "/gallery"):
            self.assertEqual(self.client.get(path).status_code, 200, path)
        self.assertEqual(self.client.get("/provider/nope").status_code, 404)

    def test_gallery_and_run_fancybox_rendering(self):
        with db.get_db() as conn:
            p = conn.execute("SELECT id FROM providers WHERE key='tesco'").fetchone()
            cur = conn.execute(
                "INSERT INTO runs (provider_id, started_at, status, folder, screenshot_count, error_count, run_date) "
                "VALUES (?, '2026-12-09T10:00:00Z', 'done', '2026-12-09/tesco', 2, 0, '2026-12-09')",
                (p["id"],),
            )
            run_id = cur.lastrowid
            conn.execute(
                "INSERT INTO screenshots (run_id, seq, filename, label, section, url, is_error, created_at) "
                "VALUES (?, 1, '001_homepage_homepage.png', 'homepage', 'homepage', 'https://www.tescomobile.com/', 0, '2026-12-09T10:00:01Z')",
                (run_id,),
            )
            conn.execute(
                "INSERT INTO screenshots (run_id, seq, filename, label, section, url, is_error, created_at) "
                "VALUES (?, 2, '002_urls_shop-page.png', 'Shop page', 'urls', 'https://www.tescomobile.com/shop', 0, '2026-12-09T10:00:02Z')",
                (run_id,),
            )

        try:
            run_resp = self.client.get(f"/runs/{run_id}")
            self.assertEqual(run_resp.status_code, 200)
            html = run_resp.get_data(as_text=True)
            self.assertIn("fancybox.umd.js", html)
            self.assertIn("fancybox.css", html)
            self.assertIn(f'data-fancybox="run-{run_id}"', html)
            self.assertIn("Shop page", html)
            self.assertIn('id="run-view-toggle"', html)
            self.assertIn('data-grid-id="gallery"', html)

            status_resp = self.client.get(f"/runs/{run_id}/status.json")
            self.assertEqual(status_resp.status_code, 200)
            payload = status_resp.get_json()
            self.assertEqual(len(payload["shots"]), 2)
            self.assertEqual(payload["shots"][1]["url"], "https://www.tescomobile.com/shop")

            gal_resp = self.client.get(f"/gallery?run_id={run_id}&section=urls&q=Shop")
            self.assertEqual(gal_resp.status_code, 200)
            gal_html = gal_resp.get_data(as_text=True)
            self.assertIn('data-fancybox="gallery"', gal_html)
            self.assertIn("002_urls_shop-page.png", gal_html)
            self.assertNotIn("001_homepage_homepage.png", gal_html)
            self.assertNotIn('class="shot-file"', gal_html)
            self.assertIn('id="gallery-view-toggle"', gal_html)
            self.assertIn('data-view="grid"', gal_html)
            self.assertIn('data-view="list"', gal_html)

            prov_resp = self.client.get("/provider/tesco")
            self.assertEqual(prov_resp.status_code, 200)
            self.assertIn("Latest screenshots", prov_resp.get_data(as_text=True))
        finally:
            with db.get_db() as conn:
                conn.execute("DELETE FROM runs WHERE id=?", (run_id,))

    def test_gallery_pagination_and_lazy_loading(self):
        with db.get_db() as conn:
            p = conn.execute("SELECT id FROM providers WHERE key='tesco'").fetchone()
            run_id = conn.execute(
                "INSERT INTO runs (provider_id, started_at, status, folder, screenshot_count, error_count, run_date) "
                "VALUES (?, '2026-12-09T11:00:00Z', 'done', '2026-12-09/tesco', 135, 0, '2026-12-09')",
                (p["id"],),
            ).lastrowid
            for i in range(1, 136):
                conn.execute(
                    "INSERT INTO screenshots (run_id, seq, filename, label, section, url, is_error, created_at) "
                    "VALUES (?, ?, ?, ?, 'urls', 'https://www.tescomobile.com/shop', 0, '2026-12-09T11:00:01Z')",
                    (run_id, i, f"{i:03d}_urls_page-{i}.png", f"Page {i}"),
                )

        try:
            p1 = self.client.get(f"/gallery?run_id={run_id}")
            self.assertEqual(p1.status_code, 200)
            html1 = p1.get_data(as_text=True)
            self.assertIn("Showing 1&ndash;120 of 135 screenshots", html1)
            self.assertIn("Page 1 of 2", html1)
            self.assertIn("data-src=", html1)
            self.assertIn("Page 120", html1)
            self.assertNotIn("Page 121", html1)
            for opt in ('<option value="120"', '<option value="180"', '<option value="240"'):
                self.assertIn(opt, html1)
            self.assertNotIn('<option value="60"', html1)

            p2 = self.client.get(f"/gallery?run_id={run_id}&page=2")
            self.assertEqual(p2.status_code, 200)
            html2 = p2.get_data(as_text=True)
            self.assertIn("Showing 121&ndash;135 of 135 screenshots", html2)
            self.assertIn("Page 121", html2)
            self.assertIn("Page 135", html2)

            p180 = self.client.get(f"/gallery?run_id={run_id}&per_page=180")
            self.assertEqual(p180.status_code, 200)
            self.assertIn("Showing 1&ndash;135 of 135 screenshots", p180.get_data(as_text=True))

            r1 = self.client.get(f"/runs/{run_id}")
            self.assertEqual(r1.status_code, 200)
            rhtml1 = r1.get_data(as_text=True)
            self.assertIn("Showing 1&ndash;120 of 135 screenshots", rhtml1)
            self.assertIn("Page 1 of 2", rhtml1)
            self.assertIn("Page 120", rhtml1)
            self.assertNotIn("Page 121", rhtml1)
            for opt in ('<option value="120"', '<option value="180"', '<option value="240"'):
                self.assertIn(opt, rhtml1)
            self.assertNotIn('<option value="60"', rhtml1)
            self.assertIn('data-pill-section="urls"', rhtml1)
            self.assertIn('<span class="pill-count">135</span>', rhtml1)

            r2 = self.client.get(f"/runs/{run_id}?page=2")
            self.assertEqual(r2.status_code, 200)
            rhtml2 = r2.get_data(as_text=True)
            self.assertIn("Showing 121&ndash;135 of 135 screenshots", rhtml2)
            self.assertIn("Page 121", rhtml2)
            self.assertIn("Page 135", rhtml2)

            r240 = self.client.get(f"/runs/{run_id}?per_page=240")
            self.assertEqual(r240.status_code, 200)
            self.assertIn("Showing 1&ndash;135 of 135 screenshots", r240.get_data(as_text=True))
        finally:
            with db.get_db() as conn:
                conn.execute("DELETE FROM runs WHERE id=?", (run_id,))

    # ---- URL list with groups -------------------------------------------
    def _tesco_id(self, conn):
        return conn.execute("SELECT id FROM providers WHERE key='tesco'").fetchone()["id"]

    def _new_group(self, name):
        with db.get_db() as conn:
            pid = self._tesco_id(conn)
            return conn.execute("INSERT INTO url_groups (provider_id, name, sort_order) VALUES (?,?,99)",
                                (pid, name)).lastrowid

    def _drop_group(self, gid):
        with db.get_db() as conn:
            conn.execute("DELETE FROM provider_urls WHERE group_id=?", (gid,))
            conn.execute("DELETE FROM url_groups WHERE id=?", (gid,))

    def _group_rows(self, gid):
        with db.get_db() as conn:
            return conn.execute("SELECT * FROM provider_urls WHERE group_id=? ORDER BY sort_order, id",
                                (gid,)).fetchall()

    def _save(self, groups, **extra):
        return self.client.post("/provider/tesco/urls/save", json=dict(groups=groups, **extra))

    @staticmethod
    def _row(name, url, uid=None, **flags):
        return dict({"id": uid, "name": name, "url": url, "enabled": True, "accordion": False, "colour": "", "storage": "",
                     "slider": False, "page_type": "standard"}, **flags)

    def test_seeded_urls_are_in_the_general_group(self):
        with db.get_db() as conn:
            pid = self._tesco_id(conn)
            gid = db.default_group_id(conn, pid)
            self.assertEqual(conn.execute("SELECT name FROM url_groups WHERE id=?", (gid,)).fetchone()[0], "General")
            self.assertTrue(all(u["group_id"] == gid for u in db.get_urls(conn, pid)))

    def test_save_new_group_order_move_and_delete(self):
        created = []
        try:
            resp = self._save([
                {"id": None, "name": "Test A", "enabled": True,
                 "rows": [self._row("One", "https://example.test/1"), self._row("Two", "https://example.test/2"),
                          self._row("", "")]},  # an empty new row is ignored
                {"id": None, "name": "Test B", "enabled": True, "rows": []},
            ])
            self.assertEqual(resp.status_code, 200, resp.get_json())
            with db.get_db() as conn:
                ids = {r["name"]: r["id"] for r in conn.execute("SELECT * FROM url_groups WHERE name LIKE 'Test %'")}
            a, b = ids["Test A"], ids["Test B"]
            created = [a, b]
            one, two = self._group_rows(a)
            self.assertEqual((one["name"], two["name"]), ("One", "Two"))

            # B goes above A, "Two" moves into B, "One" is edited
            resp = self._save([
                {"id": b, "name": "Test B", "enabled": True,
                 "rows": [self._row("Two", two["url"], two["id"], page_type="product", slider=True)]},
                {"id": a, "name": "Test A", "enabled": True, "rows": [self._row("One!", one["url"], one["id"])]},
            ])
            self.assertEqual(resp.status_code, 200, resp.get_json())
            with db.get_db() as conn:
                pid = self._tesco_id(conn)
                names = [u["name"] for u in db.get_urls(conn, pid) if u["group_id"] in created]
            self.assertEqual(names, ["Two", "One!"])
            moved = self._group_rows(b)[0]
            self.assertEqual((moved["page_type"], moved["slider_shots"], moved["accordion_shots"]), ("product", 1, 0))

            # a disabled group is not captured
            self._save([{"id": a, "name": "Test A", "enabled": False, "rows": []}])
            with db.get_db() as conn:
                enabled = [u["name"] for u in db.get_urls(conn, self._tesco_id(conn), enabled_only=True)]
            self.assertIn("Two", enabled)
            self.assertNotIn("One!", enabled)

            # a group with pages cannot be deleted; an emptied one can
            resp = self._save([], deleted_groups=[a])
            self.assertEqual(resp.status_code, 400)
            resp = self._save([], deleted_groups=[a], deleted_rows=[one["id"]])
            self.assertEqual(resp.status_code, 200)
            with db.get_db() as conn:
                self.assertIsNone(conn.execute("SELECT 1 FROM url_groups WHERE id=?", (a,)).fetchone())
        finally:
            for gid in created:
                self._drop_group(gid)

    def test_rejected_save_changes_nothing(self):
        gid = self._new_group("Keep")
        try:
            resp = self._save([{"id": gid, "name": "Renamed", "enabled": True,
                                "rows": [self._row("Fine", "https://example.test/ok"), self._row("No URL", "")]}])
            self.assertEqual(resp.status_code, 400)
            self.assertIn("both a page name and a URL", resp.get_json()["error"])
            with db.get_db() as conn:
                self.assertEqual(conn.execute("SELECT name FROM url_groups WHERE id=?", (gid,)).fetchone()[0], "Keep")
            self.assertEqual(self._group_rows(gid), [])
        finally:
            self._drop_group(gid)

    def _import(self, gid, filename, content, mode="add"):
        return self.client.post(f"/provider/tesco/groups/{gid}/import", follow_redirects=True,
                                content_type="multipart/form-data",
                                data={"mode": mode, "file": (io.BytesIO(content), filename)})

    def test_import_csv_add_and_replace(self):
        gid = self._new_group("Imported")
        try:
            sample = self.client.get("/provider/tesco/urls/sample.csv")
            self.assertEqual(sample.status_code, 200)
            self.assertIn("attachment", sample.headers["Content-Disposition"])
            html = self._import(gid, "sample.csv", sample.data).get_data(as_text=True)
            self.assertIn("3 URL(s) imported", html)  # the same URL in two colours is two rows
            self.assertEqual([(r["name"], r["page_type"], r["colour"], r["storage"]) for r in self._group_rows(gid)],
                             [("Shop Apple Products", "standard", "", ""),
                              ("iPhone 17 Black 256GB", "product", "Black", "256GB"),
                              ("iPhone 17 White 256GB", "product", "White", "256GB")])

            # adding again skips what is already there; a repeated line in the file counts once
            more = b"Page name,URL\r\nNew,https://example.test/n\r\nNew,https://example.test/n\r\n" \
                   b"Old,https://www.tescomobile.com/shop/pay-monthly?manufacturer=Apple\r\n"
            html = self._import(gid, "more.csv", more).get_data(as_text=True)
            self.assertIn("1 URL(s) imported", html)
            self.assertIn("2 duplicate row(s) skipped", html)
            self.assertEqual([r["name"] for r in self._group_rows(gid)][-1], "New")

            self._import(gid, "more.csv", more, mode="replace")
            self.assertEqual([r["name"] for r in self._group_rows(gid)], ["New", "Old"])
        finally:
            self._drop_group(gid)

    def test_import_excel_and_bad_files(self):
        import openpyxl
        gid = self._new_group("Excel")
        try:
            wb = openpyxl.Workbook()
            wb.active.append(["Page name", "URL", "Type", "Color", "Variant"])
            wb.active.append(["SIM", "https://example.test/sim", "SIM only", None, 128])
            buf = io.BytesIO()
            wb.save(buf)
            self._import(gid, "list.xlsx", buf.getvalue())
            self.assertEqual([(r["name"], r["page_type"], r["colour"], r["storage"]) for r in self._group_rows(gid)],
                             [("SIM", "sim_only", "", "128")])

            # a bad file imports nothing, even in replace mode
            for filename, content, message in (
                ("a.csv", b"Page name,URL\nGood,https://example.test/g\nBad,not-a-url\n", "Row 3"),
                ("b.csv", b"Product,Variant\nPixel,128GB\n", "column titles"),
                ("c.csv", b"Page name,URL,Type\nX,https://example.test/x,Phone\n", "unknown type"),
                ("d.xlsx", b"not excel", "could not be opened"),
                ("e.txt", b"hello", "Only .csv and .xlsx"),
                ("f.csv", b"", "empty"),
            ):
                html = self._import(gid, filename, content, mode="replace").get_data(as_text=True)
                self.assertIn("Nothing was imported", html, filename)
                self.assertIn(message, html, filename)
                self.assertEqual([r["name"] for r in self._group_rows(gid)], ["SIM"], filename)
        finally:
            self._drop_group(gid)

    def test_screenshot_route_blocks_path_escape(self):
        self.assertEqual(self.client.get("/shots/..%2fdb.py").status_code, 404)

    def test_payg_page_type_and_retry_step(self):
        self.assertIn("payg", db.PAGE_TYPES)
        with db.get_db() as conn:
            p = conn.execute("SELECT id FROM providers WHERE key='tesco'").fetchone()
            uid = conn.execute(
                "INSERT INTO provider_urls (provider_id, name, url, enabled, sort_order, page_type) "
                "VALUES (?, 'Temp PAYG', 'https://example.test/payg', 1, 999, 'payg')",
                (p["id"],),
            ).lastrowid
            run_id = conn.execute(
                "INSERT INTO runs (provider_id, started_at, status, folder, screenshot_count, error_count, run_date) "
                "VALUES (?, '2026-12-10T10:00:00Z', 'partial', '2026-12-10/tesco', 0, 1, '2026-12-10')",
                (p["id"],),
            ).lastrowid
            shot_id = conn.execute(
                "INSERT INTO screenshots (run_id, seq, filename, label, section, url, is_error, created_at) "
                "VALUES (?, 1, '', 'Temp PAYG [plan-10gb-data]', 'basket', 'https://example.test/payg', 1, '2026-12-10T10:00:01Z')",
                (run_id,),
            ).lastrowid
        import app as app_module
        calls = []
        orig_resume = app_module.runner.resume_run
        app_module.runner.resume_run = lambda rid, opts, drop_shot_id=None: calls.append((rid, opts, drop_shot_id))
        try:
            resp = self.client.post(f"/runs/{run_id}/retry", data={"shot_id": shot_id})
            self.assertEqual(resp.status_code, 302)
            self.assertEqual(calls, [(run_id, {"sections": ["urls"], "pages": ["Temp PAYG"], "steps": ["plan-10gb-data"]}, shot_id)])
        finally:
            app_module.runner.resume_run = orig_resume
            with db.get_db() as conn:
                conn.execute("DELETE FROM runs WHERE id=?", (run_id,))
                conn.execute("DELETE FROM provider_urls WHERE id=?", (uid,))

    def test_delete_single_and_selected_runs_removes_screenshots(self):
        def make_run(status, folder, filename):
            with db.get_db() as conn:
                p = conn.execute("SELECT id FROM providers WHERE key='tesco'").fetchone()
                rid = conn.execute(
                    "INSERT INTO runs (provider_id, started_at, status, folder, screenshot_count, error_count, run_date) "
                    "VALUES (?, '2026-12-10T12:00:00Z', ?, ?, 1, 0, '2026-12-10')",
                    (p["id"], status, folder),
                ).lastrowid
                conn.execute(
                    "INSERT INTO screenshots (run_id, seq, filename, label, section, url, is_error, created_at) "
                    "VALUES (?, 1, ?, 'Shot', 'urls', 'https://example.test/', 0, '2026-12-10T12:00:01Z')",
                    (rid, filename),
                )
            folder_path = os.path.join(db.SCREENSHOT_DIR, *folder.split("/"))
            os.makedirs(folder_path, exist_ok=True)
            img_path = os.path.join(folder_path, filename)
            with open(img_path, "wb") as f:
                f.write(b"fake-png")
            return rid, folder_path, img_path

        r1, dir1, img1 = make_run("done", "2026-12-10/del-1", "001_urls_a.png")
        r2, dir2, img2 = make_run("done", "2026-12-10/del-2", "001_urls_b.png")
        r3, dir3, img3 = make_run("done", "2026-12-10/del-3", "001_urls_c.png")
        r_active, dir_act, img_act = make_run("running", "2026-12-10/del-active", "001_urls_d.png")

        try:
            # Delete controls appear on dashboard, provider page, run detail, and history
            self.assertIn(f"/runs/{r1}/delete", self.client.get("/").get_data(as_text=True))
            self.assertIn(f"/runs/{r1}/delete", self.client.get("/provider/tesco").get_data(as_text=True))
            self.assertIn(f"/runs/{r1}/delete", self.client.get(f"/runs/{r1}").get_data(as_text=True))
            self.assertIn("/runs/delete-selected", self.client.get("/runs").get_data(as_text=True))

            # Single delete removes DB records and folder/images, honors safe local next
            resp1 = self.client.post(f"/runs/{r1}/delete", data={"next": "/provider/tesco#runs"})
            self.assertEqual(resp1.status_code, 302)
            self.assertTrue(resp1.headers["Location"].endswith("/provider/tesco#runs"))
            self.assertFalse(os.path.exists(img1))
            self.assertFalse(os.path.exists(dir1))

            # External next URL is ignored
            resp_ext = self.client.post(f"/runs/{r2}/delete", data={"next": "//evil.example/x"})
            self.assertEqual(resp_ext.status_code, 302)
            self.assertTrue(resp_ext.headers["Location"].endswith("/runs"))
            self.assertFalse(os.path.exists(img2))

            # Bulk delete deletes finished r3 and skips active r_active
            resp_bulk = self.client.post("/runs/delete-selected", data={"run_id": [str(r3), str(r_active)]})
            self.assertEqual(resp_bulk.status_code, 302)
            self.assertFalse(os.path.exists(img3))
            self.assertFalse(os.path.exists(dir3))
            self.assertTrue(os.path.exists(img_act))

            with db.get_db() as conn:
                for rid in (r1, r2, r3):
                    self.assertIsNone(conn.execute("SELECT 1 FROM runs WHERE id=?", (rid,)).fetchone())
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM screenshots WHERE run_id=?", (rid,)).fetchone()[0], 0)
                self.assertIsNotNone(conn.execute("SELECT 1 FROM runs WHERE id=?", (r_active,)).fetchone())
        finally:
            import shutil
            shutil.rmtree(dir_act, ignore_errors=True)
            with db.get_db() as conn:
                for rid in (r1, r2, r3, r_active):
                    conn.execute("DELETE FROM runs WHERE id=?", (rid,))

    def test_download_run_zip(self):
        import io
        import shutil
        import zipfile

        folder = "2026-12-10/zip-test"
        folder_path = os.path.join(db.SCREENSHOT_DIR, *folder.split("/"))
        os.makedirs(folder_path, exist_ok=True)
        with open(os.path.join(folder_path, "001_urls_a.png"), "wb") as f:
            f.write(b"png-bytes-1")
        with open(os.path.join(folder_path, "002_basket_b.png"), "wb") as f:
            f.write(b"png-bytes-2")

        with db.get_db() as conn:
            p = conn.execute("SELECT id FROM providers WHERE key='tesco'").fetchone()
            rid = conn.execute(
                "INSERT INTO runs (provider_id, started_at, status, folder, screenshot_count, error_count, run_date) "
                "VALUES (?, '2026-12-10T13:00:00Z', 'done', ?, 2, 0, '2026-12-10')",
                (p["id"], folder),
            ).lastrowid
            conn.execute(
                "INSERT INTO screenshots (run_id, seq, filename, label, section, url, is_error, created_at) "
                "VALUES (?, 1, '001_urls_a.png', 'A', 'urls', 'https://example.test/a', 0, '2026-12-10T13:00:01Z')",
                (rid,),
            )
            conn.execute(
                "INSERT INTO screenshots (run_id, seq, filename, label, section, url, is_error, created_at) "
                "VALUES (?, 2, '002_basket_b.png', 'B', 'basket', 'https://example.test/b', 0, '2026-12-10T13:00:02Z')",
                (rid,),
            )
            empty_rid = conn.execute(
                "INSERT INTO runs (provider_id, started_at, status, folder, screenshot_count, error_count, run_date) "
                "VALUES (?, '2026-12-10T13:05:00Z', 'failed', '2026-12-10/zip-empty', 0, 0, '2026-12-10')",
                (p["id"],),
            ).lastrowid

        try:
            detail_html = self.client.get(f"/runs/{rid}").get_data(as_text=True)
            self.assertIn(f"/runs/{rid}/download", detail_html)
            self.assertIn("Download ZIP", detail_html)

            resp = self.client.get(f"/runs/{rid}/download")
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.mimetype, "application/zip")
            self.assertIn(f"tesco-run-{rid}.zip", resp.headers.get("Content-Disposition", ""))
            with zipfile.ZipFile(io.BytesIO(resp.data)) as zf:
                self.assertEqual(zf.namelist(), ["001_urls_a.png", "002_basket_b.png"])
                self.assertEqual(zf.read("001_urls_a.png"), b"png-bytes-1")
                self.assertEqual(zf.read("002_basket_b.png"), b"png-bytes-2")

            empty_resp = self.client.get(f"/runs/{empty_rid}/download")
            self.assertEqual(empty_resp.status_code, 302)
            self.assertTrue(empty_resp.headers["Location"].endswith(f"/runs/{empty_rid}"))
            self.assertEqual(self.client.get("/runs/999999/download").status_code, 404)
        finally:
            shutil.rmtree(folder_path, ignore_errors=True)
            with db.get_db() as conn:
                conn.execute("DELETE FROM runs WHERE id IN (?, ?)", (rid, empty_rid))

    def test_thumbnails_pipeline_and_routes(self):
        import shutil
        from PIL import Image
        import thumbs

        folder = "2026-12-11/thumb-test"
        folder_path = os.path.join(db.SCREENSHOT_DIR, *folder.split("/"))
        os.makedirs(folder_path, exist_ok=True)
        src_path = os.path.join(folder_path, "001_urls_tall.png")
        Image.new("RGB", (800, 2000), color=(30, 90, 180)).save(src_path, format="PNG")

        try:
            # Before building: /thumb falls back to original PNG
            with self.client.get(f"/thumb/{folder}/001_urls_tall.png") as r_before:
                self.assertEqual(r_before.status_code, 200)
                self.assertEqual(r_before.mimetype, "image/png")

            st_before = self.client.get("/settings/thumbs/status.json").get_json()
            self.assertGreaterEqual(st_before["total_images"], 1)
            self.assertGreaterEqual(st_before["missing"], 1)

            settings_html = self.client.get("/settings").get_data(as_text=True)
            self.assertIn("Generate missing thumbnails", settings_html)
            self.assertIn('id="thumb-progress-fill"', settings_html)

            res = thumbs.build_missing()
            self.assertGreaterEqual(res["created"], 1)
            self.assertEqual(res["failed"], 0)
            self.assertEqual(res["missing"], 0)

            thumb_file = thumbs.thumb_path_for(folder_path, "001_urls_tall.png")
            self.assertTrue(os.path.isfile(thumb_file))
            self.assertTrue(os.path.isfile(os.path.join(folder_path, ".thumbs", ".done")))
            with Image.open(thumb_file) as im:
                self.assertEqual(im.format, "WEBP")
                self.assertEqual(im.size, (300, 255))

            # After building: /thumb serves WebP while /shots still serves original PNG
            with self.client.get(f"/thumb/{folder}/001_urls_tall.png") as r_after:
                self.assertEqual(r_after.status_code, 200)
                self.assertEqual(r_after.mimetype, "image/webp")
            with self.client.get(f"/shots/{folder}/001_urls_tall.png") as r_orig:
                self.assertEqual(r_orig.status_code, 200)
                self.assertEqual(r_orig.mimetype, "image/png")

            # Second run skips already-built thumbnails
            res2 = thumbs.build_missing()
            self.assertEqual(res2["created"], 0)

            start_resp = self.client.post("/settings/thumbs/start", headers={"X-Requested-With": "fetch"})
            self.assertEqual(start_resp.status_code, 200)
            self.assertIn("total_images", start_resp.get_json())
        finally:
            shutil.rmtree(folder_path, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
