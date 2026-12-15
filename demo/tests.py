from django.contrib.auth.models import User
from django.test import TestCase


class DemoClearClinicUITests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username="demo_viewer",
            email="demo_viewer@example.com",
            password="Password123!",
        )

    def _assert_clear_clinic_shell(self, response, path):
        self.assertEqual(response.status_code, 200, msg=f"{path} did not return 200")
        html = response.content.decode("utf-8")
        self.assertIn("site-header", html, msg=f"{path} missing shared Clear Clinic header")
        self.assertIn("site-footer", html, msg=f"{path} missing shared Clear Clinic footer")
        self.assertIn("Omiver, LLC", html, msg=f"{path} missing Omiver, LLC footer copy")
        self.assertIn("demo/demo.css", html, msg=f"{path} missing demo/demo.css")
        return html

    def test_public_demo_pages_use_clear_clinic_ui(self):
        for path in ("/demo/", "/demo/welcome", "/demo/welcome/0", "/demo/welcome/1", "/demo/welcome/2", "/login", "/demo/process"):
            html = self._assert_clear_clinic_shell(self.client.get(path), path)
            self.assertNotIn("Omiver Nutrition", html)

    def test_welcome_out_of_bounds_redirects_browser_and_htmx(self):
        res_browser = self.client.get("/demo/welcome/3")
        self.assertEqual(res_browser.status_code, 302)
        self.assertEqual(res_browser["Location"], "/login")

        res_htmx = self.client.get("/demo/welcome/3", HTTP_HX_REQUEST="true")
        self.assertEqual(res_htmx.status_code, 200)
        self.assertEqual(res_htmx["HX-Redirect"], "/login")

        res_prev = self.client.get("/demo/welcome/-1")
        self.assertEqual(res_prev.status_code, 302)
        self.assertEqual(res_prev["Location"], "/demo/")

    def test_select_and_profile_detail_render_distinct_fitness_and_nutrition_goals(self):
        self.client.force_login(self.user)
        select_html = self._assert_clear_clinic_shell(self.client.get("/demo/select"), "/demo/select")
        self.assertIn("Marcus Thompson", select_html)
        self.assertIn("Sofia Riviera", select_html)
        self.assertIn("Jackson Lee", select_html)

        detail_html = self._assert_clear_clinic_shell(
            self.client.get("/demo/profile_detail/0"),
            "/demo/profile_detail/0",
        )
        self.assertIn("Improve explosive speed and agility", detail_html)
        self.assertIn("Increase lean protein intake", detail_html)
        self.assertNotIn("background-color: #", detail_html)

        self.assertEqual(self.client.get("/demo/profile_detail/99").status_code, 404)

    def test_process_page_has_safe_default_dashboard_link_without_session(self):
        html = self._assert_clear_clinic_shell(self.client.get("/demo/process"), "/demo/process")
        self.assertIn('href="/dashboard/profile/0"', html)

    def test_legacy_register_page_still_renders(self):
        res = self.client.get("/register")
        self.assertEqual(res.status_code, 200)
