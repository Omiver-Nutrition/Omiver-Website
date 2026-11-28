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
