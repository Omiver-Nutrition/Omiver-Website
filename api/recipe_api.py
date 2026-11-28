"""
Free external recipe enrichment via TheMealDB (https://www.themealdb.com/api.php).

Enriches LLM-generated meal slots with real dish photography (`image_url`),
external recipe links (`source_url`), and cooking videos (`youtube_url`),
with strict dietary/allergen guardrails, in-process TTL caching, and a
bounded wall-clock budget so external failures never block plan generation.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import copy
import logging
import os
import re
import threading
import time
from typing import Any, Dict, List, Optional, Set, Tuple

import requests

logger = logging.getLogger(__name__)

_CACHE_TTL_SECONDS = 900.0  # 15 minutes
_CACHE_LOCK = threading.Lock()
_QUERY_CACHE: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}

_STOPWORDS = {
    "a", "an", "and", "baked", "bowl", "char", "cooked", "crispy", "dish",
    "fresh", "from", "grilled", "healthy", "homemade", "in", "light", "meal",
    "of", "on", "organic", "over", "pan", "poached", "protein", "quick", "raw",
    "roasted", "savory", "seared", "side", "simple", "steamed", "style",
    "sweet", "the", "to", "warm", "wild", "with",
}

_MEAT_CATEGORIES = {"beef", "chicken", "goat", "lamb", "pork"}
_ANIMAL_CATEGORIES = _MEAT_CATEGORIES | {"seafood"}

_MEAT_TERMS = {
    "bacon", "beef", "brisket", "chicken", "chickens", "chorizo", "duck",
    "goat", "ham", "lamb", "meat", "meatball", "meatballs", "pancetta",
    "pepperoni", "pork", "prosciutto", "salami", "sausage", "sausages",
    "steak", "steaks", "turkey", "veal", "venison",
}
_SEAFOOD_TERMS = {
    "anchovies", "anchovy", "clam", "clams", "cod", "crab", "crabs", "fish",
    "haddock", "halibut", "lobster", "lobsters", "mackerel", "mussel",
    "mussels", "oyster", "oysters", "prawn", "prawns", "salmon", "sardine",
    "sardines", "scallop", "scallops", "seafood", "shrimp", "shrimps",
    "squid", "tilapia", "trout", "tuna",
}
_SHELLFISH_TERMS = {
    "clam", "clams", "crab", "crabs", "lobster", "lobsters", "mussel",
    "mussels", "oyster", "oysters", "prawn", "prawns", "scallop", "scallops",
    "shellfish", "shrimp", "shrimps", "squid",
}
_EGG_TERMS = {"aioli", "egg", "eggs", "mayo", "mayonnaise"}
_DAIRY_TERMS = {
    "brie", "butter", "buttermilk", "casein", "cheddar", "cheese", "cheeses",
    "cream", "creme", "dairy", "feta", "ghee", "gruyere", "halloumi",
    "lactose", "mascarpone", "milk", "mozzarella", "paneer", "parmesan",
    "parmigiano", "pecorino", "ricotta", "whey", "yoghurt", "yogurt",
}
_DAIRY_EGG_HONEY_TERMS = _DAIRY_TERMS | _EGG_TERMS | {"honey"}
_GLUTEN_TERMS = {
    "baguette", "barley", "bread", "breadcrumb", "breadcrumbs", "couscous",
    "crouton", "croutons", "farro", "fettuccine", "flour", "gluten",
    "lasagna", "lasagne", "linguine", "macaroni", "naan", "noodle", "noodles",
    "orzo", "pasta", "pastry", "penne", "pita", "rigatoni", "rye", "seitan",
    "semolina", "sourdough", "spaghetti", "tagliatelle", "tortilla",
    "tortillas", "udon", "wheat",
}
_NUT_TERMS = {
    "almond", "almonds", "cashew", "cashews", "hazelnut", "hazelnuts",
    "macadamia", "nut", "nuts", "peanut", "peanuts", "pecan", "pecans",
    "pistachio", "pistachios", "walnut", "walnuts",
}
_SOY_TERMS = {"edamame", "miso", "soy", "soya", "tamari", "tempeh", "tofu"}
_SESAME_TERMS = {"sesame", "tahini"}


def clear_recipe_cache() -> None:
    """Clear the in-process TheMealDB query cache (useful for tests)."""
    with _CACHE_LOCK:
        _QUERY_CACHE.clear()


def _is_enabled() -> bool:
    return os.getenv("THEMEALDB_ENABLED", "true").strip().lower() not in ("0", "false", "no", "off")


def _api_key() -> str:
    return (os.getenv("THEMEALDB_API_KEY") or "1").strip() or "1"


def _request_timeout() -> float:
    try:
        return max(0.5, float(os.getenv("THEMEALDB_TIMEOUT_SECONDS", "3.0")))
    except ValueError:
        return 3.0


def _total_budget() -> float:
    try:
        return max(0.5, float(os.getenv("THEMEALDB_TOTAL_BUDGET_SECONDS", "6.0")))
    except ValueError:
        return 6.0


def _tokenize(text: str) -> Set[str]:
    return {
        tok for tok in re.findall(r"[a-z]{3,}", (text or "").lower())
        if tok not in _STOPWORDS
    }


def _extract_query_terms(meal: Dict[str, Any]) -> List[str]:
    """Produce up to 2 short search strings for TheMealDB."""
    terms: List[str] = []
    raw_query = str(meal.get("recipe_query") or "").strip()
    if raw_query:
        terms.append(raw_query)

    title = str(meal.get("title") or meal.get("suggestion") or "").strip()
    words = [w for w in re.findall(r"[a-zA-Z]{3,}", title) if w.lower() not in _STOPWORDS]
    if words:
        short = " ".join(words[:2])
        if short.lower() not in {t.lower() for t in terms}:
            terms.append(short)
        if words[0].lower() not in {t.lower() for t in terms}:
            terms.append(words[0])
    return terms[:2]


def _extract_candidate_ingredients(candidate: Dict[str, Any]) -> List[Dict[str, str]]:
    items: List[Dict[str, str]] = []
    for i in range(1, 21):
        ing = str(candidate.get(f"strIngredient{i}") or "").strip()
        if not ing:
            continue
        measure = str(candidate.get(f"strMeasure{i}") or "").strip()
        items.append({"item": ing, "amount": measure or "as needed"})
    return items


def _extract_candidate_steps(candidate: Dict[str, Any]) -> List[str]:
    raw = str(candidate.get("strInstructions") or "").strip()
    if not raw:
        return []
    lines = [line.strip() for line in re.split(r"[\r\n]+", raw) if line.strip()]
    if len(lines) == 1:
        lines = [s.strip() for s in re.split(r"(?<=[.!?])\s+", lines[0]) if s.strip()]
    return lines[:8]


def _parse_allergen_tokens(allergies: str) -> Set[str]:
    if not allergies:
        return set()
    cleaned = allergies.lower().strip()
    if cleaned in ("none", "n/a", "no", "no allergies"):
        return set()
    raw_parts = [p.strip() for p in re.split(r"[,;/\n]+", cleaned) if p.strip()]
    tokens: Set[str] = set()
    for part in raw_parts:
        for w in re.findall(r"[a-z]{3,}", part):
            if w in ("allergy", "allergies", "free", "none", "intolerance", "sensitive"):
                continue
            tokens.add(w)
            if w.endswith("s") and len(w) > 4:
                tokens.add(w[:-1])
    return tokens


def _violates_constraints(
    candidate: Dict[str, Any],
    dietary_preferences: str = "",
    allergies: str = "",
) -> bool:
    category = str(candidate.get("strCategory") or "").strip().lower()
    title_text = str(candidate.get("strMeal") or "").lower()
    ing_names = [item["item"].lower() for item in _extract_candidate_ingredients(candidate)]
    combined_str = " ".join([title_text] + ing_names)
    combined_words = set(re.findall(r"[a-z]+", combined_str))

    diet = (dietary_preferences or "").lower()
    if "vegan" in diet:
        if category in _ANIMAL_CATEGORIES:
            return True
        if combined_words & (_MEAT_TERMS | _SEAFOOD_TERMS | _DAIRY_EGG_HONEY_TERMS):
            return True
    elif "vegetarian" in diet:
        if category in _ANIMAL_CATEGORIES:
            return True
        if combined_words & (_MEAT_TERMS | _SEAFOOD_TERMS):
            return True
    elif "pescatarian" in diet:
        if category in _MEAT_CATEGORIES or (combined_words & _MEAT_TERMS):
            return True

    if "dairy-free" in diet or "dairy free" in diet or "lactose" in diet:
        if combined_words & _DAIRY_TERMS:
            return True

    if "gluten-free" in diet or "gluten free" in diet or "celiac" in diet:
        if category == "pasta" or (combined_words & _GLUTEN_TERMS) or "soy sauce" in combined_str:
            return True

    allergen_tokens = _parse_allergen_tokens(allergies)
    for token in allergen_tokens:
        if token in ("dairy", "milk", "lactose", "casein"):
            if combined_words & _DAIRY_TERMS:
                return True
            continue
        if token in ("gluten", "wheat"):
            if category == "pasta" or (combined_words & _GLUTEN_TERMS) or "soy sauce" in combined_str:
                return True
            continue
        if token in ("fish", "seafood"):
            if category == "seafood" or (combined_words & _SEAFOOD_TERMS):
                return True
            continue
        if token == "shellfish":
            if combined_words & _SHELLFISH_TERMS:
                return True
            continue
        if token in ("egg", "eggs"):
            if combined_words & _EGG_TERMS:
                return True
            continue
        if token in ("nut", "nuts", "treenut"):
            if combined_words & _NUT_TERMS:
                return True
            continue
        if token in ("peanut", "peanuts"):
            if combined_words & {"peanut", "peanuts"}:
                return True
            continue
        if token in ("soy", "soya"):
            if combined_words & _SOY_TERMS:
                return True
            continue
        if token == "sesame":
            if combined_words & _SESAME_TERMS:
                return True
            continue

        # Default: whole-word matching (prevents false matches like "egg" in "eggplant" or "nut" in "butternut")
        if token in combined_words or f"{token}s" in combined_words:
            return True

    return False


def _score_candidate(meal: Dict[str, Any], candidate: Dict[str, Any]) -> float:
    meal_tokens = _tokenize(
        f"{meal.get('recipe_query', '')} {meal.get('title', '')} {meal.get('suggestion', '')}"
    )
    if not meal_tokens:
        return 0.0
    cand_title_tokens = _tokenize(str(candidate.get("strMeal") or ""))
    cand_ing_tokens = _tokenize(
        " ".join(item["item"] for item in _extract_candidate_ingredients(candidate))
    )

    title_overlap = len(meal_tokens & cand_title_tokens)
    ing_overlap = len(meal_tokens & cand_ing_tokens)
    # Require at least one meaningful word overlap in the title or >=2 ingredient overlaps
    if title_overlap == 0 and ing_overlap < 2:
        return 0.0

    score = (title_overlap * 3.0) + (ing_overlap * 1.0)
    if str(candidate.get("strSource") or "").strip():
        score += 0.5
    if str(candidate.get("strMealThumb") or "").strip():
        score += 0.5
    return score


def _fetch_themealdb_search(query: str, timeout: float) -> List[Dict[str, Any]]:
    cache_key = query.lower().strip()
    now = time.monotonic()
    with _CACHE_LOCK:
        cached = _QUERY_CACHE.get(cache_key)
        if cached and (now - cached[0]) < _CACHE_TTL_SECONDS:
            return cached[1]

    url = f"https://www.themealdb.com/api/json/v1/{_api_key()}/search.php"
    try:
        resp = requests.get(url, params={"s": query}, timeout=timeout)
        if resp.status_code != 200:
            return []
        payload = resp.json() or {}
        meals = payload.get("meals") or []
        if not isinstance(meals, list):
            meals = []
    except Exception as exc:
        logger.debug("TheMealDB search failed for %r: %s", query, exc)
        return []

    with _CACHE_LOCK:
        _QUERY_CACHE[cache_key] = (now, meals)
    return meals


def _format_recipe_payload(candidate: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "provider": "themealdb",
        "external_id": str(candidate.get("idMeal") or ""),
        "matched_title": str(candidate.get("strMeal") or ""),
        "image_url": str(candidate.get("strMealThumb") or "").strip(),
        "source_url": str(candidate.get("strSource") or "").strip(),
        "youtube_url": str(candidate.get("strYoutube") or "").strip(),
        "area": str(candidate.get("strArea") or "").strip(),
        "category": str(candidate.get("strCategory") or "").strip(),
    }


def _find_best_candidate(
    meal: Dict[str, Any],
    dietary_preferences: str = "",
    allergies: str = "",
    timeout: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    if not _is_enabled():
        return None
    req_timeout = timeout if timeout is not None else _request_timeout()
    best: Optional[Dict[str, Any]] = None
    best_score = 0.0

    for term in _extract_query_terms(meal):
        candidates = _fetch_themealdb_search(term, timeout=req_timeout)
        for cand in candidates:
            if not isinstance(cand, dict):
                continue
            if _violates_constraints(cand, dietary_preferences=dietary_preferences, allergies=allergies):
                continue
            score = _score_candidate(meal, cand)
            if score > best_score:
                best_score = score
                best = cand
        if best_score >= 3.5:
            break
    return best


def search_recipe_for_meal(
    meal: Dict[str, Any],
    dietary_preferences: str = "",
    allergies: str = "",
    timeout: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """Return normalized TheMealDB recipe metadata for a single meal, or None."""
    best = _find_best_candidate(
        meal,
        dietary_preferences=dietary_preferences,
        allergies=allergies,
        timeout=timeout,
    )
    return _format_recipe_payload(best) if best else None


def enrich_weekly_meals(
    days: List[Dict[str, Any]],
    dietary_preferences: str = "",
    allergies: str = "",
    total_budget_seconds: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """
    Concurrently enrich all meals across a 7-day schedule with TheMealDB metadata.
    Never raises on network/timeout errors; respects an overall wall-clock budget.
    """
    enriched_days = copy.deepcopy(days)
    slots: List[Dict[str, Any]] = []
    for day_obj in enriched_days:
        for meal in day_obj.get("meals", []):
            meal.setdefault("recipe", None)
            slots.append(meal)

    if not slots or not _is_enabled():
        return enriched_days

    budget = total_budget_seconds if total_budget_seconds is not None else _total_budget()
    deadline = time.monotonic() + budget
    per_req_timeout = min(_request_timeout(), budget)

    def _lookup(meal_dict: Dict[str, Any]) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
        remaining = deadline - time.monotonic()
        if remaining <= 0.05:
            return meal_dict, None
        cand = _find_best_candidate(
            meal_dict,
            dietary_preferences=dietary_preferences,
            allergies=allergies,
            timeout=min(per_req_timeout, remaining),
        )
        return meal_dict, cand

    executor = ThreadPoolExecutor(max_workers=6)
    try:
        futures = {executor.submit(_lookup, m): m for m in slots}
        remaining = max(0.01, deadline - time.monotonic())
        try:
            for fut in as_completed(futures, timeout=remaining):
                try:
                    meal_dict, cand = fut.result(timeout=0.05)
                except Exception:
                    continue
                if not cand:
                    continue
                meal_dict["recipe"] = _format_recipe_payload(cand)
                if not meal_dict.get("ingredients"):
                    meal_dict["ingredients"] = _extract_candidate_ingredients(cand)
                if not meal_dict.get("steps"):
                    meal_dict["steps"] = _extract_candidate_steps(cand)
        except TimeoutError:
            logger.info("TheMealDB enrichment reached %.1fs budget; remaining slots fall back to LLM recipes.", budget)
    finally:
        executor.shutdown(wait=False, cancel_futures=True)

    return enriched_days
