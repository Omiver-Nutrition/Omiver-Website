"""Nutritionist / provider Biomarker Delta Report generator.

Builds a chronological multi-test biomarker delta profile (incorporating user
health profile, dietary preferences, allergies, and optional clinician notes),
calls the omiverLLM microservice (`POST /api/rag/report`), and falls back cleanly
to a deterministic HTML delta report when the LLM service is unavailable.
"""

from datetime import date
from html import escape
import logging
import os
import re
from typing import Any, Dict, List, Optional, Tuple

import requests

from api.ai_calculator import (
    calculate_bmr_and_tdee,
    calculate_macronutrients,
    calculate_target_calories,
    inches_to_cm,
    pounds_to_kg,
)
from api.biomarker_report_formatter import parse_biomarker_report_html
from api.llm_engine import (
    build_fallback_weekly_exercise_plan,
    build_fallback_weekly_meal_plan,
)

logger = logging.getLogger(__name__)
LLM_SERVICE_URL = os.getenv("LLM_SERVICE_URL", "http://llm:8501").rstrip("/")


def _compute_age(dob) -> Optional[int]:
    if not dob:
        return None
    today = date.today()
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


def _format_num(val: float) -> str:
    if abs(val) >= 100:
        return f"{val:,.0f}"
    if float(val).is_integer():
        return str(int(val))
    return f"{val:.2f}".rstrip("0").rstrip(".")


def _strip_code_fences(raw: str) -> str:
    text = (raw or "").strip()
    m = re.match(r"^```(?:html|HTML)?\s*\n([\s\S]*?)\n```\s*$", text)
    if m:
        return m.group(1).strip()
    return text


