import zlib
from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from api.biomarker_report_formatter import parse_biomarker_report_html
from api.pdf_generator import generate_biomarker_report_pdf
from core.models import BiomarkerReport, Client


SAMPLE_DELTA_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>Biomarker Delta Analysis &amp; Intervention Report</title>
<style>body { padding: 20px; }</style>
</head>
<body>
<div class="container">
    <h1>Biomarker Delta Analysis &amp; Intervention Report</h1>

    <h2>Testing Timeline (Ascending Order)</h2>
    <div class="timeline-card">
        <ul>
            <li><strong>Test 1 (t1):</strong> Order ORD-001 | Sample Collected: June 21, 2026</li>
            <li><strong>Test 2 (t2):</strong> Order ORD-006 | Sample Collected: July 9, 2026</li>
            <li><strong>Test 3 (t3):</strong> Order ORD-017 | Sample Collected: July 15, 2026</li>
        </ul>
    </div>

    <h2>Biomarker Delta Analysis</h2>
    <table>
        <thead>
            <tr>
                <th>Biomarker / Formula</th>
                <th>Test 1 (2026-06-21)</th>
                <th>Test 2 (2026-07-09)</th>
                <th>Test 3 (2026-07-15)</th>
                <th>Trajectory (&Delta;)</th>
                <th>Physiological Significance</th>
            </tr>
        </thead>
        <tbody>
            <tr>
                <td><strong>Lactate</strong><br><small>C<sub>3</sub>H<sub>6</sub>O<sub>3</sub> (m/z 89.02)</small></td>
                <td>138,483</td>
                <td>208,483</td>
                <td>770,386</td>
                <td><span class="badge trend-spike">Progressive Increase &rarr; High</span></td>
                <td>Shift toward anaerobic glycolysis &amp; elevated exertion.</td>
            </tr>
            <tr>
                <td><strong>Suberic Acid</strong><br><small>C<sub>8</sub>H<sub>14</sub>O<sub>5</sub></small></td>
                <td>33,529</td>
                <td>3,333</td>
                <td>0</td>
                <td><span class="badge trend-down">Complete Clearance (&darr;&darr;)</span></td>
                <td>Normalization of mitochondrial &beta;-oxidation and peroxisomal &omega;-oxidation.</td>
            </tr>
        </tbody>
    </table>

    <h2>Insights from Metabolomics Research</h2>
    <p>Correlating your response with clinical literature (<em>Guasch-Ferr&eacute; et al., 2018</em>):</p>
    <ul>
        <li><strong>Metabolic Adaptation:</strong> Complete resolution of suberic acid confirms clean mitochondrial capacity.</li>
    </ul>

    <h2>Weekly Diet Plan</h2>
    <table>
        <thead>
            <tr>
                <th>Day</th>
                <th>Breakfast</th>
                <th>Lunch</th>
                <th>Dinner</th>
                <th>Snacks</th>
                <th>Focus</th>
            </tr>
        </thead>
        <tbody>
            <tr>
                <td><strong>Monday</strong></td>
                <td>3 eggs and oats</td>
                <td>Grilled chicken &amp; quinoa</td>
                <td>Baked salmon &amp; sweet potato</td>
                <td>Greek yogurt</td>
                <td>High lean protein for recovery.</td>
            </tr>
        </tbody>
    </table>

    <h2>Weekly Exercise Plan</h2>
    <table>
        <thead>
            <tr>
                <th>Day</th>
                <th>Workout Focus</th>
                <th>Detailed Protocol</th>
                <th>Target Intensity &amp; Duration</th>
                <th>Rationale</th>
            </tr>
        </thead>
        <tbody>
            <tr>
                <td><strong>Monday</strong></td>
                <td>Lower Body Strength</td>
                <td>Squats (4x8), RDLs (3x10)</td>
                <td>RPE 7&ndash;8 | 45 mins</td>
                <td>Promotes lean tissue remodeling.</td>
            </tr>
        </tbody>
    </table>
