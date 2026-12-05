from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from core.models import Client, DietLog, ExerciseLog, MealPlan


class ProviderFoodDiaryApiTests(TestCase):
    def setUp(self):
        self.provider_user = User.objects.create_user(
            username="nutri-diary@example.com",
            email="nutri-diary@example.com",
            password="OmiverSecure2026!",
        )
        self.provider = Client.objects.create(
            user=self.provider_user,
            email="nutri-diary@example.com",
            first_name="Dr",
            last_name="Nutri",
            type="PROVIDER",
        )

        self.other_provider_user = User.objects.create_user(
            username="other-nutri@example.com",
            email="other-nutri@example.com",
            password="OmiverSecure2026!",
        )
        self.other_provider = Client.objects.create(
            user=self.other_provider_user,
            email="other-nutri@example.com",
            first_name="Other",
            last_name="Provider",
            type="PROVIDER",
        )

        self.patient_user = User.objects.create_user(
            username="diary-patient@example.com",
            email="diary-patient@example.com",
            password="OmiverSecure2026!",
        )
        self.patient = Client.objects.create(
            user=self.patient_user,
            email="diary-patient@example.com",
            first_name="Maya",
            last_name="Lin",
            type="INDIVIDUAL",
            referred_by=self.provider,
            dietary_preferences="Mediterranean",
        )

        self.no_plan_patient = Client.objects.create(
            email="noplan-patient@example.com",
            first_name="Liam",
            last_name="Chen",
            type="INDIVIDUAL",
            referred_by=self.provider,
        )

        # Create multiple DietLog & ExerciseLog rows to verify history ordering & limit
        self.diet_logs = [
            DietLog.objects.create(client=self.patient, recall=f"Meal log entry #{i}")
            for i in range(1, 13)
        ]
        self.exercise_logs = [
            ExerciseLog.objects.create(client=self.patient, recall=f"Exercise log #{i}")
            for i in range(1, 4)
        ]

        # Build current ISO week key and a MealPlan with weekly_schedule + 3 of 4 meals completed
        now = timezone.now()
        year, week, _ = now.isocalendar()
        self.week_key = f"{year}-W{week:02d}"

        MealPlan.objects.create(
            client=self.patient,
            meals="[]",
            weekly_schedule={
                "version": 1,
                "dashboard_goals": {
                    "target_calories": 1850,
                    "macros": {"protein_g": 135, "carb_g": 195, "fat_g": 60},
                },
                "days": [
                    {
                        "day": "Monday",
                        "meals": [
                            {"id": "mon-b", "meal": "Breakfast", "title": "Oats", "estimated_calories": 450},
                            {"id": "mon-l", "meal": "Lunch", "title": "Salmon Bowl", "estimated_calories": 650},
                        ],
                    },
                    {
                        "day": "Tuesday",
                        "meals": [
                            {"id": "tue-b", "meal": "Breakfast", "title": "Omelette", "estimated_calories": 420},
                            {"id": "tue-d", "meal": "Dinner", "title": "Chicken Quinoa", "estimated_calories": 600},
                        ],
                    },
                ],
                "completions": {
                    self.week_key: {
                        "mon-b": True,
                        "mon-l": True,
                        "tue-b": True,
                        "tue-d": False,
                    }
                },
            },
        )

        self.provider_api = APIClient()
        self.provider_api.force_authenticate(user=self.provider_user)

        self.other_provider_api = APIClient()
        self.other_provider_api.force_authenticate(user=self.other_provider_user)

        self.patient_api = APIClient()
        self.patient_api.force_authenticate(user=self.patient_user)

    def test_provider_patients_includes_diary_history_and_weekly_adherence(self):
        res = self.provider_api.get(f"/api/provider/patients?client_id={self.provider.id}")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(len(res.data), 2)

        by_id = {row["id"]: row for row in res.data}
        maya = by_id[self.patient.id]
        liam = by_id[self.no_plan_patient.id]

        # Diet & exercise log histories capped at 10 newest entries with required keys
        self.assertEqual(len(maya["diet_logs"]), 10)
        self.assertEqual(maya["diet_logs"][0]["recall"], "Meal log entry #12")
        self.assertIn("recorded_at", maya["diet_logs"][0])
        self.assertEqual(len(maya["exercise_logs"]), 3)
        self.assertEqual(maya["exercise_logs"][0]["recall"], "Exercise log #3")

        # Weekly adherence summary for Maya (3 / 4 = 75%)
        self.assertEqual(
            maya["weekly_adherence"],
            {
                "has_schedule": True,
                "meals_completed": 3,
                "meals_total": 4,
                "adherence_pct": 75,
                "target_calories": 1850,
            },
        )

        # Weekly adherence fallback for patient without any weekly schedule
        self.assertEqual(
            liam["weekly_adherence"],
            {
                "has_schedule": False,
                "meals_completed": 0,
                "meals_total": 0,
                "adherence_pct": 0,
                "target_calories": None,
            },
        )

    def test_referred_provider_can_read_patient_food_diary_schedule(self):
        res = self.provider_api.get(
            f"/api/schedule?client_id={self.patient.id}&week_key={self.week_key}"
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertTrue(res.data["has_schedule"])
        self.assertEqual(len(res.data["days"]), 2)
        self.assertTrue(res.data["days"][0]["meals"][0]["completed"])
        self.assertFalse(res.data["days"][1]["meals"][1]["completed"])

        # Unrelated provider cannot read another provider's patient diary (404 per authz convention)
        blocked = self.other_provider_api.get(
            f"/api/schedule?client_id={self.patient.id}&week_key={self.week_key}"
        )
        self.assertEqual(blocked.status_code, status.HTTP_404_NOT_FOUND)

    def test_individual_cannot_list_provider_patients(self):
        res = self.patient_api.get(f"/api/provider/patients?client_id={self.patient.id}")
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