def build_client_report_context(
    client,
    tests: List[Any],
    clinician_notes: str = "",
) -> Tuple[Dict[str, Any], List[Dict[str, Any]], Dict[str, Any]]:
    """Build structured person_info, computed biomarker delta rows, and energy targets."""
    age = _compute_age(getattr(client, "date_of_birth", None))
    height_cm = inches_to_cm(getattr(client, "height", None))
    weight_kg = pounds_to_kg(getattr(client, "weight", None))

    bmr, tdee = calculate_bmr_and_tdee(
        weight_kg=weight_kg,
        height_cm=height_cm,
        age=age,
        gender=getattr(client, "gender", None),
        exercise_days_per_week=getattr(client, "exercise_days_per_week", None),
    )
    target_calories, delta_kcal = calculate_target_calories(
        tdee=tdee,
        fitness_goal=getattr(client, "fitness_goal", None),
        nutritional_goal=getattr(client, "nutritional_goal", None),
    )
    macros = calculate_macronutrients(
        target_calories=target_calories,
        weight_kg=weight_kg,
        fitness_goal=getattr(client, "fitness_goal", None),
        nutritional_goal=getattr(client, "nutritional_goal", None),
    )
    energy_targets = {
        "bmr": bmr,
        "tdee": tdee,
        "target_calories": target_calories,
        "calorie_deficit_surplus": delta_kcal,
        "macros": macros,
    }

    # Build chronological test snapshots and per-biomarker series
    test_payloads: List[Dict[str, Any]] = []
    series: Dict[str, Dict[str, Any]] = {}

    for idx, test in enumerate(tests, start=1):
        rec_dt = test.recorded_at.strftime("%Y-%m-%d") if test.recorded_at else f"Session {idx}"
        results_qs = test.results.select_related("biomarker").all()
        test_markers = []
        for res in results_qs:
            bm = res.biomarker
            test_markers.append(
                {
                    "name": bm.name,
                    "category": bm.category,
                    "value": res.value,
                    "unit": bm.unit,
                    "status": res.status,
                    "range_min": bm.range_min,
                    "range_max": bm.range_max,
                }
            )
            entry = series.setdefault(
                bm.name,
                {
                    "name": bm.name,
                    "category": bm.category,
                    "unit": bm.unit,
                    "range_min": bm.range_min,
                    "range_max": bm.range_max,
                    "values_by_test": {},
                    "statuses_by_test": {},
                },
            )
            entry["values_by_test"][test.id] = res.value
            entry["statuses_by_test"][test.id] = res.status

        test_payloads.append(
            {
                "test_number": idx,
                "test_id": test.id,
                "recorded_at": rec_dt,
                "biomarker_count": len(test_markers),
                "results": test_markers,
            }
        )

    # Compute delta summary per biomarker
    computed_deltas: List[Dict[str, Any]] = []
    for entry in series.values():
        ordered_vals = [
            entry["values_by_test"][t.id]
            for t in tests
            if t.id in entry["values_by_test"]
        ]
        ordered_statuses = [
            entry["statuses_by_test"].get(t.id, "")
            for t in tests
            if t.id in entry["values_by_test"]
        ]
        if not ordered_vals:
            continue
        first_v = float(ordered_vals[0])
        last_v = float(ordered_vals[-1])
        latest_status = (ordered_statuses[-1] or "").upper()
        abs_diff = last_v - first_v
        pct_change = ((abs_diff / abs(first_v)) * 100.0) if abs(first_v) > 1e-9 else (100.0 if abs_diff > 0 else 0.0)

        if len(ordered_vals) == 1:
            if latest_status in ("HIGH", "LOW"):
                trajectory = f"Baseline ({latest_status})"
                tone = "spike" if latest_status == "HIGH" else "down"
            else:
                trajectory = f"Baseline ({latest_status or 'Recorded'})"
                tone = "stable"
        else:
            sign = "+" if pct_change >= 0 else ""
            if latest_status == "HIGH" and pct_change >= 20:
                trajectory = f"{sign}{pct_change:.1f}% (Elevated)"
                tone = "spike"
            elif pct_change >= 10:
                trajectory = f"{sign}{pct_change:.1f}% (Increase)"
                tone = "spike" if latest_status == "HIGH" else "up"
            elif pct_change <= -10:
                trajectory = f"{pct_change:.1f}% (Decrease)"
                tone = "down"
            else:
                trajectory = f"{sign}{pct_change:.1f}% (Stable)"
                tone = "stable"

        abnormal_rank = 0 if latest_status in ("HIGH", "LOW") else 1
        computed_deltas.append(
            {
                **entry,
                "latest_status": latest_status or "NORMAL",
                "pct_change": pct_change,
                "trajectory": trajectory,
                "tone": tone,
                "_sort_key": (abnormal_rank, -abs(pct_change), entry["name"]),
            }
        )

    computed_deltas.sort(key=lambda d: d["_sort_key"])

    person_info: Dict[str, Any] = {
        "client_id": client.id,
        "age": age,
        "gender": getattr(client, "gender", "") or "",
        "height_in": getattr(client, "height", None),
        "weight_lb": getattr(client, "weight", None),
        "ethnicity": getattr(client, "ethnicity", "") or "",
        "health_conditions": getattr(client, "health_conditions", "") or "",
        "nutritional_goal": getattr(client, "nutritional_goal", "") or "",
        "fitness_goal": getattr(client, "fitness_goal", "") or "",
        "dietary_preferences": getattr(client, "dietary_preferences", "") or "",
        "preferred_cuisines": getattr(client, "preferred_cuisines", "") or "",
        "avoided_cuisines": getattr(client, "avoided_cuisines", "") or "",
        "allergies": getattr(client, "allergies", "") or "",
        "dietary_preference_mode": getattr(client, "dietary_preference_mode", "") or "",
        "exercise_types": getattr(client, "exercise_types", "") or "",
        "exercise_days_per_week": getattr(client, "exercise_days_per_week", None),
        "weekly_exercise_routine": getattr(client, "weekly_exercise_routine", "") or "",
        "energy_targets": energy_targets,
        "clinician_notes": (clinician_notes or "").strip(),
        "tests": test_payloads,
        "biomarker_deltas": [
            {
                "name": d["name"],
                "category": d["category"],
                "unit": d["unit"],
                "latest_status": d["latest_status"],
                "trajectory": d["trajectory"],
                "values_by_test": {str(k): v for k, v in d["values_by_test"].items()},
            }
            for d in computed_deltas[:25]
        ],
    }
    return person_info, computed_deltas, energy_targets


