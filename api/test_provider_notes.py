from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from core.models import Client


class ProviderNotesApiTests(TestCase):
    def setUp(self):
        self.provider_user = User.objects.create_user(
            username="notes_provider@example.com",
            email="notes_provider@example.com",
            password="Password123!",
        )
        self.provider = Client.objects.create(
            user=self.provider_user,
            email="notes_provider@example.com",
            first_name="Dr",
            last_name="House",
            type="PROVIDER",
        )
        self.provider_token = Token.objects.create(user=self.provider_user)

        self.other_provider_user = User.objects.create_user(
            username="other_notes_provider@example.com",
            email="other_notes_provider@example.com",
            password="Password123!",
        )
        self.other_provider = Client.objects.create(
            user=self.other_provider_user,
            email="other_notes_provider@example.com",
            first_name="Dr",
            last_name="Strange",
            type="PROVIDER",
        )
        self.other_provider_token = Token.objects.create(user=self.other_provider_user)

        self.patient_user = User.objects.create_user(
            username="notes_patient@example.com",
            email="notes_patient@example.com",
            password="Password123!",
        )
        self.patient = Client.objects.create(
            user=self.patient_user,
            email="notes_patient@example.com",
            first_name="Maya",
            last_name="Lin",
            type="INDIVIDUAL",
            referred_by=self.provider,
        )
        self.patient_token = Token.objects.create(user=self.patient_user)

        self.other_patient_user = User.objects.create_user(
            username="other_notes_patient@example.com",
            email="other_notes_patient@example.com",
            password="Password123!",
        )
        self.other_patient = Client.objects.create(
            user=self.other_patient_user,
            email="other_notes_patient@example.com",
            first_name="Eli",
            last_name="Vance",
            type="INDIVIDUAL",
            referred_by=self.other_provider,
        )

        self.api = APIClient()

    def _auth(self, token):
        self.api.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")

    def test_provider_can_create_list_filter_search_update_and_delete_notes(self):
        self._auth(self.provider_token)

        # Create a general note (not tied to a patient)
        res_general = self.api.post(
            "/api/provider/notes",
            {
                "title": "Clinic prep",
                "content": "Review iron deficiency protocol before Monday rounds.",
                "category": "GENERAL",
            },
            format="json",
        )
        self.assertEqual(res_general.status_code, 201)
        general_note = res_general.json()
        self.assertIsNone(general_note["patient"])
        self.assertIsNone(general_note["patient_name"])
        self.assertEqual(general_note["category"], "GENERAL")
        self.assertFalse(general_note["pinned"])

        # Create a pinned patient-linked note
        res_patient = self.api.post(
            "/api/provider/notes",
            {
                "patient_id": self.patient.id,
                "title": "Week 2 check-in",
                "content": "Ferritin trending up; keep spinach & lentils in rotation.",
                "category": "BIOMARKERS",
                "pinned": True,
            },
            format="json",
        )
        self.assertEqual(res_patient.status_code, 201)
        patient_note = res_patient.json()
        self.assertEqual(patient_note["patient"], self.patient.id)
        self.assertEqual(patient_note["patient_name"], "Maya Lin")
        self.assertTrue(patient_note["pinned"])

        # List all notes: pinned note should come first
        res_list = self.api.get("/api/provider/notes")
        self.assertEqual(res_list.status_code, 200)
        notes = res_list.json()
        self.assertEqual([n["id"] for n in notes], [patient_note["id"], general_note["id"]])

        # Filter by patient_id
        res_by_patient = self.api.get(f"/api/provider/notes?patient_id={self.patient.id}")
        self.assertEqual(res_by_patient.status_code, 200)
        self.assertEqual([n["id"] for n in res_by_patient.json()], [patient_note["id"]])

        # Filter general-only notes
        res_general_only = self.api.get("/api/provider/notes?patient_id=general")
        self.assertEqual(res_general_only.status_code, 200)
        self.assertEqual([n["id"] for n in res_general_only.json()], [general_note["id"]])

        # Filter by category
        res_cat = self.api.get("/api/provider/notes?category=BIOMARKERS")
        self.assertEqual(res_cat.status_code, 200)
        self.assertEqual([n["id"] for n in res_cat.json()], [patient_note["id"]])

        # Search encrypted text in title/content/patient_name
        res_search = self.api.get("/api/provider/notes?q=ferritin")
        self.assertEqual(res_search.status_code, 200)
        self.assertEqual([n["id"] for n in res_search.json()], [patient_note["id"]])

        # Provider patients list exposes accurate notes_count
        res_patients = self.api.get(f"/api/provider/patients?client_id={self.provider.id}")
        self.assertEqual(res_patients.status_code, 200)
        self.assertEqual(res_patients.json()[0]["notes_count"], 1)

        # Update note (unpin + edit content + change category)
        res_patch = self.api.patch(
            f"/api/provider/notes/{patient_note['id']}",
            {
                "content": "Ferritin stabilized; transition to maintenance nutrition plan.",
                "category": "NUTRITION",
                "pinned": False,
            },
            format="json",
        )
        self.assertEqual(res_patch.status_code, 200)
        patched = res_patch.json()
        self.assertEqual(patched["category"], "NUTRITION")
        self.assertFalse(patched["pinned"])
        self.assertIn("maintenance nutrition plan", patched["content"])

        # Delete note
        res_del = self.api.delete(f"/api/provider/notes/{general_note['id']}")
        self.assertEqual(res_del.status_code, 204)

        res_after = self.api.get("/api/provider/notes")
        self.assertEqual([n["id"] for n in res_after.json()], [patient_note["id"]])

    def test_validation_and_authorization_rules(self):
        # Unauthenticated rejected
        self.assertEqual(self.api.get("/api/provider/notes").status_code, 401)

        # Individual patient cannot use provider notes
        self._auth(self.patient_token)
        self.assertEqual(self.api.get("/api/provider/notes").status_code, 403)
        self.assertEqual(
            self.api.post("/api/provider/notes", {"content": "Nope"}, format="json").status_code,
            403,
        )

        # Blank content and invalid category rejected
        self._auth(self.provider_token)
        self.assertEqual(
            self.api.post("/api/provider/notes", {"content": "   "}, format="json").status_code,
            400,
        )
        self.assertEqual(
            self.api.post(
                "/api/provider/notes",
                {"content": "Valid body", "category": "INVALID_CAT"},
                format="json",
            ).status_code,
            400,
        )

        # Cannot attach note to another provider's patient
        res_unreferred = self.api.post(
            "/api/provider/notes",
            {"patient_id": self.other_patient.id, "content": "Cross-tenant attempt"},
            format="json",
        )
        self.assertEqual(res_unreferred.status_code, 404)

        # Create a note as provider 1, then ensure provider 2 cannot read/edit/delete it
        created = self.api.post(
            "/api/provider/notes",
            {"patient_id": self.patient.id, "content": "Private note"},
            format="json",
        ).json()

        self._auth(self.other_provider_token)
        self.assertEqual(self.api.get("/api/provider/notes").json(), [])
        self.assertEqual(
            self.api.patch(
                f"/api/provider/notes/{created['id']}",
                {"content": "Tampered"},
                format="json",
            ).status_code,
            404,
        )
        self.assertEqual(
            self.api.delete(f"/api/provider/notes/{created['id']}").status_code,
            404,
        )
