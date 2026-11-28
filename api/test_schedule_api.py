from unittest.mock import patch

from django.test import TestCase

from api.llm_engine import generate_structured_plan
from core.models import Client, ExercisePlan, MealPlan


class WeeklyPlanEngineTests(TestCase):
    def test_models_store_weekly_schedule_json(self):
        client = Client.objects.create(email="sched-model@example.com")
        mp = MealPlan.objects.create(
            client=client,
            meals="[]",
            weekly_schedule={"version": 2, "days": []},
        )
        ep = ExercisePlan.objects.create(
            client=client,
            weekly_schedule={"version": 2, "days": []},
        )
        mp.refresh_from_db()
        ep.refresh_from_db()
        self.assertEqual(mp.weekly_schedule["version"], 2)
        self.assertEqual(ep.weekly_schedule["version"], 2)

    def test_generate_structured_plan_weekly_fallback(self):
        profile = {
            "weight": 165,
            "height": 68,
            "age": 30,
            "gender": "female",
            "fitness_goal": "fat loss",
            "exercise_days_per_week": 3,
            "dietary_preferences": "vegetarian",
        }
        with patch("api.llm_engine.call_llm_json", return_value=None), \
             patch("api.llm_engine.LLM_SERVICE_URL", ""):
            plan = generate_structured_plan(profile, [], [], weekly=True)
        days = plan["dietary_recommendations"]["weekly_meal_plan"]
        workouts = plan["exercise_recommendations"]["weekly_exercise_plan"]
        self.assertEqual(len(days), 7)
        self.assertEqual(len(days[0]["meals"]), 4)
        self.assertEqual(len(plan["dietary_recommendations"]["sample_meal_plan"]), 4)
        self.assertEqual(len(workouts), 7)
        self.assertEqual(sum(1 for w in workouts if w["focus"] != "Rest"), 3)
        first_meal = days[0]["meals"][0]
        for key in (
            "id", "meal", "title", "suggestion", "recipe_query",
            "prep_time_min", "servings", "estimated_calories",
            "macros", "ingredients", "steps",
        ):
            self.assertIn(key, first_meal)


import json
from django.contrib.auth.models import User
from django.utils import timezone
from rest_framework.test import APIClient
from core.models import Biomarker, BiomarkerResult, BiomarkerTest, Recommendation


class ScheduleApiTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="sched-user@example.com", password="OmiverSecure2026!")
        self.other_user = User.objects.create_user(username="sched-other@example.com", password="OmiverSecure2026!")
        self.client_obj = Client.objects.create(
            user=self.user,
            email=self.user.username,
            first_name="Alex",
            last_name="Rivera",
            type="INDIVIDUAL",
            gender="male",
            height=70,
            weight=175,
            fitness_goal="muscle",
            exercise_days_per_week=4,
            dietary_preferences="high protein",
            allergies="peanuts",
        )
        self.other_client = Client.objects.create(
            user=self.other_user,
            email=self.other_user.username,
            first_name="Sam",
            last_name="Lee",
            type="INDIVIDUAL",
        )
        self.api = APIClient()
        self.api.force_authenticate(user=self.user)
        self.other_api = APIClient()
        self.other_api.force_authenticate(user=self.other_user)

    def test_get_schedule_empty_returns_calibrated_goals_no_gate(self):
        resp = self.api.get(f"/api/schedule?client_id={self.client_obj.id}&week_key=2026-W48")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertFalse(data["has_schedule"])
        self.assertFalse(data["has_biomarkers"])
        self.assertEqual(data["week_key"], "2026-W48")
        self.assertGreater(data["dashboard_goals"]["target_calories"], 1200)
        self.assertIn("protein_g", data["dashboard_goals"]["macros"])

    def test_schedule_endpoints_enforce_ownership(self):
        r1 = self.other_api.get(f"/api/schedule?client_id={self.client_obj.id}")
        r2 = self.other_api.post("/api/schedule/generate", {"client_id": self.client_obj.id}, format="json")
        r3 = self.other_api.patch(
            "/api/schedule/completion",
            {"client_id": self.client_obj.id, "week_key": "2026-W48", "day": "Monday", "meal_id": "mon-breakfast", "completed": True},
            format="json",
        )
        # require_self_or_provider deliberately returns 404 to prevent client ID enumeration.
        self.assertEqual(r1.status_code, 404)
        self.assertEqual(r2.status_code, 404)
        self.assertEqual(r3.status_code, 404)

    def test_generate_schedule_succeeds_when_themealdb_fails(self):
        with patch("api.llm_engine.LLM_SERVICE_URL", ""), \
             patch("api.llm_engine.call_llm_json", return_value=None), \
             patch("api.recipe_api.requests.get", side_effect=ConnectionError("offline")):
            resp = self.api.post(
                "/api/schedule/generate",
                {"client_id": self.client_obj.id, "week_key": "2026-W48"},
                format="json",
            )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(len(data["days"]), 7)
        self.assertEqual(sum(len(d["meals"]) for d in data["days"]), 28)
        self.assertTrue(all(m.get("recipe") is None for d in data["days"] for m in d["meals"]))

    def test_generate_schedule_without_biomarkers_and_optional_flag(self):
        mock_recipe = {
            "provider": "themealdb",
            "external_id": "52960",
            "matched_title": "Salmon Salad",
            "image_url": "https://www.themealdb.com/images/media/meals/1549542994.jpg",
            "source_url": "https://example.com/salmon",
            "youtube_url": "",
            "area": "British",
            "category": "Seafood",
        }
        with patch("api.llm_engine.LLM_SERVICE_URL", ""), \
             patch("api.llm_engine.call_llm_json", return_value=None), \
             patch("api.recipe_api.search_recipe_for_meal", return_value=mock_recipe), \
             patch("api.recipe_api.enrich_weekly_meals", side_effect=lambda days, **kw: days):
            resp = self.api.post(
                "/api/schedule/generate",
                {"client_id": self.client_obj.id, "week_key": "2026-W48"},
                format="json",
            )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["has_schedule"])
        self.assertFalse(data["used_biomarkers"])
        self.assertEqual(len(data["days"]), 7)
        self.assertEqual(len(data["days"][0]["meals"]), 4)
        self.assertIsNotNone(data["days"][0]["workout"])

        # Now add a BiomarkerTest with a DRAFT recommendation (NOT approved) — still ungated!
        bm = Biomarker.objects.create(name="LDL Cholesterol", category="CARDIOVASCULAR", range_min=0, range_max=100, unit="mg/dL")
        test = BiomarkerTest.objects.create(client=self.client_obj, recorded_at=timezone.now())
        BiomarkerResult.objects.create(test=test, biomarker=bm, value=145.0, status="HIGH")
        Recommendation.objects.create(client=self.client_obj, biomarker_test=test, status="DRAFT", doctor_notes="Private draft note")

        with patch("api.llm_engine.LLM_SERVICE_URL", ""), \
             patch("api.llm_engine.call_llm_json", return_value=None), \
             patch("api.recipe_api.enrich_weekly_meals", side_effect=lambda days, **kw: days):
            resp_with_bm = self.api.post(
                "/api/schedule/generate",
                {"client_id": self.client_obj.id, "include_biomarkers": True, "week_key": "2026-W48"},
                format="json",
            )
            resp_without_bm = self.api.post(
                "/api/schedule/generate",
                {"client_id": self.client_obj.id, "include_biomarkers": False, "week_key": "2026-W48"},
                format="json",
            )
        self.assertEqual(resp_with_bm.status_code, 200)
        self.assertTrue(resp_with_bm.json()["used_biomarkers"])
        self.assertTrue(resp_with_bm.json()["has_biomarkers"])
        self.assertEqual(resp_without_bm.status_code, 200)
        self.assertFalse(resp_without_bm.json()["used_biomarkers"])

    def test_generate_preserves_legacy_meal_plan_endpoint(self):
        with patch("api.llm_engine.LLM_SERVICE_URL", ""), \
             patch("api.llm_engine.call_llm_json", return_value=None), \
             patch("api.recipe_api.enrich_weekly_meals", side_effect=lambda days, **kw: days):
            gen = self.api.post("/api/schedule/generate", {"client_id": self.client_obj.id}, format="json")
        self.assertEqual(gen.status_code, 200)
        legacy = self.api.get(f"/api/mealPlan?client_id={self.client_obj.id}")
        self.assertEqual(legacy.status_code, 200)
        rows = legacy.json()
        self.assertGreaterEqual(len(rows), 1)
        parsed = json.loads(rows[0]["meals"])
        self.assertIsInstance(parsed, list)
        self.assertEqual(len(parsed), 4)

    def test_reprompt_weekly_day_meal_updates_single_slot_and_enriches(self):
        with patch("api.llm_engine.LLM_SERVICE_URL", ""), \
             patch("api.llm_engine.call_llm_json", return_value=None), \
             patch("api.recipe_api.enrich_weekly_meals", side_effect=lambda days, **kw: days):
            gen = self.api.post(
                "/api/schedule/generate",
                {"client_id": self.client_obj.id, "week_key": "2026-W48"},
                format="json",
            ).json()
        mp_id = gen["meal_plan_id"]
        mock_recipe = {
            "provider": "themealdb",
            "external_id": "52999",
            "matched_title": "Tofu Stir Fry",
            "image_url": "https://www.themealdb.com/images/media/meals/tofu.jpg",
            "source_url": "https://example.com/tofu",
            "youtube_url": "",
            "area": "Asian",
            "category": "Vegetarian",
        }
        fake_reprompt = {
            "meal": "Dinner",
            "title": "Ginger Tofu Stir-Fry",
            "suggestion": "Crispy tofu with bok choy and ginger",
            "recipe_query": "Tofu",
            "prep_time_min": 20,
            "servings": 1,
            "estimated_calories": 580,
            "macros": {"protein_g": 38, "carb_g": 52, "fat_g": 18},
            "ingredients": [{"item": "Firm tofu", "amount": "6 oz"}],
            "steps": ["Stir-fry tofu and bok choy."],
        }
        with patch("api.llm_engine.LLM_SERVICE_URL", ""), \
             patch("api.llm_engine.call_llm_json", return_value=fake_reprompt), \
             patch("api.recipe_api.search_recipe_for_meal", return_value=mock_recipe):
            resp = self.api.post(
                f"/api/mealPlan/{mp_id}/reprompt",
                {"day": "Wednesday", "meal_type": "Dinner", "instruction": "Tofu stir fry", "week_key": "2026-W48"},
                format="json",
            )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["day"], "Wednesday")
        self.assertEqual(body["updated_meal"]["title"], "Ginger Tofu Stir-Fry")
        self.assertEqual(body["updated_meal"]["recipe"]["external_id"], "52999")
        wed = next(d for d in body["schedule"]["days"] if d["day"] == "Wednesday")
        wed_dinner = next(m for m in wed["meals"] if m["meal"] == "Dinner")
        self.assertEqual(wed_dinner["title"], "Ginger Tofu Stir-Fry")

    def test_completion_toggle_and_iso_week_rollover(self):
        with patch("api.llm_engine.LLM_SERVICE_URL", ""), \
             patch("api.llm_engine.call_llm_json", return_value=None), \
             patch("api.recipe_api.enrich_weekly_meals", side_effect=lambda days, **kw: days):
            gen = self.api.post(
                "/api/schedule/generate",
                {"client_id": self.client_obj.id, "week_key": "2026-W48"},
                format="json",
            ).json()

        r_meal = self.api.patch(
            "/api/schedule/completion",
            {
                "client_id": self.client_obj.id,
                "meal_plan_id": gen["meal_plan_id"],
                "week_key": "2026-W48",
                "day": "Monday",
                "meal_id": "mon-breakfast",
                "completed": True,
            },
            format="json",
        )
        self.assertEqual(r_meal.status_code, 200)
        r_workout = self.api.patch(
            "/api/schedule/completion",
            {
                "client_id": self.client_obj.id,
                "exercise_plan_id": gen["exercise_plan_id"],
                "week_key": "2026-W48",
                "day": "Monday",
                "workout": True,
                "completed": True,
            },
            format="json",
        )
        self.assertEqual(r_workout.status_code, 200)

        w48 = self.api.get(f"/api/schedule?client_id={self.client_obj.id}&week_key=2026-W48").json()
        mon48 = w48["days"][0]
        self.assertTrue(mon48["meals"][0]["completed"])
        self.assertTrue(mon48["workout"]["completed"])

        # Next calendar week starts fresh automatically
        w49 = self.api.get(f"/api/schedule?client_id={self.client_obj.id}&week_key=2026-W49").json()
        mon49 = w49["days"][0]
        self.assertFalse(mon49["meals"][0]["completed"])
        self.assertFalse(mon49["workout"]["completed"])


    def test_weekly_generation_avoids_llm_timeout_cascade_and_handles_malformed_macros(self):
        # 1. When LLM_SERVICE_URL /api/generate-plan fails, do NOT re-call /api/llm/json
        called_urls = []

        def fake_post(url, *args, **kwargs):
            called_urls.append(url)
            raise TimeoutError("upstream timeout")

        with patch("api.llm_engine.LLM_SERVICE_URL", "http://llm:8501"), \
             patch("api.llm_engine.OPENAI_API_KEY", None), \
             patch("api.llm_engine.GEMINI_API_KEY", None), \
             patch("api.llm_engine.requests.post", side_effect=fake_post):
            plan = generate_structured_plan(
                {"weight": 170, "height": 70, "age": 30, "gender": "male", "dietary_preferences": "pescatarian, dairy-free", "allergies": "nuts, shellfish"},
                [],
                [],
                weekly=True,
            )
        self.assertEqual(len(called_urls), 1)
        self.assertTrue(called_urls[0].endswith("/api/generate-plan"))

        # Check fallback respects pescatarian + dairy-free + nut/shellfish allergies
        all_text = " ".join(
            f"{m['title']} {m['suggestion']} {' '.join(i['item'] for i in m['ingredients'])}"
            for d in plan["dietary_recommendations"]["weekly_meal_plan"]
            for m in d["meals"]
        ).lower()
        for forbidden in ("chicken", "turkey", "beef", "steak", "shrimp", "walnut", "almond", "pistachio", "yogurt", "feta", "parmesan", "cottage cheese"):
            self.assertNotIn(forbidden, all_text)

        # 2. Malformed string macros ("35g", "N/A") and explicit null exercise_recommendations
        bad_llm_json = {
            "dietary_recommendations": {
                "summary": "Ok",
                "weekly_meal_plan": [
                    {
                        "day": "Monday",
                        "meals": [
                            {
                                "meal": "Breakfast",
                                "title": "Oats",
                                "estimated_calories": "450 kcal",
                                "macros": {"protein_g": "30g", "carb_g": "N/A", "fat_g": "12g"},
                            }
                        ],
                    }
                ],
            },
            "exercise_recommendations": None,
        }
        with patch("api.llm_engine.LLM_SERVICE_URL", ""), \
             patch("api.llm_engine.call_llm_json", return_value=bad_llm_json):
            plan2 = generate_structured_plan({"weight": 170, "height": 70, "age": 30, "gender": "male"}, [], [], weekly=True)
        b = plan2["dietary_recommendations"]["weekly_meal_plan"][0]["meals"][0]
        self.assertEqual(b["macros"]["protein_g"], 30)
        self.assertEqual(len(plan2["exercise_recommendations"]["weekly_exercise_plan"]), 7)

    def test_generate_schedule_truncates_long_frequency_and_passes_approved_notes(self):
        Recommendation.objects.create(
            client=self.client_obj,
            status="APPROVED",
            doctor_notes="Keep sodium under 2000mg.",
        )
        long_freq = "4 to 5 structured sessions per week combining Zone 2 cardio, progressive compound resistance training, and daily mobility work"
        self.assertGreater(len(long_freq), 100)
        captured = {}

        def fake_gen(profile, abnormal, all_m, user_role="regular", doctor_feedback=None, weekly=False):
            captured["doctor_feedback"] = doctor_feedback
            plan = generate_structured_plan(profile, abnormal, all_m, user_role=user_role, doctor_feedback=doctor_feedback, weekly=True)
            plan["exercise_recommendations"]["frequency"] = long_freq
            return plan

        with patch("api.llm_engine.LLM_SERVICE_URL", ""), \
             patch("api.llm_engine.call_llm_json", return_value=None), \
             patch("api.llm_engine.generate_structured_plan", side_effect=fake_gen), \
             patch("api.recipe_api.enrich_weekly_meals", side_effect=lambda days, **kw: days):
            resp = self.api.post("/api/schedule/generate", {"client_id": self.client_obj.id}, format="json")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(captured["doctor_feedback"], "Keep sodium under 2000mg.")
        ep = ExercisePlan.objects.get(pk=resp.json()["exercise_plan_id"])
        self.assertLessEqual(len(ep.frequency), 100)