def _render_fallback_delta_html(
    client,
    tests: List[Any],
    computed_deltas: List[Dict[str, Any]],
    energy_targets: Dict[str, Any],
    clinician_notes: str = "",
) -> str:
    """Build a clean, structured HTML Biomarker Delta Report when LLM is unavailable."""
    timeline_items = []
    test_headers = []
    for idx, test in enumerate(tests, start=1):
        date_str = test.recorded_at.strftime("%Y-%m-%d") if test.recorded_at else f"Session {idx}"
        long_date = test.recorded_at.strftime("%B %d, %Y") if test.recorded_at else date_str
        count = test.results.count()
        timeline_items.append(
            f"<li><strong>Test {idx} (#{test.id}):</strong> {count} biomarkers recorded | Sample Date: {escape(long_date)}</li>"
        )
        test_headers.append(f"<th>Test {idx} ({escape(date_str)})</th>")

    delta_rows_html = []
    for d in computed_deltas[:20]:
        unit = d.get("unit") or ""
        ref_range = f"Ref: {_format_num(d['range_min'])}-{_format_num(d['range_max'])} {unit}".strip()
        cells = []
        for test in tests:
            if test.id in d["values_by_test"]:
                cells.append(f"<td>{escape(_format_num(float(d['values_by_test'][test.id])))} {escape(unit)}</td>")
            else:
                cells.append("<td>-</td>")
        tone_cls = f"trend-{d['tone']}" if d["tone"] in ("spike", "up", "down", "stable") else "trend-stable"
        sig = (
            f"Latest reading status: {d['latest_status']} ({ref_range}). "
            f"Category: {d['category'].replace('_', ' ').title()}."
        )
        delta_rows_html.append(
            "<tr>"
            f"<td><strong>{escape(d['name'])}</strong><br><small>{escape(ref_range)}</small></td>"
            + "".join(cells)
            + f"<td><span class=\"badge {tone_cls}\">{escape(d['trajectory'])}</span></td>"
            + f"<td>{escape(sig)}</td>"
            + "</tr>"
        )

    profile_dict = {
        "dietary_preferences": getattr(client, "dietary_preferences", "") or "Balanced",
        "allergies": getattr(client, "allergies", "") or "",
        "fitness_goal": getattr(client, "fitness_goal", "") or "General Wellness",
        "nutritional_goal": getattr(client, "nutritional_goal", "") or "Balanced Nutrition",
        "exercise_days_per_week": getattr(client, "exercise_days_per_week", None) or 4,
    }
    weekly_meals = build_fallback_weekly_meal_plan(
        energy_targets["target_calories"], energy_targets["macros"], profile_dict
    )
    weekly_workouts = build_fallback_weekly_exercise_plan(profile_dict)

    diet_rows_html = []
    for day_obj in weekly_meals:
        slots = {m["meal"]: m["title"] for m in day_obj.get("meals", [])}
        focus = f"Calibrated to ~{energy_targets['target_calories']} kcal/day ({profile_dict['dietary_preferences']})."
        diet_rows_html.append(
            "<tr>"
            f"<td><strong>{escape(day_obj['day'])}</strong></td>"
            f"<td>{escape(slots.get('Breakfast', '-'))}</td>"
            f"<td>{escape(slots.get('Lunch', '-'))}</td>"
            f"<td>{escape(slots.get('Dinner', '-'))}</td>"
            f"<td>{escape(slots.get('Snack', '-'))}</td>"
            f"<td>{escape(focus)}</td>"
            "</tr>"
        )

    ex_rows_html = []
    for day_obj in weekly_workouts:
        workouts = day_obj.get("workouts", [])
        if workouts:
            w0 = workouts[0]
            protocol = "; ".join(f"{w['title']} ({w.get('duration_minutes', 30)} min)" for w in workouts)
            intensity = f"{w0.get('intensity', 'Moderate')} | {day_obj.get('total_minutes', 30)} mins"
            rationale = w0.get("notes") or "Supports metabolic conditioning and recovery."
        else:
            protocol = "Active recovery and mobility"
            intensity = "Low | 20 mins"
            rationale = "Promotes systemic recovery."
        ex_rows_html.append(
            "<tr>"
            f"<td><strong>{escape(day_obj['day'])}</strong></td>"
            f"<td>{escape(day_obj.get('focus', 'Training'))}</td>"
            f"<td>{escape(protocol)}</td>"
            f"<td>{escape(intensity)}</td>"
            f"<td>{escape(rationale)}</td>"
            "</tr>"
        )

    abnormal = [d["name"] for d in computed_deltas if d["latest_status"] in ("HIGH", "LOW")]
    insights_li = [
        (
            f"<li><strong>Energy &amp; Macro Calibration:</strong> Daily target set to "
            f"{energy_targets['target_calories']} kcal/day (BMR {energy_targets['bmr']} kcal, "
            f"TDEE {energy_targets['tdee']} kcal; Protein {energy_targets['macros']['protein_g']}g, "
            f"Carbs {energy_targets['macros']['carb_g']}g, Fat {energy_targets['macros']['fat_g']}g).</li>"
        ),
        (
            f"<li><strong>Dietary &amp; Safety Alignment:</strong> Tailored to {escape(profile_dict['dietary_preferences'])} "
            f"preferences"
            + (f" while strictly avoiding {escape(profile_dict['allergies'])}." if profile_dict["allergies"] else ".")
            + "</li>"
        ),
    ]
    if abnormal:
        insights_li.append(
            f"<li><strong>Priority Biomarkers to Monitor:</strong> {', '.join(escape(n) for n in abnormal[:6])} "
            "showed out-of-range readings in the most recent test and should be prioritized for follow-up.</li>"
        )
    if clinician_notes.strip():
        insights_li.append(
            f"<li><strong>Nutritionist Clinical Note:</strong> {escape(clinician_notes.strip())}</li>"
        )

    return (
        "<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"UTF-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        "<title>Biomarker Delta Analysis &amp; Intervention Report</title></head><body>"
        "<div class=\"container\">"
        "<h1>Biomarker Delta Analysis &amp; Intervention Report</h1>"
        "<h2>Testing Timeline (Chronological Order)</h2>"
        f"<div class=\"timeline-card\"><ul>{''.join(timeline_items)}</ul></div>"
        "<h2>Biomarker Delta Analysis</h2>"
        "<table><thead><tr>"
        "<th>Biomarker / Reference</th>"
        f"{''.join(test_headers)}"
        "<th>Trajectory (&Delta;)</th>"
        "<th>Physiological Significance</th>"
        f"</tr></thead><tbody>{''.join(delta_rows_html)}</tbody></table>"
        "<h2>Insights from Metabolomics Research</h2>"
        f"<ul>{''.join(insights_li)}</ul>"
        "<h2>Weekly Diet Plan</h2>"
        "<table><thead><tr><th>Day</th><th>Breakfast</th><th>Lunch</th><th>Dinner</th><th>Snacks</th><th>Focus</th></tr></thead>"
        f"<tbody>{''.join(diet_rows_html)}</tbody></table>"
        "<h2>Weekly Exercise Plan</h2>"
        "<table><thead><tr><th>Day</th><th>Workout Focus</th><th>Detailed Protocol</th><th>Target Intensity &amp; Duration</th><th>Rationale</th></tr></thead>"
        f"<tbody>{''.join(ex_rows_html)}</tbody></table>"
        "</div></body></html>"
    )