</div>
</body>
</html>"""


def _extract_pdf_text(pdf_bytes: bytes) -> str:
    """Decompress FlateDecode streams in a SimplePDFBuilder PDF for content assertions."""
    chunks = []
    pos = 0
    while True:
        start = pdf_bytes.find(b"stream\n", pos)
        if start == -1:
            break
        end = pdf_bytes.find(b"\nendstream", start + 7)
        if end == -1:
            break
        raw = pdf_bytes[start + 7 : end]
        try:
            chunks.append(zlib.decompress(raw).decode("latin-1", errors="replace"))
        except zlib.error:
            chunks.append(raw.decode("latin-1", errors="replace"))
        pos = end + 10
    return "\n".join(chunks)


class BiomarkerReportFormatterTests(TestCase):
    def test_parses_timeline_delta_table_insights_and_plans(self):
        parsed = parse_biomarker_report_html(SAMPLE_DELTA_HTML)

        self.assertEqual(parsed["title"], "Biomarker Delta Analysis & Intervention Report")
        self.assertEqual(len(parsed["timeline"]), 3)
        self.assertEqual(parsed["timeline"][0]["label"], "Test 1 (t1)")
        self.assertIn("Order ORD-001", parsed["timeline"][0]["detail"])

        # Biomarker delta section extracted as structured biomarker rows
        self.assertEqual(len(parsed["deltas"]), 2)
        lactate = parsed["deltas"][0]
        self.assertEqual(lactate["name"], "Lactate")
        self.assertIn("C3H6O3", lactate["subtitle"])
        self.assertEqual(
            [r["value"] for r in lactate["readings"]],
            ["138,483", "208,483", "770,386"],
        )
        self.assertEqual(lactate["readings"][0]["label"], "Test 1 (2026-06-21)")
        self.assertEqual(lactate["trajectory"], "Progressive Increase -> High")
        self.assertEqual(lactate["tone"], "spike")
        self.assertIn("anaerobic glycolysis", lactate["significance"])

        suberic = parsed["deltas"][1]
        self.assertEqual(suberic["tone"], "down")
        self.assertIn("beta-oxidation", suberic["significance"])
        self.assertIn("omega-oxidation", suberic["significance"])

        # Insights section extracted cleanly
        self.assertTrue(len(parsed["insights"]) >= 1)
        self.assertEqual(parsed["insights"][0]["label"], "Metabolic Adaptation")

        # Diet and Exercise plan tables parsed into structured sections
        section_kinds = [s["kind"] for s in parsed["plan_sections"]]
        self.assertIn("diet", section_kinds)
        self.assertIn("exercise", section_kinds)
        diet_sec = next(s for s in parsed["plan_sections"] if s["kind"] == "diet")
        self.assertEqual(diet_sec["rows"][0]["day"], "Monday")
        self.assertEqual(diet_sec["rows"][0]["fields"][0]["label"], "Breakfast")

    def test_handles_plain_text_or_simple_html_fallback(self):
        parsed = parse_biomarker_report_html("<h1>Delta Analysis</h1><p>Metabolic biomarkers improved.</p>")
        self.assertEqual(parsed["title"], "Delta Analysis")
        self.assertEqual(parsed["deltas"], [])
        self.assertIn("Metabolic biomarkers improved.", parsed["summary_paragraphs"])

    def test_pdf_renders_decoded_headers_readings_and_no_raw_entities(self):
        user = User.objects.create_user(username="delta-pdf@example.com", password="OmiverSecure2026!")
        client = Client.objects.create(
            user=user,
            email="delta-pdf@example.com",
            first_name="Alex",
            last_name="Rivera",
        )
        report = BiomarkerReport.objects.create(
            client=client,
            report=SAMPLE_DELTA_HTML,
            test_ids=[1, 2, 3],
        )

        pdf_bytes = generate_biomarker_report_pdf(report)
        self.assertTrue(pdf_bytes.startswith(b"%PDF-1.4"))
        self.assertTrue(pdf_bytes.endswith(b"%%EOF\n"))

        text = _extract_pdf_text(pdf_bytes)
        self.assertIn("Lactate", text)
        self.assertIn("138,483", text)
        self.assertIn("770,386", text)
        self.assertIn("Suberic Acid", text)
        self.assertIn("beta-oxidation", text)
        self.assertIn("omega-oxidation", text)
        self.assertIn("Testing Timeline", text)
        self.assertIn("Weekly Diet Plan", text)
        self.assertIn("Weekly Exercise Plan", text)
        # No raw HTML entities leaked into PDF stream
        self.assertNotIn("&omega;", text)
        self.assertNotIn("&beta;", text)
        self.assertNotIn("&eacute;", text)
        self.assertNotIn("&rarr;", text)
        self.assertNotIn("&Delta;", text)

    def test_biomarker_reports_api_includes_parsed_report(self):
        user = User.objects.create_user(username="delta-api@example.com", password="OmiverSecure2026!")
        client = Client.objects.create(user=user, email="delta-api@example.com", first_name="Sam", last_name="Lee")
        report = BiomarkerReport.objects.create(client=client, report=SAMPLE_DELTA_HTML, test_ids=[1, 2, 3])

        api = APIClient()
        api.force_authenticate(user=user)
        res = api.get(f"/api/biomarker-reports?client_id={client.id}")

        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(len(res.data), 1)
        self.assertEqual(res.data[0]["primary_id"], report.primary_id)
        self.assertIn("parsed_report", res.data[0])
        self.assertEqual(len(res.data[0]["parsed_report"]["deltas"]), 2)
