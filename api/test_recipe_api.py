import time
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from api import recipe_api

MOCK_SALMON = {
    "idMeal": "52960",
    "strMeal": "Salmon Avocado Salad",
    "strCategory": "Seafood",
    "strArea": "British",
    "strMealThumb": "https://www.themealdb.com/images/media/meals/1549542994.jpg",
    "strSource": "https://example.com/salmon-salad",
    "strYoutube": "https://www.youtube.com/watch?v=abc123",
    "strIngredient1": "Salmon",
    "strMeasure1": "200g",
    "strIngredient2": "Avocado",
    "strMeasure2": "1",
    "strInstructions": "Grill salmon.\nSlice avocado.\nToss together.",
}

MOCK_CHICKEN = {
    "idMeal": "52795",
    "strMeal": "Chicken Handi",
    "strCategory": "Chicken",
    "strArea": "Indian",
    "strMealThumb": "https://www.themealdb.com/images/media/meals/wyxwsp1486979827.jpg",
    "strSource": "https://example.com/chicken",
    "strYoutube": "",
    "strIngredient1": "Chicken",
    "strMeasure1": "500g",
    "strIngredient2": "Peanuts",
    "strMeasure2": "2 tbsp",
    "strInstructions": "Cook chicken.",
}

MOCK_UNRELATED = {
    "idMeal": "52800",
    "strMeal": "Chocolate Gateau",
    "strCategory": "Dessert",
    "strArea": "French",
    "strMealThumb": "https://www.themealdb.com/images/media/meals/cake.jpg",
    "strSource": "https://example.com/cake",
    "strYoutube": "",
    "strIngredient1": "Flour",
    "strMeasure1": "200g",
    "strInstructions": "Bake cake.",
}