def generate_biomarker_delta_report(
    client,
    tests: List[Any],
    clinician_notes: str = "",
) -> Tuple[str, str]:
    """Generate an HTML Biomarker Delta Report via omiverLLM with deterministic fallback.

    Returns:
        (report_html, source) where source is "llm" or "fallback".
    """
    person_info, computed_deltas, energy_targets = build_client_report_context(
        client, tests, clinician_notes=clinician_notes
    )

    prompt = (
        "Generate a clean HTML Biomarker Delta Analysis & Intervention Report comparing the "
        "client's chronological test sessions, honoring their dietary preferences, allergies, "
        "energy targets, and any clinician notes."
    )
    if clinician_notes.strip():
        prompt += f" Nutritionist focus: {clinician_notes.strip()}"

    try:
        resp = requests.post(
            f"{LLM_SERVICE_URL}/api/rag/report",
            json={"person_info": person_info, "query": [prompt]},
            timeout=75,
        )
        if resp.status_code == 200:
            data = resp.json() if hasattr(resp, "json") else {}
            raw_html = _strip_code_fences(str(data.get("report") or ""))
            parsed = parse_biomarker_report_html(raw_html)
            if raw_html and (
                parsed["deltas"] or parsed["insights"] or parsed["timeline"] or parsed["summary_paragraphs"]
            ):
                return raw_html, "llm"
    except Exception as exc:
        logger.warning("omiverLLM /api/rag/report failed, using deterministic delta report fallback: %s", exc)

    fallback_html = _render_fallback_delta_html(
        client, tests, computed_deltas, energy_targets, clinician_notes=clinician_notes
    )
    return fallback_html, "fallback"
