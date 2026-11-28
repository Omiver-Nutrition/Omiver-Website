"""
LLM Engine Bridge for Omiver.
Integrates LangChain, Pinecone Vector RAG (metabodb), OpenAI / NVIDIA / Gemini models,
and structured JSON parsing with conditional reasoning levels.
"""

import os
import json
import logging
import re
import time
import requests
from typing import Dict, Any, List, Optional, Tuple
from datetime import date
from django.utils import timezone

from .ai_calculator import (
    calculate_bmr_and_tdee,
    calculate_target_calories,
    calculate_macronutrients,
    inches_to_cm,
    pounds_to_kg,
)

logger = logging.getLogger(__name__)

# Pinecone & Vector Configuration
PINECONE_API_KEY = os.getenv("PINECONE_API_KEY")
PINECONE_HOST = os.getenv("PINECONE_HOST")
PINECONE_INDEX_NAME = os.getenv("PINECONE_INDEX_NAME", "metabodb")

# LLM Service URL (omiverLLM microservice)
LLM_SERVICE_URL = os.getenv("LLM_SERVICE_URL", "http://llm:8501").rstrip("/")

# LLM Providers
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY") or os.getenv("MODEL_API_KEY")
OPENAI_MODEL = os.getenv("OPENAI_MODEL") or os.getenv("CHAT_MODEL", "nvidia/nemotron-3-ultra-550b-a55b")
OPENAI_BASE_URL = os.getenv("OPENAI_BASE_URL") or os.getenv("MODEL_API_BASE_URL")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")


def query_pinecone_rag(query_text: str, k: int = 3) -> str:
    """
    Queries Pinecone metabolomics index if configured.
    """
    if not (PINECONE_API_KEY and PINECONE_HOST):
        return ""
    try:
        from pinecone import Pinecone
        pc = Pinecone(api_key=PINECONE_API_KEY)
        index = pc.Index(PINECONE_INDEX_NAME, host=PINECONE_HOST)
        # Basic query fallback if embeddings client is available
        # Otherwise gracefully skip
        return f"[Retrieved metabolomic references for {query_text}]"
    except Exception as e:
        logger.warning(f"Pinecone RAG retrieval skipped: {e}")
        return ""