class RecipeApiTests(SimpleTestCase):
    def setUp(self):
        recipe_api.clear_recipe_cache()

    def test_matches_relevant_meal_and_extracts_links(self):
        resp = MagicMock(status_code=200)
        resp.json.return_value = {"meals": [MOCK_UNRELATED, MOCK_SALMON]}
        with patch("api.recipe_api.requests.get", return_value=resp):
            rec = recipe_api.search_recipe_for_meal(
                {"title": "Grilled Salmon Avocado Salad", "recipe_query": "salmon"},
            )
        self.assertIsNotNone(rec)
        self.assertEqual(rec["provider"], "themealdb")
        self.assertEqual(rec["external_id"], "52960")
        self.assertEqual(rec["matched_title"], "Salmon Avocado Salad")
        self.assertEqual(rec["image_url"], MOCK_SALMON["strMealThumb"])
        self.assertEqual(rec["source_url"], MOCK_SALMON["strSource"])
        self.assertEqual(rec["youtube_url"], MOCK_SALMON["strYoutube"])

    def test_rejects_unrelated_candidate(self):
        resp = MagicMock(status_code=200)
        resp.json.return_value = {"meals": [MOCK_UNRELATED]}
        with patch("api.recipe_api.requests.get", return_value=resp):
            rec = recipe_api.search_recipe_for_meal(
                {"title": "Grilled Salmon Bowl", "recipe_query": "salmon"},
            )
        self.assertIsNone(rec)

    def test_rejects_diet_and_allergen_violations(self):
        resp = MagicMock(status_code=200)
        resp.json.return_value = {"meals": [MOCK_CHICKEN]}
        with patch("api.recipe_api.requests.get", return_value=resp):
            self.assertIsNone(
                recipe_api.search_recipe_for_meal(
                    {"title": "Chicken Handi", "recipe_query": "chicken"},
                    dietary_preferences="vegetarian",
                )
            )
            recipe_api.clear_recipe_cache()
            self.assertIsNone(
                recipe_api.search_recipe_for_meal(
                    {"title": "Chicken Handi", "recipe_query": "chicken"},
                    allergies="peanuts, shellfish",
                )
            )

    def test_caches_repeated_queries(self):
        resp = MagicMock(status_code=200)
        resp.json.return_value = {"meals": [MOCK_SALMON]}
        with patch("api.recipe_api.requests.get", return_value=resp) as mock_get:
            r1 = recipe_api.search_recipe_for_meal({"title": "Salmon Salad", "recipe_query": "salmon"})
            r2 = recipe_api.search_recipe_for_meal({"title": "Baked Salmon", "recipe_query": "salmon"})
        self.assertIsNotNone(r1)
        self.assertIsNotNone(r2)
        self.assertEqual(mock_get.call_count, 1)

    def test_timeout_and_budget_fail_open(self):
        def slow_get(*args, **kwargs):
            time.sleep(0.25)
            raise TimeoutError("timed out")

        days = [
            {
                "day": "Monday",
                "meals": [
                    {"id": "mon-b", "meal": "Breakfast", "title": "Oats", "recipe_query": "oats"},
                    {"id": "mon-l", "meal": "Lunch", "title": "Salmon", "recipe_query": "salmon"},
                ],
            }
        ]
        with patch("api.recipe_api.requests.get", side_effect=slow_get):
            enriched = recipe_api.enrich_weekly_meals(days, total_budget_seconds=0.1)
        self.assertEqual(len(enriched[0]["meals"]), 2)
        self.assertTrue(all(m.get("recipe") is None for m in enriched[0]["meals"]))

    def test_fills_missing_ingredients_and_steps_from_match(self):
        resp = MagicMock(status_code=200)
        resp.json.return_value = {"meals": [MOCK_SALMON]}
        days = [
            {
                "day": "Monday",
                "meals": [
                    {
                        "id": "mon-l",
                        "meal": "Lunch",
                        "title": "Salmon Avocado Salad",
                        "recipe_query": "salmon",
                        "ingredients": [],
                        "steps": [],
                    }
                ],
            }
        ]
        with patch("api.recipe_api.requests.get", return_value=resp):
            enriched = recipe_api.enrich_weekly_meals(days)
        meal = enriched[0]["meals"][0]
        self.assertIsNotNone(meal["recipe"])
        self.assertEqual(len(meal["ingredients"]), 2)
        self.assertEqual(meal["ingredients"][0]["item"], "Salmon")
        self.assertGreaterEqual(len(meal["steps"]), 2)


    def test_rejects_milk_wheat_fish_pasta_and_plurals_without_false_positives(self):
        mock_pasta = {
            "idMeal": "52835",
            "strMeal": "Fettuccine Alfredo",
            "strCategory": "Pasta",
            "strArea": "Italian",
            "strMealThumb": "https://www.themealdb.com/images/media/meals/pasta.jpg",
            "strSource": "https://example.com/pasta",
            "strYoutube": "",
            "strIngredient1": "Fettuccine", "strMeasure1": "200g",
            "strIngredient2": "Parmigiano-Reggiano", "strMeasure2": "50g",
            "strIngredient3": "Butter", "strMeasure3": "2 tbsp",
        }
        mock_prawns = {
            "idMeal": "52951",
            "strMeal": "Garlic King Prawns Pasta",
            "strCategory": "Starter",
            "strArea": "Spanish",
            "strMealThumb": "https://www.themealdb.com/images/media/meals/prawns.jpg",
            "strSource": "https://example.com/prawns",
            "strYoutube": "",
            "strIngredient1": "King Prawns", "strMeasure1": "300g",
        }
        mock_eggplant = {
            "idMeal": "52908",
            "strMeal": "Roasted Eggplant Butternut Bowl",
            "strCategory": "Vegan",
            "strArea": "Mediterranean",
            "strMealThumb": "https://www.themealdb.com/images/media/meals/eggplant.jpg",
            "strSource": "https://example.com/eggplant",
            "strYoutube": "",
            "strIngredient1": "Eggplant", "strMeasure1": "1",
            "strIngredient2": "Butternut Squash", "strMeasure2": "200g",
            "strIngredient3": "Nutmeg", "strMeasure3": "1/4 tsp",
        }

        resp_pasta = MagicMock(status_code=200)
        resp_pasta.json.return_value = {"meals": [mock_pasta]}
        with patch("api.recipe_api.requests.get", return_value=resp_pasta):
            self.assertIsNone(recipe_api.search_recipe_for_meal(
                {"title": "Fettuccine Alfredo", "recipe_query": "fettuccine"},
                allergies="milk",
            ))
            recipe_api.clear_recipe_cache()
            self.assertIsNone(recipe_api.search_recipe_for_meal(
                {"title": "Fettuccine Alfredo", "recipe_query": "fettuccine"},
                allergies="wheat",
            ))
            recipe_api.clear_recipe_cache()
            self.assertIsNone(recipe_api.search_recipe_for_meal(
                {"title": "Fettuccine Alfredo", "recipe_query": "fettuccine"},
                dietary_preferences="gluten-free",
            ))

        resp_prawns = MagicMock(status_code=200)
        resp_prawns.json.return_value = {"meals": [mock_prawns]}
        with patch("api.recipe_api.requests.get", return_value=resp_prawns):
            recipe_api.clear_recipe_cache()
            self.assertIsNone(recipe_api.search_recipe_for_meal(
                {"title": "Garlic King Prawns", "recipe_query": "prawns"},
                dietary_preferences="vegetarian",
            ))
            recipe_api.clear_recipe_cache()
            self.assertIsNone(recipe_api.search_recipe_for_meal(
                {"title": "Garlic King Prawns", "recipe_query": "prawns"},
                allergies="fish",
            ))

        # Word-boundary check: eggplant/butternut/nutmeg must NOT be false-rejected by egg/nut allergies
        resp_eg = MagicMock(status_code=200)
        resp_eg.json.return_value = {"meals": [mock_eggplant]}
        with patch("api.recipe_api.requests.get", return_value=resp_eg):
            recipe_api.clear_recipe_cache()
            rec = recipe_api.search_recipe_for_meal(
                {"title": "Roasted Eggplant Butternut Bowl", "recipe_query": "eggplant"},
                allergies="egg, nuts",
            )
            self.assertIsNotNone(rec)
            self.assertEqual(rec["external_id"], "52908")
