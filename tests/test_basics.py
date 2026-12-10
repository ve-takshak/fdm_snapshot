"""Offline checks: seeding, URL editing and routes. Run: .venv\\Scripts\\python -m unittest discover tests"""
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
                "VALUES (?, '2026-12-09T11:00:00Z', 'done', '2026-12-09/tesco', 60, 0, '2026-12-09')",
                (p["id"],),
            ).lastrowid
            for i in range(1, 61):
                conn.execute(
                    "INSERT INTO screenshots (run_id, seq, filename, label, section, url, is_error, created_at) "
                    "VALUES (?, ?, ?, ?, 'urls', 'https://www.tescomobile.com/shop', 0, '2026-12-09T11:00:01Z')",
                    (run_id, i, f"{i:03d}_urls_page-{i}.png", f"Page {i}"),
                )

        try:
            p1 = self.client.get(f"/gallery?run_id={run_id}")
            self.assertEqual(p1.status_code, 200)
            html1 = p1.get_data(as_text=True)
            self.assertIn("Showing 1&ndash;50 of 60 screenshots", html1)
            self.assertIn("Page 1 of 2", html1)
            self.assertIn("data-src=", html1)
            self.assertIn("Page 50", html1)
            self.assertNotIn("Page 51", html1)
            self.assertNotIn('<option value="25"', html1)

            p2 = self.client.get(f"/gallery?run_id={run_id}&page=2")
            self.assertEqual(p2.status_code, 200)
            html2 = p2.get_data(as_text=True)
            self.assertIn("Showing 51&ndash;60 of 60 screenshots", html2)
            self.assertIn("Page 51", html2)
            self.assertIn("Page 60", html2)

            r1 = self.client.get(f"/runs/{run_id}")
            self.assertEqual(r1.status_code, 200)
            rhtml1 = r1.get_data(as_text=True)
            self.assertIn("Showing 1&ndash;50 of 60 screenshots", rhtml1)
            self.assertIn("Page 1 of 2", rhtml1)
            self.assertIn("Page 50", rhtml1)
            self.assertNotIn("Page 51", rhtml1)
            self.assertNotIn('<option value="25"', rhtml1)
            self.assertIn('data-pill-section="urls"', rhtml1)
            self.assertIn('<span class="pill-count">60</span>', rhtml1)

            r2 = self.client.get(f"/runs/{run_id}?page=2")
            self.assertEqual(r2.status_code, 200)
            rhtml2 = r2.get_data(as_text=True)
            self.assertIn("Showing 51&ndash;60 of 60 screenshots", rhtml2)
            self.assertIn("Page 51", rhtml2)
            self.assertIn("Page 60", rhtml2)
        finally:
            with db.get_db() as conn:
                conn.execute("DELETE FROM runs WHERE id=?", (run_id,))

    def test_add_edit_delete_url(self):
        self.client.post("/provider/tesco", data={"action": "add_url", "name": "Test page", "url": "https://example.test/a"})
        with db.get_db() as conn:
            row = conn.execute("SELECT * FROM provider_urls WHERE name='Test page'").fetchone()
        self.assertIsNotNone(row)
        self.client.post("/provider/tesco", data={"action": "save_url", "url_id": row["id"], "name": "Test page",
                                                  "url": "https://example.test/b"})  # enabled box unticked
        with db.get_db() as conn:
            row = conn.execute("SELECT * FROM provider_urls WHERE id=?", (row["id"],)).fetchone()
        self.assertEqual((row["url"], row["enabled"]), ("https://example.test/b", 0))
        self.client.post("/provider/tesco", data={"action": "delete_url", "url_id": row["id"]})
        with db.get_db() as conn:
            self.assertIsNone(conn.execute("SELECT 1 FROM provider_urls WHERE id=?", (row["id"],)).fetchone())

    def test_reorder_urls(self):
        with db.get_db() as conn:
            p = conn.execute("SELECT id FROM providers WHERE key='tesco'").fetchone()
            rows = conn.execute(
                "SELECT id FROM provider_urls WHERE provider_id=? ORDER BY sort_order, id", (p["id"],)
            ).fetchall()
        original = [r["id"] for r in rows]
        swapped = [original[1], original[0]] + original[2:]
        try:
            resp = self.client.post("/provider/tesco/urls/reorder", json={"order": swapped})
            self.assertEqual(resp.status_code, 200)
            self.assertTrue(resp.get_json()["ok"])
            with db.get_db() as conn:
                after = [r[0] for r in conn.execute(
                    "SELECT id FROM provider_urls WHERE provider_id=? ORDER BY sort_order, id", (p["id"],)
                ).fetchall()]
            self.assertEqual(after, swapped)

            bad = self.client.post("/provider/tesco/urls/reorder", json={"order": "nope"})
            self.assertEqual(bad.status_code, 400)
        finally:
            self.client.post("/provider/tesco/urls/reorder", json={"order": original})

    def test_bulk_save_urls_create_edit_and_order(self):
        with db.get_db() as conn:
            p = conn.execute("SELECT id FROM providers WHERE key='tesco'").fetchone()
            rows = conn.execute(
                "SELECT id, name, url, enabled FROM provider_urls WHERE provider_id=? ORDER BY sort_order, id",
                (p["id"],),
            ).fetchall()

        form = {"action": "save_urls", "url_id": [str(r["id"]) for r in rows]}
        for r in rows:
            form[f"name_{r['id']}"] = r["name"]
            form[f"url_{r['id']}"] = r["url"]
            if r["enabled"]:
                form[f"enabled_{r['id']}"] = "on"

        # Bulk-edit first two rows (uncheck row 0, rename row 1) and add 2 new rows in one submit
        r0, r1 = rows[0], rows[1]
        form.pop(f"enabled_{r0['id']}", None)
        form[f"name_{r1['id']}"] = "Edited Bulk Name"
        form["new_idx"] = ["0", "1"]
        form["new_name_0"] = "Bulk Created A"
        form["new_url_0"] = "https://example.test/bulk-a"
        form["new_enabled_0"] = "on"
        form["new_name_1"] = "Bulk Created B"
        form["new_url_1"] = "https://example.test/bulk-b"

        added_ids = []
        try:
            resp = self.client.post("/provider/tesco", data=form)
            self.assertEqual(resp.status_code, 302)
            self.assertTrue(resp.headers["Location"].endswith("#urls"))

            with db.get_db() as conn:
                u0 = conn.execute("SELECT enabled FROM provider_urls WHERE id=?", (r0["id"],)).fetchone()
                u1 = conn.execute("SELECT name FROM provider_urls WHERE id=?", (r1["id"],)).fetchone()
                created = conn.execute(
                    "SELECT id, name, url, enabled FROM provider_urls WHERE name IN ('Bulk Created A', 'Bulk Created B') ORDER BY sort_order"
                ).fetchall()
            self.assertEqual(u0["enabled"], 0)
            self.assertEqual(u1["name"], "Edited Bulk Name")
            self.assertEqual([(c["name"], c["url"], c["enabled"]) for c in created], [
                ("Bulk Created A", "https://example.test/bulk-a", 1),
                ("Bulk Created B", "https://example.test/bulk-b", 0),
            ])
            added_ids = [c["id"] for c in created]
        finally:
            with db.get_db() as conn:
                conn.execute("UPDATE provider_urls SET enabled=1 WHERE id=?", (r0["id"],))
                conn.execute("UPDATE provider_urls SET name=? WHERE id=?", (r1["name"], r1["id"]))
                for aid in added_ids:
                    conn.execute("DELETE FROM provider_urls WHERE id=?", (aid,))

    def test_accordion_and_slider_flags_save_per_url(self):
        with db.get_db() as conn:
            rows = conn.execute("SELECT id, name, url FROM provider_urls ORDER BY sort_order LIMIT 2").fetchall()
        a, b = rows
        self.assertEqual(self._flags(a["id"]), (1, 1))  # on by default
        form = {"action": "save_urls", "url_id": [str(a["id"]), str(b["id"])],
                f"name_{a['id']}": a["name"], f"url_{a['id']}": a["url"], f"enabled_{a['id']}": "on",
                f"name_{b['id']}": b["name"], f"url_{b['id']}": b["url"], f"enabled_{b['id']}": "on",
                f"accordion_{b['id']}": "on"}  # row a: both boxes off; row b: accordion on, slider off
        self.client.post("/provider/tesco", data=form)
        self.assertEqual(self._flags(a["id"]), (0, 0))
        self.assertEqual(self._flags(b["id"]), (1, 0))

    def _flags(self, url_id):
        with db.get_db() as conn:
            r = conn.execute("SELECT accordion_shots, slider_shots FROM provider_urls WHERE id=?", (url_id,)).fetchone()
        return (r["accordion_shots"], r["slider_shots"])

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


if __name__ == "__main__":
    unittest.main()