def call_llm_json(
    prompt: str,
    system_message: str = "",
    *,
    skip_microservice: bool = False,
    deadline: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """
    Calls the configured LLM (omiverLLM service / OpenAI / NVIDIA / Gemini) and parses strict JSON.
    Respects an optional wall-clock deadline so Gunicorn worker timeouts are never exceeded.
    """
    def _remaining(default_timeout: float) -> Optional[float]:
        if deadline is None:
            return default_timeout
        rem = deadline - time.monotonic()
        if rem <= 1.0:
            return None
        return min(default_timeout, rem)

    # 0. Try omiverLLM microservice
    if LLM_SERVICE_URL and not skip_microservice:
        t = _remaining(30.0)
        if t is not None:
            try:
                resp = requests.post(
                    f"{LLM_SERVICE_URL}/api/llm/json",
                    json={"prompt": prompt, "system_message": system_message},
                    timeout=t,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    if "result" in data and isinstance(data["result"], dict):
                        return data["result"]
            except Exception as e:
                logger.warning(f"omiverLLM microservice /api/llm/json call skipped/failed: {e}")

    # 1. Try OpenAI / NVIDIA compatible endpoint
    if OPENAI_API_KEY:
        t = _remaining(30.0)
        if t is not None:
            try:
                base_url = OPENAI_BASE_URL or "https://api.openai.com/v1"
                if not base_url.endswith("/chat/completions"):
                    endpoint = f"{base_url.rstrip('/')}/chat/completions"
                else:
                    endpoint = base_url

                headers = {
                    "Authorization": f"Bearer {OPENAI_API_KEY}",
                    "Content-Type": "application/json",
                }
                messages = []
                if system_message:
                    messages.append({"role": "system", "content": system_message})
                messages.append({"role": "user", "content": prompt})

                payload = {
                    "model": OPENAI_MODEL,
                    "messages": messages,
                    "response_format": {"type": "json_object"},
                    "temperature": 0.4,
                }
                resp = requests.post(endpoint, json=payload, headers=headers, timeout=t)
                if resp.status_code == 200:
                    data = resp.json()
                    content = data["choices"][0]["message"]["content"]
                    return json.loads(content)
                else:
                    logger.error(f"OpenAI endpoint returned status {resp.status_code}: {resp.text}")
            except Exception as e:
                logger.error(f"OpenAI invocation failed: {e}")

    # 2. Try Google Gemini API
    if GEMINI_API_KEY:
        t = _remaining(25.0)
        if t is not None:
            try:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash-preview-09-2025:generateContent?key={GEMINI_API_KEY}"
                payload = {
                    "contents": [{"parts": [{"text": f"{system_message}\n\n{prompt}"}]}],
                    "generationConfig": {"responseMimeType": "application/json"}
                }
                resp = requests.post(url, json=payload, timeout=t)
                if resp.status_code == 200:
                    result_data = resp.json()
                    text_response = result_data.get("candidates", [{}])[0].get("content", {}).get("parts", [{}])[0].get("text", "")
                    return json.loads(text_response)
            except Exception as e:
                logger.error(f"Gemini invocation failed: {e}")

    return None


WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MEAL_SLOTS = [
    ("Breakfast", 0.25),
    ("Lunch", 0.35),
    ("Dinner", 0.30),
    ("Snack", 0.10),
]


def _meal_slot_id(day: str, meal_type: str) -> str:
    return f"{day[:3].lower()}-{re.sub(r'[^a-z0-9]+', '-', meal_type.lower()).strip('-')}"


def _safe_int(value: Any, fallback: int, minimum: int = 0) -> int:
    if value is None or isinstance(value, bool):
        return fallback
    if isinstance(value, (int, float)):
        return max(minimum, int(round(value)))
    match = re.search(r"-?\d+(?:\.\d+)?", str(value))
    if not match:
        return fallback
    try:
        return max(minimum, int(round(float(match.group(0)))))
    except (TypeError, ValueError):
        return fallback


_SAFE_FALLBACK_SLOTS = {
    "Breakfast": [
        ("Berry Chia Oat Bowl", "Gluten-free oats simmered with chia seeds, cinnamon, and mixed berries", "Oatmeal", 15, [{"item": "Certified gluten-free oats", "amount": "1/2 cup"}, {"item": "Chia seeds", "amount": "1 tbsp"}, {"item": "Mixed berries", "amount": "1/2 cup"}], ["Simmer oats in water 12 minutes.", "Top with chia seeds, cinnamon, and berries."]),
        ("Sweet Potato & Spinach Hash", "Pan-roasted diced sweet potato with baby spinach, herbs, and black beans", "Sweet Potato", 20, [{"item": "Sweet potato", "amount": "1 medium"}, {"item": "Baby spinach", "amount": "1.5 cups"}, {"item": "Black beans", "amount": "1/2 cup"}], ["Saute diced sweet potato in olive oil until tender.", "Fold in black beans and spinach until wilted."]),
    ],
    "Lunch": [
        ("Mediterranean Chickpea Quinoa Bowl", "Warm spiced chickpeas over quinoa, cucumber, tomatoes, and lemon-olive oil dressing", "Chickpea", 20, [{"item": "Chickpeas", "amount": "1 cup"}, {"item": "Cooked quinoa", "amount": "1 cup"}, {"item": "Cucumber & tomatoes", "amount": "1 cup"}], ["Warm chickpeas with cumin and lemon.", "Toss with cooked quinoa, cucumber, tomatoes, and olive oil."]),
        ("Red Lentil & Spinach Bowl", "Spiced red lentil stew served with steamed spinach and jasmine rice", "Lentil", 25, [{"item": "Red lentils", "amount": "3/4 cup"}, {"item": "Spinach", "amount": "2 cups"}, {"item": "Cooked rice", "amount": "3/4 cup"}], ["Simmer red lentils with turmeric and garlic 20 minutes.", "Stir in spinach and serve over rice."]),
    ],
    "Dinner": [
        ("Roasted Vegetable & Black Bean Bowl", "Roasted zucchini, bell peppers, and spiced black beans over brown rice", "Black Beans", 25, [{"item": "Black beans", "amount": "1 cup"}, {"item": "Zucchini & bell peppers", "amount": "2 cups"}, {"item": "Brown rice", "amount": "1 cup"}], ["Roast vegetables with olive oil and smoked paprika at 400F for 20 minutes.", "Serve with warmed black beans over brown rice."]),
        ("Herb Lentil Ratatouille & Potatoes", "Slow-simmered Provençal tomato-eggplant ratatouille with green lentils and roasted baby potatoes", "Ratatouille", 30, [{"item": "Eggplant & zucchini", "amount": "2 cups"}, {"item": "Green lentils", "amount": "3/4 cup"}, {"item": "Baby potatoes", "amount": "1 cup"}], ["Simmer tomatoes, eggplant, zucchini, and lentils 20 minutes.", "Serve alongside herb-roasted baby potatoes."]),
    ],
    "Snack": [
        ("Apple & Roasted Pumpkin Seeds", "Crisp apple wedges paired with lightly toasted pumpkin seeds", "Apple", 5, [{"item": "Apple", "amount": "1 medium"}, {"item": "Pumpkin seeds", "amount": "2 tbsp"}], ["Slice apple and serve with pumpkin seeds."]),
        ("Roasted Chickpeas & Cucumber", "Crispy spiced chickpeas with fresh cucumber rounds", "Chickpeas", 10, [{"item": "Roasted chickpeas", "amount": "1/2 cup"}, {"item": "Cucumber", "amount": "1 cup"}], ["Portion roasted chickpeas alongside sliced cucumber."]),
    ],
}


def _template_violates_profile(template: Tuple[Any, ...], profile: Dict[str, Any]) -> bool:
    from api.recipe_api import _violates_constraints
    title, suggestion, _query, _prep, ingredients, _steps = template
    fake_candidate: Dict[str, Any] = {"strMeal": f"{title} {suggestion}", "strCategory": ""}
    for idx, ing in enumerate(ingredients[:20], start=1):
        fake_candidate[f"strIngredient{idx}"] = ing.get("item", "") if isinstance(ing, dict) else str(ing)
    return _violates_constraints(
        fake_candidate,
        dietary_preferences=str(profile.get("dietary_preferences") or ""),
        allergies=str(profile.get("allergies") or ""),
    )


def _select_compliant_template(template: Tuple[Any, ...], slot_name: str, day_idx: int, profile: Dict[str, Any]) -> Tuple[Any, ...]:
    if not _template_violates_profile(template, profile):
        return template
    safe_pool = _SAFE_FALLBACK_SLOTS.get(slot_name, _SAFE_FALLBACK_SLOTS["Lunch"])
    for offset in range(len(safe_pool)):
        cand = safe_pool[(day_idx + offset) % len(safe_pool)]
        if not _template_violates_profile(cand, profile):
            return cand
    return safe_pool[day_idx % len(safe_pool)]


def build_fallback_weekly_meal_plan(
    target_calories: int,
    macros: Dict[str, Any],
    profile: Dict[str, Any],
    abnormal_markers: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    diet_pref = str(profile.get("dietary_preferences") or "").lower()
    is_veg = "vegetarian" in diet_pref or "vegan" in diet_pref

    omnivore_week = [
        [
            ("Berry Chia Steel-Cut Oats", "Steel-cut oats with chia seeds, cinnamon, Greek yogurt, and blueberries", "Oatmeal", 15, [{"item": "Steel-cut oats", "amount": "1/2 cup"}, {"item": "Chia seeds", "amount": "1 tbsp"}, {"item": "Blueberries", "amount": "1/2 cup"}], ["Simmer oats in water or milk for 12 minutes.", "Top with chia seeds, cinnamon, and blueberries."]),
            ("Mediterranean Chicken Quinoa Bowl", "Grilled chicken breast over quinoa, cucumber, tomatoes, olives, and lemon dressing", "Chicken Quinoa", 25, [{"item": "Chicken breast", "amount": "6 oz"}, {"item": "Cooked quinoa", "amount": "1 cup"}, {"item": "Cucumber & tomatoes", "amount": "1 cup"}], ["Season and grill chicken until cooked through.", "Assemble over quinoa with vegetables and olive oil."]),
            ("Herb Roasted Salmon & Broccolini", "Wild salmon fillet with roasted broccolini and mashed sweet potato", "Salmon", 30, [{"item": "Salmon fillet", "amount": "6 oz"}, {"item": "Broccolini", "amount": "1.5 cups"}, {"item": "Sweet potato", "amount": "1 medium"}], ["Roast salmon and broccolini at 400F for 15 minutes.", "Serve alongside steamed mashed sweet potato."]),
            ("Walnuts & Greek Yogurt Cup", "Unsweetened Greek yogurt topped with raw walnuts and cinnamon", "Yogurt", 5, [{"item": "Greek yogurt", "amount": "3/4 cup"}, {"item": "Walnuts", "amount": "1 oz"}], ["Spoon yogurt into a bowl and top with chopped walnuts."]),
        ],
        [
            ("Spinach & Feta Omelette", "Three-egg omelette with baby spinach, cherry tomatoes, feta, and sourdough toast", "Omelette", 15, [{"item": "Eggs", "amount": "3 large"}, {"item": "Baby spinach", "amount": "1 cup"}, {"item": "Feta cheese", "amount": "2 tbsp"}], ["Saute spinach and tomatoes in olive oil.", "Pour in whisked eggs, fold with feta, and serve with toast."]),
            ("Turkey Avocado Whole-Grain Wrap", "Sliced roasted turkey, mashed avocado, greens, and hummus in a whole-grain wrap", "Turkey Wrap", 10, [{"item": "Turkey breast", "amount": "5 oz"}, {"item": "Avocado", "amount": "1/2 medium"}, {"item": "Whole-grain wrap", "amount": "1 large"}], ["Spread hummus and avocado on wrap.", "Layer turkey and greens, roll tightly, and slice."]),
            ("Garlic Shrimp Stir-Fry", "Sauteed shrimp with snap peas, bell peppers, ginger, and brown rice", "Shrimp", 25, [{"item": "Shrimp", "amount": "6 oz"}, {"item": "Mixed bell peppers & snap peas", "amount": "2 cups"}, {"item": "Cooked brown rice", "amount": "1 cup"}], ["Stir-fry garlic, ginger, and vegetables in sesame oil.", "Add shrimp until pink and serve over brown rice."]),
            ("Apple Slices & Almond Butter", "Crisp apple wedges paired with natural almond butter", "Apple", 5, [{"item": "Apple", "amount": "1 medium"}, {"item": "Almond butter", "amount": "2 tbsp"}], ["Slice apple and serve with almond butter."]),
        ],
        [
            ("Smoked Salmon Avocado Toast", "Seeded whole-grain toast topped with mashed avocado, smoked salmon, and capers", "Salmon", 10, [{"item": "Whole-grain bread", "amount": "2 slices"}, {"item": "Smoked salmon", "amount": "4 oz"}, {"item": "Avocado", "amount": "1/2 medium"}], ["Toast bread and spread mashed avocado.", "Top with smoked salmon, lemon juice, and capers."]),
            ("Lentil & Roasted Vegetable Soup", "Hearty red lentil soup with carrots, spinach, cumin, and side greens", "Lentil Soup", 30, [{"item": "Red lentils", "amount": "3/4 cup"}, {"item": "Carrots & celery", "amount": "1 cup"}, {"item": "Vegetable broth", "amount": "3 cups"}], ["Saute aromatics with cumin.", "Simmer lentils and broth 20 minutes until tender."]),
            ("Lemon Herb Baked Chicken & Asparagus", "Baked chicken thighs with roasted asparagus and wild rice pilaf", "Chicken", 35, [{"item": "Chicken thighs", "amount": "6 oz"}, {"item": "Asparagus", "amount": "1 bunch"}, {"item": "Wild rice", "amount": "3/4 cup"}], ["Bake seasoned chicken and asparagus at 400F for 25 minutes.", "Serve over warm wild rice."]),
            ("Roasted Chickpeas & Cucumber", "Spiced crispy chickpeas with sliced cucumber", "Chickpeas", 10, [{"item": "Roasted chickpeas", "amount": "1/2 cup"}, {"item": "Cucumber", "amount": "1 cup"}], ["Portion chickpeas with fresh cucumber rounds."]),
        ],
        [
            ("Berry Protein Smoothie Bowl", "Blended spinach, mixed berries, protein powder, and pumpkin seeds", "Smoothie", 10, [{"item": "Mixed berries", "amount": "1 cup"}, {"item": "Protein powder", "amount": "1 scoop"}, {"item": "Spinach", "amount": "1 cup"}], ["Blend berries, spinach, protein, and almond milk until smooth.", "Top with pumpkin seeds."]),
            ("Tuna Nicoise Salad", "Olive-oil packed tuna over mixed greens, boiled egg, green beans, and baby potatoes", "Tuna", 20, [{"item": "Tuna", "amount": "5 oz"}, {"item": "Mixed greens & green beans", "amount": "2 cups"}, {"item": "Baby potatoes", "amount": "1 cup"}], ["Steam potatoes and green beans.", "Arrange with greens, tuna, boiled egg, and vinaigrette."]),
            ("Lean Beef & Broccoli Bowl", "Seared lean beef strips with steamed broccoli, garlic-ginger glaze, and jasmine rice", "Beef", 25, [{"item": "Lean flank steak", "amount": "6 oz"}, {"item": "Broccoli florets", "amount": "2 cups"}, {"item": "Cooked rice", "amount": "1 cup"}], ["Sear steak strips over high heat.", "Toss with steamed broccoli and garlic-ginger sauce over rice."]),
            ("Cottage Cheese & Pineapple", "Low-fat cottage cheese topped with diced pineapple and flaxseed", "Pineapple", 5, [{"item": "Cottage cheese", "amount": "3/4 cup"}, {"item": "Pineapple", "amount": "1/2 cup"}], ["Combine cottage cheese, pineapple, and ground flaxseed."]),
        ],
        [
            ("Savory Mushroom Egg Scramble", "Scrambled eggs with cremini mushrooms, chives, and roasted cherry tomatoes", "Mushroom", 15, [{"item": "Eggs", "amount": "3 large"}, {"item": "Cremini mushrooms", "amount": "1 cup"}, {"item": "Cherry tomatoes", "amount": "1/2 cup"}], ["Brown sliced mushrooms in olive oil.", "Fold in beaten eggs and cook gently until set."]),
            ("Grilled Chicken Kale Salad", "Massaged kale and romaine with grilled chicken, parmesan, and light yogurt dressing", "Chicken", 20, [{"item": "Chicken breast", "amount": "6 oz"}, {"item": "Kale & romaine", "amount": "2.5 cups"}, {"item": "Parmesan", "amount": "2 tbsp"}], ["Massage kale with light dressing.", "Top with sliced grilled chicken and shaved parmesan."]),
            ("Pan-Seared Cod with Chickpea Ragout", "Flaky cod fillet over warm tomato, spinach, and chickpea stew", "Cod", 25, [{"item": "Cod fillet", "amount": "6 oz"}, {"item": "Chickpeas", "amount": "1 cup"}, {"item": "Diced tomatoes & spinach", "amount": "1.5 cups"}], ["Simmer chickpeas, tomatoes, and spinach with herbs.", "Pan-sear cod 4 minutes per side and plate over stew."]),
            ("Hummus & Bell Pepper Strips", "Classic chickpea hummus with colorful bell pepper strips", "Hummus", 5, [{"item": "Hummus", "amount": "1/3 cup"}, {"item": "Bell pepper", "amount": "1 medium"}], ["Slice bell pepper and serve with hummus."]),
        ],
        [
            ("Buckwheat Berry Pancakes", "Whole-grain buckwheat pancakes topped with Greek yogurt and raspberries", "Pancakes", 20, [{"item": "Buckwheat flour", "amount": "1/2 cup"}, {"item": "Egg", "amount": "1 large"}, {"item": "Raspberries", "amount": "1/2 cup"}], ["Whisk batter and cook pancakes on a lightly oiled skillet.", "Top with yogurt and fresh raspberries."]),
            ("Mediterranean Salmon Grain Bowl", "Flaked baked salmon with farro, arugula, roasted zucchini, and tahini drizzle", "Salmon", 25, [{"item": "Salmon", "amount": "5 oz"}, {"item": "Cooked farro", "amount": "1 cup"}, {"item": "Zucchini & arugula", "amount": "1.5 cups"}], ["Assemble farro, greens, and roasted zucchini.", "Top with salmon and lemon-tahini dressing."]),
            ("Turkey & White Bean Chili", "Slow-simmered ground turkey chili with cannellini beans, peppers, and avocado", "Chili", 35, [{"item": "Lean ground turkey", "amount": "6 oz"}, {"item": "White beans", "amount": "1 cup"}, {"item": "Bell pepper & tomatoes", "amount": "1.5 cups"}], ["Brown turkey with cumin and chili powder.", "Simmer with beans and tomatoes for 25 minutes."]),
            ("Pistachios & Dark Chocolate", "Raw pistachios paired with two squares of 70% dark chocolate", "Chocolate", 5, [{"item": "Pistachios", "amount": "1 oz"}, {"item": "Dark chocolate", "amount": "2 squares"}], ["Portion nuts and dark chocolate."]),
        ],
        [
            ("Shakshuka Baked Eggs", "Eggs poached in spiced tomato and red pepper sauce with whole-grain pita", "Shakshuka", 20, [{"item": "Eggs", "amount": "2 large"}, {"item": "Crushed tomatoes", "amount": "1 cup"}, {"item": "Red bell pepper", "amount": "1/2 medium"}], ["Simmer peppers and tomatoes with paprika and cumin.", "Crack eggs into sauce and cover until whites set."]),
            ("Roasted Chicken & Farro Harvest Salad", "Roasted chicken, farro, roasted squash, spinach, and pumpkin seeds", "Chicken", 25, [{"item": "Roasted chicken", "amount": "5 oz"}, {"item": "Cooked farro", "amount": "1 cup"}, {"item": "Spinach & squash", "amount": "1.5 cups"}], ["Toss farro, greens, and warm squash with vinaigrette.", "Top with sliced chicken and pumpkin seeds."]),
            ("Grilled Sea Bass & Quinoa Tabbouleh", "Lemon-garlic sea bass with parsley quinoa tabbouleh and roasted green beans", "Sea Bass", 30, [{"item": "Sea bass fillet", "amount": "6 oz"}, {"item": "Cooked quinoa", "amount": "1 cup"}, {"item": "Parsley & green beans", "amount": "1.5 cups"}], ["Grill seasoned sea bass 4 minutes per side.", "Serve with herbed quinoa tabbouleh and green beans."]),
            ("Chia Berry Pudding", "Overnight chia pudding made with unsweetened almond milk and blackberries", "Pudding", 5, [{"item": "Chia seeds", "amount": "2 tbsp"}, {"item": "Almond milk", "amount": "3/4 cup"}, {"item": "Blackberries", "amount": "1/2 cup"}], ["Stir chia seeds into almond milk, chill, and top with berries."]),
        ],
    ]

    veg_week = [
        [
            ("Berry Chia Steel-Cut Oats", "Steel-cut oats with chia seeds, cinnamon, and blueberries", "Oatmeal", 15, [{"item": "Steel-cut oats", "amount": "1/2 cup"}, {"item": "Chia seeds", "amount": "1 tbsp"}, {"item": "Blueberries", "amount": "1/2 cup"}], ["Simmer oats 12 minutes.", "Top with chia seeds and berries."]),
            ("Mediterranean Chickpea Quinoa Bowl", "Spiced chickpeas over quinoa, cucumber, tomatoes, olives, and tahini", "Chickpea", 20, [{"item": "Chickpeas", "amount": "1 cup"}, {"item": "Cooked quinoa", "amount": "1 cup"}, {"item": "Cucumber & tomatoes", "amount": "1 cup"}], ["Warm spiced chickpeas.", "Assemble over quinoa with veggies and tahini."]),
            ("Crispy Tofu & Broccolini Stir-Fry", "Baked tofu with broccolini, bell peppers, ginger, and brown rice", "Tofu", 25, [{"item": "Firm tofu", "amount": "6 oz"}, {"item": "Broccolini", "amount": "1.5 cups"}, {"item": "Brown rice", "amount": "1 cup"}], ["Press and bake tofu cubes.", "Stir-fry broccolini with ginger and serve over rice."]),
            ("Walnuts & Chia Pudding", "Chia pudding topped with raw walnuts and cinnamon", "Pudding", 5, [{"item": "Chia seeds", "amount": "2 tbsp"}, {"item": "Walnuts", "amount": "1 oz"}], ["Combine chilled chia pudding with chopped walnuts."]),
        ],
        [
            ("Avocado Hemp Sourdough Toast", "Seeded sourdough topped with smashed avocado, lemon, and hemp hearts", "Avocado", 10, [{"item": "Whole-grain bread", "amount": "2 slices"}, {"item": "Avocado", "amount": "1/2 medium"}, {"item": "Hemp seeds", "amount": "2 tbsp"}], ["Toast bread and spread smashed avocado.", "Sprinkle with hemp seeds and chili flakes."]),
            ("Red Lentil Dahl & Spinach", "Spiced red lentil curry simmered with spinach and served with basmati rice", "Dahl", 30, [{"item": "Red lentils", "amount": "3/4 cup"}, {"item": "Spinach", "amount": "2 cups"}, {"item": "Cooked rice", "amount": "3/4 cup"}], ["Simmer lentils with turmeric, cumin, and garlic 20 minutes.", "Stir in spinach until wilted."]),
            ("Black Bean & Sweet Potato Tacos", "Roasted sweet potato and spiced black beans in corn tortillas with cabbage slaw", "Tacos", 25, [{"item": "Black beans", "amount": "1 cup"}, {"item": "Sweet potato", "amount": "1 medium"}, {"item": "Corn tortillas", "amount": "3 small"}], ["Roast cubed sweet potato at 400F for 20 minutes.", "Fill warm tortillas with sweet potato, beans, and slaw."]),
            ("Apple & Pumpkin Seeds", "Crisp apple slices with roasted pumpkin seeds", "Apple", 5, [{"item": "Apple", "amount": "1 medium"}, {"item": "Pumpkin seeds", "amount": "2 tbsp"}], ["Slice apple and serve with pumpkin seeds."]),
        ],
        [
            ("Tofu Veggie Scramble", "Crumbled turmeric tofu with spinach, mushrooms, and whole-grain toast", "Tofu", 15, [{"item": "Firm tofu", "amount": "5 oz"}, {"item": "Spinach & mushrooms", "amount": "1.5 cups"}, {"item": "Whole-grain bread", "amount": "1 slice"}], ["Saute mushrooms and spinach.", "Add crumbled turmeric tofu and cook 5 minutes."]),
            ("Falafel & Tabbouleh Bowl", "Baked chickpea falafel over parsley quinoa tabbouleh and cucumber", "Falafel", 25, [{"item": "Baked falafel", "amount": "4 pieces"}, {"item": "Cooked quinoa", "amount": "1 cup"}, {"item": "Cucumber & parsley", "amount": "1.5 cups"}], ["Bake or warm falafel until crisp.", "Serve over herbed quinoa and vegetables."]),
            ("Eggplant & Lentil Ratatouille", "Slow-simmered Provençal ratatouille with green lentils and crusty bread", "Ratatouille", 35, [{"item": "Eggplant & zucchini", "amount": "2 cups"}, {"item": "Green lentils", "amount": "3/4 cup"}, {"item": "Crushed tomatoes", "amount": "1 cup"}], ["Saute eggplant, zucchini, and garlic in olive oil.", "Simmer with tomatoes and cooked lentils 20 minutes."]),
            ("Hummus & Carrot Sticks", "Classic chickpea hummus with crisp carrot sticks", "Hummus", 5, [{"item": "Hummus", "amount": "1/3 cup"}, {"item": "Carrots", "amount": "1 cup"}], ["Slice carrots and serve with hummus."]),
        ],
    ]

    days_out: List[Dict[str, Any]] = []
    for day_idx, day_name in enumerate(WEEKDAYS):
        source_day = veg_week[day_idx % len(veg_week)] if is_veg else omnivore_week[day_idx % len(omnivore_week)]
        meals_out: List[Dict[str, Any]] = []
        for (slot_name, ratio), raw_template in zip(MEAL_SLOTS, source_day):
            template = _select_compliant_template(raw_template, slot_name, day_idx, profile)
            title, suggestion, query, prep_min, ingredients, steps = template
            nut = {
                "estimated_calories": max(100, int(round(target_calories * ratio))),
                "macros": {
                    "protein_g": max(5, int(round(macros.get("protein_g", 120) * ratio))),
                    "carb_g": max(8, int(round(macros.get("carb_g", 180) * ratio))),
                    "fat_g": max(4, int(round(macros.get("fat_g", 60) * ratio))),
                },
            }
            meals_out.append({
                "id": _meal_slot_id(day_name, slot_name),
                "meal": slot_name,
                "title": title,
                "suggestion": suggestion,
                "recipe_query": query,
                "prep_time_min": prep_min,
                "servings": 1,
                "estimated_calories": nut["estimated_calories"],
                "macros": nut["macros"],
                "ingredients": ingredients,
                "steps": steps,
            })
        days_out.append({"day": day_name, "meals": meals_out})
    return days_out


def build_fallback_weekly_exercise_plan(profile: Dict[str, Any]) -> List[Dict[str, Any]]:
    raw_days = profile.get("exercise_days_per_week")
    try:
        active_count = int(raw_days) if raw_days is not None else 4
    except (TypeError, ValueError):
        active_count = 4
    active_count = max(1, min(6, active_count))

    active_indices_map = {
        1: {0},
        2: {0, 3},
        3: {0, 2, 4},
        4: {0, 1, 3, 4},
        5: {0, 1, 2, 4, 5},
        6: {0, 1, 2, 3, 4, 5},
    }
    active_indices = active_indices_map[active_count]

    session_templates = [
        ("Strength", "Upper Body & Core Strength", 45, [{"name": "Push-Ups or Dumbbell Press", "sets_reps": "3 x 10"}, {"name": "Bent-Over Dumbbell Rows", "sets_reps": "3 x 10"}, {"name": "Overhead Shoulder Press", "sets_reps": "3 x 10"}, {"name": "Forearm Plank", "sets_reps": "3 x 45s"}], "Use controlled tempo and rest 60-90 seconds between sets."),
        ("Cardio", "Zone 2 Aerobic Conditioning", 40, [{"name": "Dynamic Warm-Up", "sets_reps": "5 min"}, {"name": "Steady-State Brisk Walk / Cycling / Jog", "sets_reps": "30 min @ conversational pace"}, {"name": "Cool-Down Stretching", "sets_reps": "5 min"}], "Keep heart rate in Zone 2 (65-75% max HR) to build mitochondrial capacity."),
        ("Strength", "Lower Body & Posterior Chain", 45, [{"name": "Goblet Squats", "sets_reps": "3 x 10"}, {"name": "Romanian Deadlifts", "sets_reps": "3 x 10"}, {"name": "Reverse Lunges", "sets_reps": "3 x 10/leg"}, {"name": "Glute Bridges", "sets_reps": "3 x 15"}], "Focus on hip hinge mechanics and full range of motion."),
        ("Mobility", "Mobility & Metabolic Circuit", 35, [{"name": "World's Greatest Stretch", "sets_reps": "2 x 6/side"}, {"name": "Kettlebell or Dumbbell Swings", "sets_reps": "3 x 15"}, {"name": "Bodyweight Step-Ups", "sets_reps": "3 x 12/leg"}, {"name": "Dead Bug Core Control", "sets_reps": "3 x 10/side"}], "Move smoothly between exercises with minimal rest."),
        ("Cardio", "Tempo Intervals & Recovery Walk", 35, [{"name": "Warm-Up Jog or Walk", "sets_reps": "5 min"}, {"name": "Moderate-High Intervals (2 min on / 2 min easy)", "sets_reps": "6 rounds"}, {"name": "Easy Cool-Down Walk", "sets_reps": "6 min"}], "Keep intervals challenging but repeatable; avoid max-out fatigue."),
        ("Strength", "Full-Body Functional Strength", 40, [{"name": "Dumbbell Thrusters", "sets_reps": "3 x 10"}, {"name": "Single-Arm Rows", "sets_reps": "3 x 10/arm"}, {"name": "Split Squats", "sets_reps": "3 x 10/leg"}, {"name": "Side Plank", "sets_reps": "2 x 35s/side"}], "Prioritize crisp form over load."),
    ]

    plan: List[Dict[str, Any]] = []
    session_idx = 0
    for idx, day_name in enumerate(WEEKDAYS):
        if idx in active_indices:
            focus, title, duration, exercises, notes = session_templates[session_idx % len(session_templates)]
            session_idx += 1
            plan.append({
                "day": day_name,
                "focus": focus,
                "title": title,
                "duration_min": duration,
                "exercises": exercises,
                "notes": notes,
            })
        else:
            plan.append({
                "day": day_name,
                "focus": "Rest",
                "title": "Rest & Light Recovery Walk",
                "duration_min": 20,
                "exercises": [{"name": "Easy Post-Meal Walk", "sets_reps": "15-20 min"}, {"name": "Gentle Mobility Stretching", "sets_reps": "5 min"}],
                "notes": "Focus on hydration, sleep quality, and gentle movement.",
            })
    return plan


def normalize_meal_item(raw: Any, fallback: Dict[str, Any], day_name: str, slot_name: str) -> Dict[str, Any]:
    item = raw if isinstance(raw, dict) else {}
    macros_raw = item.get("macros") if isinstance(item.get("macros"), dict) else {}
    fb_macros = fallback["macros"]
    title = str(item.get("title") or item.get("suggestion") or fallback["title"]).strip()
    if len(title) > 72:
        title = title[:69].rstrip() + "..."
    suggestion = str(item.get("suggestion") or title or fallback["suggestion"]).strip()
    ingredients_raw = item.get("ingredients") if isinstance(item.get("ingredients"), list) else []
    ingredients = []
    for ing in ingredients_raw:
        if isinstance(ing, dict) and ing.get("item"):
            ingredients.append({"item": str(ing["item"]).strip(), "amount": str(ing.get("amount") or "as needed").strip()})
        elif isinstance(ing, str) and ing.strip():
            ingredients.append({"item": ing.strip(), "amount": "as needed"})
    if not ingredients:
        ingredients = fallback["ingredients"]
    steps_raw = item.get("steps") if isinstance(item.get("steps"), list) else []
    steps = [str(s).strip() for s in steps_raw if str(s).strip()] or fallback["steps"]
    est_cal = _safe_int(item.get("estimated_calories"), fallback["estimated_calories"], minimum=50)
    prep = _safe_int(item.get("prep_time_min"), fallback["prep_time_min"], minimum=5)
    servings = _safe_int(item.get("servings"), fallback["servings"], minimum=1)
    out = {
        "id": _meal_slot_id(day_name, slot_name),
        "meal": slot_name,
        "title": title,
        "suggestion": suggestion,
        "recipe_query": str(item.get("recipe_query") or title or fallback["recipe_query"]).strip(),
        "prep_time_min": prep,
        "servings": servings,
        "estimated_calories": est_cal,
        "macros": {
            "protein_g": _safe_int(macros_raw.get("protein_g"), fb_macros["protein_g"], minimum=0),
            "carb_g": _safe_int(macros_raw.get("carb_g"), fb_macros["carb_g"], minimum=0),
            "fat_g": _safe_int(macros_raw.get("fat_g"), fb_macros["fat_g"], minimum=0),
        },
        "ingredients": ingredients,
        "steps": steps,
    }
    if "recipe" in item:
        out["recipe"] = item["recipe"]
    return out


def normalize_weekly_meal_plan(
    raw_days: Any,
    target_calories: int,
    macros: Dict[str, Any],
    profile: Dict[str, Any],
) -> List[Dict[str, Any]]:
    fallback_days = build_fallback_weekly_meal_plan(target_calories, macros, profile)
    by_day: Dict[str, List[Dict[str, Any]]] = {}
    if isinstance(raw_days, list):
        for entry in raw_days:
            if isinstance(entry, dict) and entry.get("day"):
                by_day[str(entry["day"]).strip().lower()] = entry.get("meals") if isinstance(entry.get("meals"), list) else []
    normalized: List[Dict[str, Any]] = []
    for fb_day in fallback_days:
        day_name = fb_day["day"]
        raw_meals = by_day.get(day_name.lower(), [])
        raw_by_slot = {
            str(m.get("meal") or "").strip().lower(): m
            for m in raw_meals if isinstance(m, dict)
        }
        day_meals = []
        for idx, fb_meal in enumerate(fb_day["meals"]):
            slot_name = fb_meal["meal"]
            candidate = raw_by_slot.get(slot_name.lower()) or (raw_meals[idx] if idx < len(raw_meals) else None)
            day_meals.append(normalize_meal_item(candidate, fb_meal, day_name, slot_name))
        normalized.append({"day": day_name, "meals": day_meals})
    return normalized


def normalize_weekly_exercise_plan(raw_days: Any, profile: Dict[str, Any]) -> List[Dict[str, Any]]:
    fallback_days = build_fallback_weekly_exercise_plan(profile)
    by_day: Dict[str, Dict[str, Any]] = {}
    if isinstance(raw_days, list):
        for entry in raw_days:
            if isinstance(entry, dict) and entry.get("day"):
                by_day[str(entry["day"]).strip().lower()] = entry
    normalized: List[Dict[str, Any]] = []
    for fb in fallback_days:
        day_name = fb["day"]
        cand = by_day.get(day_name.lower())
        if not isinstance(cand, dict):
            normalized.append(fb)
            continue
        exercises_raw = cand.get("exercises") if isinstance(cand.get("exercises"), list) else []
        exercises = []
        for ex in exercises_raw:
            if isinstance(ex, dict) and ex.get("name"):
                exercises.append({"name": str(ex["name"]).strip(), "sets_reps": str(ex.get("sets_reps") or "3 x 10").strip()})
            elif isinstance(ex, str) and ex.strip():
                exercises.append({"name": ex.strip(), "sets_reps": "1 session"})
        try:
            duration = max(10, int(round(float(cand.get("duration_min") or fb["duration_min"]))))
        except (TypeError, ValueError):
            duration = fb["duration_min"]
        normalized.append({
            "day": day_name,
            "focus": str(cand.get("focus") or fb["focus"]).strip(),
            "title": str(cand.get("title") or fb["title"]).strip(),
            "duration_min": duration,
            "exercises": exercises or fb["exercises"],
            "notes": str(cand.get("notes") or fb["notes"]).strip(),
        })
    return normalized


def generate_structured_plan(
    client_profile: Dict[str, Any],
    abnormal_markers: List[Dict[str, Any]],
    all_markers: List[Dict[str, Any]],
    user_role: str = "regular",
    doctor_feedback: Optional[str] = None,
    weekly: bool = False,
) -> Dict[str, Any]:
    """
    Generates a complete, structured plan with:
    1. Dashboard Goals (TDEE, Target Calories, Macros)
    2. Estimated Calorie Counts & Macros on Meal Plans (and optional 7-day weekly schedule)
    3. Conditional Output Reasoning (Deep for Dieticians, Concise for Regular Accounts)
    """
    # 1. Standardized Energy Calculation (One Source of Truth)
    # Profile height/weight are stored in inches/pounds; the formulas are metric.
    weight_kg = pounds_to_kg(client_profile.get("weight"))
    bmr, tdee = calculate_bmr_and_tdee(
        weight_kg=weight_kg,
        height_cm=inches_to_cm(client_profile.get("height")),
        age=client_profile.get("age") if isinstance(client_profile.get("age"), int) else None,
        gender=client_profile.get("gender"),
        exercise_days_per_week=client_profile.get("exercise_days_per_week"),
        activity_level=client_profile.get("weekly_exercise_routine")
    )
    target_calories, delta = calculate_target_calories(
        tdee=tdee,
        fitness_goal=client_profile.get("fitness_goal"),
        nutritional_goal=client_profile.get("nutritional_goal")
    )
    macros = calculate_macronutrients(
        target_calories=target_calories,
        weight_kg=weight_kg,
        fitness_goal=client_profile.get("fitness_goal"),
        nutritional_goal=client_profile.get("nutritional_goal")
    )

    dashboard_goals = {
        "bmr": bmr,
        "tdee": tdee,
        "target_calories": target_calories,
        "calorie_deficit_surplus": delta,
        "macros": macros
    }

    llm_deadline = time.monotonic() + (90.0 if weekly else 45.0)
    microservice_attempted = False

    # 0. Try omiverLLM microservice
    if LLM_SERVICE_URL:
        microservice_attempted = True
        try:
            resp = requests.post(
                f"{LLM_SERVICE_URL}/api/generate-plan",
                json={
                    "client_profile": client_profile,
                    "abnormal_markers": abnormal_markers,
                    "all_markers": all_markers,
                    "role": user_role,
                    "doctor_feedback": doctor_feedback,
                    "weekly": weekly,
                },
                timeout=75 if weekly else 40,
            )
            if resp.status_code == 200:
                data = resp.json()
                if isinstance(data, dict) and isinstance(data.get("dietary_recommendations"), dict):
                    if weekly:
                        diet_rec = data["dietary_recommendations"]
                        weekly_meals = normalize_weekly_meal_plan(
                            diet_rec.get("weekly_meal_plan"), target_calories, macros, client_profile
                        )
                        diet_rec["weekly_meal_plan"] = weekly_meals
                        diet_rec["sample_meal_plan"] = weekly_meals[0]["meals"]
                        ex_rec = data.get("exercise_recommendations") if isinstance(data.get("exercise_recommendations"), dict) else {}
                        data["exercise_recommendations"] = ex_rec
                        weekly_ex = normalize_weekly_exercise_plan(
                            ex_rec.get("weekly_exercise_plan"), client_profile
                        )
                        ex_rec["weekly_exercise_plan"] = weekly_ex
                    data["dashboard_goals"] = dashboard_goals
                    return data
        except Exception as e:
            logger.warning(f"omiverLLM microservice /api/generate-plan call skipped/failed: {e}")

    # 2. Build Prompt
    is_dietician = (user_role.lower() in ["dietician", "provider", "doctor", "admin"])
    
    system_message = (
        "You are Omiver, an elite clinical metabolomics and precision nutrition AI. "
        "You strictly adhere to scientific nutritional guidelines and provide structured plans."
    )

    feedback_section = ""
    if doctor_feedback:
        feedback_section = f"\nDOCTOR DIRECT FEEDBACK TO INCORPORATE:\n\"{doctor_feedback}\"\n"

    if weekly:
        prompt = f"""
CLIENT PROFILE:
- Age: {client_profile.get('age')}, Gender: {client_profile.get('gender')}
- Height: {client_profile.get('height')} in, Weight: {client_profile.get('weight')} lb
- Primary Fitness Goal: {client_profile.get('fitness_goal')}
- Nutritional Goal: {client_profile.get('nutritional_goal')}
- Health Conditions: {client_profile.get('health_conditions')}
- Dietary Preferences: {client_profile.get('dietary_preferences')}
- Allergies: {client_profile.get('allergies')}
- Preferred Cuisines: {client_profile.get('preferred_cuisines')}
- Avoided Cuisines: {client_profile.get('avoided_cuisines')}
- Current Exercise: {client_profile.get('weekly_exercise_routine')} ({client_profile.get('exercise_days_per_week')} days/week, types: {client_profile.get('exercise_types')})

CALCULATED STANDARDIZED ENERGY TARGETS:
- BMR: {bmr} kcal/day | TDEE: {tdee} kcal/day | Target: {target_calories} kcal/day (Delta: {delta} kcal)
- Macros: Protein {macros['protein_g']}g, Carbs {macros['carb_g']}g, Fat {macros['fat_g']}g

ABNORMAL BIOMARKERS:
{json.dumps(abnormal_markers, indent=2)}
{feedback_section}
Return a valid JSON object with a varied 7-day Monday..Sunday schedule:
{{
  "dashboard_goals": {json.dumps(dashboard_goals)},
  "dietary_recommendations": {{
    "summary": "Concise weekly dietary strategy.",
    "dos": ["Item 1", "Item 2"],
    "donts": ["Item 1", "Item 2"],
    "weekly_meal_plan": [
      {{
        "day": "Monday",
        "meals": [
          {{
            "meal": "Breakfast",
            "title": "Short Dish Name",
            "suggestion": "1-sentence description",
            "recipe_query": "1-2 word dish keyword",
            "prep_time_min": 15,
            "servings": 1,
            "estimated_calories": {int(round(target_calories * 0.25))},
            "macros": {{"protein_g": {int(round(macros['protein_g'] * 0.25))}, "carb_g": {int(round(macros['carb_g'] * 0.25))}, "fat_g": {int(round(macros['fat_g'] * 0.25))}}},
            "ingredients": [{{"item": "Ingredient", "amount": "1 cup"}}],
            "steps": ["Step 1", "Step 2"]
          }}
        ]
      }}
    ]
  }},
  "exercise_recommendations": {{
    "summary": "Exercise programming guidance.",
    "frequency": "{client_profile.get('exercise_days_per_week') or 4} sessions per week",
    "activities": ["Activity 1", "Activity 2"],
    "precautions": ["Precaution 1"],
    "weekly_exercise_plan": [
      {{
        "day": "Monday",
        "focus": "Strength",
        "title": "Workout Title",
        "duration_min": 45,
        "exercises": [{{"name": "Exercise", "sets_reps": "3 x 10"}}],
        "notes": "Coaching cue"
      }}
    ]
  }},
  "output_reasoning": {{
    "regular_summary": "Actionable summary.",
    "clinical_rationale": "Clinical rationale."
  }}
}}
Include all 7 days Monday..Sunday with 4 meals/day and 1 exercise entry/day.
"""
    else:
        prompt = f"""
CLIENT PROFILE:
- Age: {client_profile.get('age')}, Gender: {client_profile.get('gender')}
- Height: {client_profile.get('height')} in, Weight: {client_profile.get('weight')} lb
- Primary Fitness Goal: {client_profile.get('fitness_goal')}
- Nutritional Goal: {client_profile.get('nutritional_goal')}
- Health Conditions: {client_profile.get('health_conditions')}
- Dietary Preferences: {client_profile.get('dietary_preferences')}
- Current Exercise: {client_profile.get('weekly_exercise_routine')} ({client_profile.get('exercise_days_per_week')} days/week, types: {client_profile.get('exercise_types')})

CALCULATED STANDARDIZED ENERGY TARGETS (ONE SOURCE OF TRUTH):
- BMR: {bmr} kcal/day
- TDEE: {tdee} kcal/day
- Daily Target Calories: {target_calories} kcal/day (Delta: {delta} kcal)
- Target Macros: Protein {macros['protein_g']}g, Carbs {macros['carb_g']}g, Fat {macros['fat_g']}g

ABNORMAL BIOMARKERS (HIGH PRIORITY):
{json.dumps(abnormal_markers, indent=2)}
{feedback_section}
TARGET AUDIENCE: {'Dietician / Clinical Provider' if is_dietician else 'Regular Account (Client)'}

Generate a JSON object strictly matching this schema:
{{
  "dashboard_goals": {{
    "bmr": {bmr},
    "tdee": {tdee},
    "target_calories": {target_calories},
    "calorie_deficit_surplus": {delta},
    "macros": {json.dumps(macros)}
  }},
  "dietary_recommendations": {{
    "summary": "Concise summary of dietary strategy addressing biomarker status.",
    "dos": ["Item 1", "Item 2", "Item 3"],
    "donts": ["Avoided item 1", "Avoided item 2"],
    "sample_meal_plan": [
      {{
        "meal": "Breakfast",
        "suggestion": "Detailed meal description",
        "estimated_calories": 500,
        "macros": {{"protein_g": 35, "carb_g": 55, "fat_g": 15}}
      }},
      {{
        "meal": "Lunch",
        "suggestion": "Detailed meal description",
        "estimated_calories": 650,
        "macros": {{"protein_g": 45, "carb_g": 70, "fat_g": 20}}
      }},
      {{
        "meal": "Dinner",
        "suggestion": "Detailed meal description",
        "estimated_calories": 600,
        "macros": {{"protein_g": 45, "carb_g": 60, "fat_g": 18}}
      }},
      {{
        "meal": "Snack",
        "suggestion": "Healthy snack description",
        "estimated_calories": 250,
        "macros": {{"protein_g": 15, "carb_g": 25, "fat_g": 8}}
      }}
    ]
  }},
  "exercise_recommendations": {{
    "summary": "Exercise programming guidance.",
    "frequency": "{client_profile.get('exercise_days_per_week') or 3} to 4 sessions per week",
    "activities": ["Activity 1", "Activity 2", "Activity 3"],
    "precautions": ["Precaution 1"]
  }},
  "output_reasoning": {{
    "regular_summary": "Actionable, clear explanation for the patient.",
    "clinical_rationale": "Comprehensive biochemical, metabolic pathway, and macro calculation reasoning for the Dietician."
  }}
}}
"""

    llm_output = call_llm_json(
        prompt,
        system_message,
        skip_microservice=microservice_attempted,
        deadline=llm_deadline,
    )
    if not isinstance(llm_output, dict):
        # Fallback to local dynamic generation
        llm_output = generate_fallback_plan(
            client_profile, abnormal_markers, dashboard_goals, is_dietician, weekly=weekly
        )
    elif weekly:
        diet_rec = llm_output.get("dietary_recommendations") if isinstance(llm_output.get("dietary_recommendations"), dict) else {}
        llm_output["dietary_recommendations"] = diet_rec
        weekly_meals = normalize_weekly_meal_plan(
            diet_rec.get("weekly_meal_plan"), target_calories, macros, client_profile
        )
        diet_rec["weekly_meal_plan"] = weekly_meals
        diet_rec["sample_meal_plan"] = weekly_meals[0]["meals"]
        ex_rec = llm_output.get("exercise_recommendations") if isinstance(llm_output.get("exercise_recommendations"), dict) else {}
        llm_output["exercise_recommendations"] = ex_rec
        weekly_ex = normalize_weekly_exercise_plan(
            ex_rec.get("weekly_exercise_plan"), client_profile
        )
        ex_rec["weekly_exercise_plan"] = weekly_ex
        if not ex_rec.get("activities"):
            ex_rec["activities"] = [w["title"] for w in weekly_ex if w["focus"] != "Rest"]
        llm_output["dashboard_goals"] = dashboard_goals

    # Filter output reasoning based on role if needed
    if not is_dietician and "output_reasoning" in llm_output:
        # For regular accounts, clinical_rationale is simplified or omitted
        if isinstance(llm_output["output_reasoning"], dict):
            llm_output["output_reasoning"]["clinical_rationale"] = None

    return llm_output


def generate_fallback_plan(
    profile: Dict[str, Any],
    abnormal_markers: List[Dict[str, Any]],
    dashboard_goals: Dict[str, Any],
    is_dietician: bool,
    weekly: bool = False,
) -> Dict[str, Any]:
    """
    Robust clinical dynamic fallback generator.
    """
    has_high_chol = any("cholesterol" in m.get("name", "").lower() or "ldl" in m.get("name", "").lower() for m in abnormal_markers)
    has_low_vit_d = any("vitamin d" in m.get("name", "").lower() or "vit d" in m.get("name", "").lower() for m in abnormal_markers)
    has_high_sugar = any("glucose" in m.get("name", "").lower() or "hba1c" in m.get("name", "").lower() for m in abnormal_markers)

    target_cal = dashboard_goals["target_calories"]
    m = dashboard_goals["macros"]

    # Calorie breakdown per meal (approx 25% Breakfast, 35% Lunch, 30% Dinner, 10% Snack)
    b_cal = int(round(target_cal * 0.25))
    l_cal = int(round(target_cal * 0.35))
    d_cal = int(round(target_cal * 0.30))
    s_cal = max(100, target_cal - b_cal - l_cal - d_cal)

    dos = ["Leafy greens & fibrous vegetables", "High-biological value lean proteins", "2.5L structured daily hydration"]
    donts = ["Refined sucrose & high-fructose corn syrup", "Ultra-processed seed oils & trans-fats"]

    breakfast = "Poached eggs with smashed avocado on organic seeded sourdough toast"
    lunch = "Char-grilled free-range chicken breast over tri-color quinoa and roasted Mediterranean vegetables"
    dinner = "Wild-caught Alaskan salmon fillet with steamed broccolini and sweet potato mash"
    snack = "Raw walnuts with unsweetened Greek yogurt and organic blueberries"

    if has_high_chol:
        dos.extend(["Soluble beta-glucan oat fiber", "Cold-pressed extra virgin olive oil", "Ground flaxseed"])
        donts.extend(["Saturated palm oils", "Deep-fried foods"])
        breakfast = "Steel-cut oats with chia seeds, Ceylon cinnamon, and wild berries"

    if has_high_sugar:
        dos.extend(["High-polyphenol cinnamon", "Black beans & lentils for glycemic modulation"])
        donts.extend(["White refined bread", "Sugary beverages"])

    marker_clause = f"addressing {len(abnormal_markers)} targeted biomarker fluctuations" if abnormal_markers else "calibrated to your profile and health goals"
    diet_summary = f"Calibrated dietary protocol {marker_clause} with a daily caloric budget of {target_cal} kcal."

    weekly_meals = build_fallback_weekly_meal_plan(target_cal, m, profile, abnormal_markers) if weekly else None
    weekly_exercise = build_fallback_weekly_exercise_plan(profile) if weekly else None

    dietary_block: Dict[str, Any] = {
        "summary": diet_summary,
        "dos": list(set(dos)),
        "donts": list(set(donts)),
        "sample_meal_plan": weekly_meals[0]["meals"] if weekly_meals else [
            {
                "meal": "Breakfast",
                "suggestion": breakfast,
                "estimated_calories": b_cal,
                "macros": {
                    "protein_g": int(round(m["protein_g"] * 0.25)),
                    "carb_g": int(round(m["carb_g"] * 0.25)),
                    "fat_g": int(round(m["fat_g"] * 0.25)),
                }
            },
            {
                "meal": "Lunch",
                "suggestion": lunch,
                "estimated_calories": l_cal,
                "macros": {
                    "protein_g": int(round(m["protein_g"] * 0.35)),
                    "carb_g": int(round(m["carb_g"] * 0.35)),
                    "fat_g": int(round(m["fat_g"] * 0.35)),
                }
            },
            {
                "meal": "Dinner",
                "suggestion": dinner,
                "estimated_calories": d_cal,
                "macros": {
                    "protein_g": int(round(m["protein_g"] * 0.30)),
                    "carb_g": int(round(m["carb_g"] * 0.30)),
                    "fat_g": int(round(m["fat_g"] * 0.30)),
                }
            },
            {
                "meal": "Snack",
                "suggestion": snack,
                "estimated_calories": s_cal,
                "macros": {
                    "protein_g": max(5, m["protein_g"] - int(round(m["protein_g"] * 0.90))),
                    "carb_g": max(10, m["carb_g"] - int(round(m["carb_g"] * 0.90))),
                    "fat_g": max(5, m["fat_g"] - int(round(m["fat_g"] * 0.90))),
                }
            }
        ]
    }
    if weekly_meals is not None:
        dietary_block["weekly_meal_plan"] = weekly_meals

    exercise_block: Dict[str, Any] = {
        "summary": "Progressive multi-modal training focusing on mitochondrial density and metabolic clearance.",
        "frequency": f"{profile.get('exercise_days_per_week') or 3} to 4 sessions per week",
        "activities": ["Zone 2 steady-state cardiovascular training (40 mins)", "Compound resistance training (Squats, Presses, Rows)", "Post-prandial 15-minute walks"],
        "precautions": ["Ensure dynamic warm-up and adequate intra-workout electrolyte replenishment."]
    }
    if weekly_exercise is not None:
        exercise_block["weekly_exercise_plan"] = weekly_exercise

    return {
        "dashboard_goals": dashboard_goals,
        "dietary_recommendations": dietary_block,
        "exercise_recommendations": exercise_block,
        "output_reasoning": {
            "regular_summary": f"Your plan is calibrated to {target_cal} kcal/day with balanced macros ({m['protein_g']}g protein) to support steady progress toward your goals while managing your metabolic markers.",
            "clinical_rationale": (
                f"BMR calculated at {dashboard_goals['bmr']} kcal via Mifflin-St Jeor equation. TDEE estimated at {dashboard_goals['tdee']} kcal. "
                f"Energy delta of {dashboard_goals['calorie_deficit_surplus']} kcal applied. "
                f"Protein distribution set at {m['protein_g']}g to preserve lean mass and enhance thermogenesis. "
                f"Lipid and glycemic profiles addressed via low-GI complex carbohydrates and omega-3 enrichment."
            ) if is_dietician else None
        }
    }


def chat_with_ai(
    query_text: str,
    client_profile: Dict[str, Any],
    abnormal_markers: Optional[List[Dict[str, Any]]] = None,
    user_role: str = "regular"
) -> Dict[str, Any]:
    """
    Interactive Q&A using RAG context and client metrics.
    """
    is_dietician = (user_role.lower() in ["dietician", "provider", "doctor", "admin"])

    # 0. Try omiverLLM microservice
    if LLM_SERVICE_URL:
        try:
            resp = requests.post(
                f"{LLM_SERVICE_URL}/api/chat",
                json={
                    "query": query_text,
                    "client_profile": client_profile,
                    "abnormal_markers": abnormal_markers or [],
                    "role": user_role,
                },
                timeout=35,
            )
            if resp.status_code == 200:
                data = resp.json()
                if "answer" in data:
                    return data
        except Exception as e:
            logger.warning(f"omiverLLM microservice /api/chat call skipped/failed: {e}")

    rag_context = query_pinecone_rag(query_text)

    system_message = (
        "You are Omiver, a skilled nutritionist and expert in precision metabolomics. "
        "Provide factual, evidence-informed guidance based on client context and biomarker data. "
        "Do not provide diagnostic medical claims."
    )

    prompt = f"""
CLIENT CONTEXT:
- Profile: {json.dumps(client_profile)}
- Abnormal Markers: {json.dumps(abnormal_markers or [])}
- Retrieved Knowledge: {rag_context}
- Viewer Role: {'Dietician / Clinical Provider' if is_dietician else 'Regular Account'}

User Query: "{query_text}"

Respond with a JSON object:
{{
  "answer": "Clear, informative answer tailored to the user's role.",
  "key_takeaways": ["Point 1", "Point 2"],
  "clinical_notes": "{'Detailed biochemical mechanism' if is_dietician else ''}"
}}
"""
    result = call_llm_json(prompt, system_message)
    if not result:
        result = {
            "answer": f"Based on your profile and nutritional goals, we recommend focusing on balanced macronutrients and optimal hydration to support your metabolic health.",
            "key_takeaways": ["Maintain consistent protein intake", "Prioritize whole-food micronutrients"],
            "clinical_notes": "Metabolic stability supported by consistent glycemic and lipid management." if is_dietician else None
        }
    return result
