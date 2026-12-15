from django.test import TestCase


class DashboardClearClinicUITests(TestCase):
    def _assert_clear_clinic_dashboard(self, response, path):
        self.assertEqual(response.status_code, 200, msg=f"{path} did not return 200")
        html = response.content.decode("utf-8")
        self.assertIn("core/site.css", html, msg=f"{path} missing core/site.css")
        self.assertIn("dashboard/clear_clinic.css", html, msg=f"{path} missing dashboard/clear_clinic.css")
        self.assertIn("dash-topbar", html, msg=f"{path} missing Clear Clinic topbar")
        self.assertIn("dash-sidebar", html, msg=f"{path} missing Clear Clinic sidebar")
        self.assertNotIn("cdn.tailwindcss.com", html, msg=f"{path} should not load Tailwind CDN")
        return html

    def test_dashboard_root_redirects_to_default_profile(self):
        res = self.client.get("/dashboard/")
        self.assertEqual(res.status_code, 302)
        self.assertEqual(res["Location"], "/dashboard/profile/0")

    def test_all_three_demo_profiles_render_clear_clinic_dashboard_and_biomarkers(self):
        expected_names = ["Marcus Thompson", "Sofia Riviera", "Jackson Lee"]
        for uid, name in enumerate(expected_names):
            html = self._assert_clear_clinic_dashboard(
                self.client.get(f"/dashboard/profile/{uid}"),
                f"/dashboard/profile/{uid}",
            )
            self.assertIn(name, html)
            self.assertIn("Biomarker Overview", html)
            self.assertIn("dash-marker-card", html)
            # Dead HTMX endpoints removed
            self.assertNotIn('hx-get="/meal-plan"', html)
            self.assertNotIn('hx-get="/exercise-plan"', html)
            self.assertNotIn('hx-get="/progress-data"', html)

        self.assertEqual(self.client.get("/dashboard/profile/99").status_code, 404)

    def test_plans_clients_support_settings_and_chatbot_pages(self):
        plans_html = self._assert_clear_clinic_dashboard(
            self.client.get("/dashboard/plans/0"),
            "/dashboard/plans/0",
        )
        self.assertIn("Recommended Weekly Training Plan", plans_html)
        self.assertIn("Recommended Weekly Meal Plan", plans_html)
        self.assertEqual(self.client.get("/dashboard/plans/99").status_code, 404)

        clients_html = self._assert_clear_clinic_dashboard(
            self.client.get("/dashboard/clients"),
            "/dashboard/clients",
        )
        self.assertIn("Marcus Thompson", clients_html)
        self.assertNotIn('hx-get="/api/clients"', clients_html)

        support_html = self._assert_clear_clinic_dashboard(
            self.client.get("/dashboard/support"),
            "/dashboard/support",
        )
        self.assertIn("Meal Plan Feedback", support_html)
        self.assertIn('hx-swap="innerHTML"', support_html)

        ticket_res = self.client.get("/dashboard/ticket_detail_partial/0")
        self.assertEqual(ticket_res.status_code, 200)
        self.assertIn("Meal Plan Feedback", ticket_res.content.decode("utf-8"))
        self.assertEqual(self.client.get("/dashboard/ticket_detail_partial/99").status_code, 404)

        settings_html = self._assert_clear_clinic_dashboard(
            self.client.get("/dashboard/settings"),
            "/dashboard/settings",
        )
        self.assertIn("Account Settings", settings_html)

        chatbot_res = self.client.get("/dashboard/chatbot")
        self.assertEqual(chatbot_res.status_code, 200)
        self.assertIn("Omiver AI Wellness Assistant", chatbot_res.content.decode("utf-8"))
