from pathlib import Path
from django.conf import settings
from django.test import TestCase
from django.utils import timezone
from core.models import Client, BiomarkerTest, BiomarkerReport

class BiomarkerModelTests(TestCase):
    def setUp(self):
        # Create a client if we need one
        self.client_user = Client.objects.create(
            email="testclient@example.com",
            first_name="Test",
            last_name="User",
            type="CLIENT"
        )

    def test_biomarker_test_with_client(self):
        """Verify BiomarkerTest can be created with a valid client."""
        test_run = BiomarkerTest.objects.create(
            client=self.client_user,
            recorded_at=timezone.now()
        )
        self.assertEqual(test_run.client, self.client_user)
        self.assertIn(str(self.client_user), str(test_run))

    def test_biomarker_test_without_client_optional(self):
        """Verify client is optional on BiomarkerTest (null=True)."""
        test_run = BiomarkerTest.objects.create(
            client=None,
            recorded_at=timezone.now()
        )
        self.assertIsNone(test_run.client)
        self.assertIn("Unknown", str(test_run))

    def test_biomarker_report_creation(self):
        """Verify BiomarkerReport can be created with client and test_ids list."""
        test_run1 = BiomarkerTest.objects.create(
            client=self.client_user,
            recorded_at=timezone.now()
        )
        test_run2 = BiomarkerTest.objects.create(
            client=self.client_user,
            recorded_at=timezone.now()
        )

        report = BiomarkerReport.objects.create(
            client=self.client_user,
            report="Patient has excellent vitamin D levels, but cholesterol is slightly elevated.",
            test_ids=[test_run1.id, test_run2.id]
        )

        self.assertEqual(report.client, self.client_user)
        self.assertEqual(report.test_ids, [test_run1.id, test_run2.id])
        self.assertIn("excellent vitamin D", report.report)
        self.assertIn(f"Report {report.primary_id}", str(report))


class LegalEntityCopyTests(TestCase):
    def test_public_pages_use_omiver_llc_not_omiver_nutrition(self):
        for path in ("/", "/terms", "/privacy"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200, msg=f"Failed to load {path}")
            body = response.content.decode("utf-8")
            self.assertIn("Omiver, LLC", body, msg=f"{path} missing Omiver, LLC")
            self.assertNotIn(
                "omiver nutrition",
                body.lower(),
                msg=f"{path} still mentions Omiver Nutrition",
            )


class ParagraphTypographyConsistencyTests(TestCase):
    def test_public_site_paragraphs_share_uniform_body_font_size(self):
        base = Path(settings.BASE_DIR) / "core" / "static" / "core"
        site_css = (base / "site.css").read_text(encoding="utf-8")
        legal_css = (base / "legal" / "style.css").read_text(encoding="utf-8")

        self.assertIn("--fs-lede: var(--fs-body);", site_css)
        self.assertIn(".benefit p { font-size: var(--fs-body);", site_css)
        self.assertIn(".hero .lede { margin-top: 24px; font-size: var(--fs-body);", site_css)
        self.assertIn(".split-copy .lede { margin-top: 18px; font-size: var(--fs-body);", site_css)
        self.assertIn(".platform .lede { margin: 18px auto 0; font-size: var(--fs-body);", site_css)
        self.assertNotIn(".legal-tldr-card p {\n  font-size: var(--fs-small);", legal_css)
        self.assertIn(".legal-callout-card p { font-size: var(--fs-body);", legal_css)
