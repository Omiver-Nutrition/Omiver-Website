import json
import os
from django.conf import settings as django_settings
from django.http import Http404
from django.shortcuts import redirect, render

tickets = [
    {
        "pk": 0,
        "title": "Meal Plan Feedback",
        "email": "plans@omiver.me",
        "snippet": "Thank you for reaching out to Omiver...",
        "description": (
            "Hello James,\n\n"
            "Thank you for reaching out to Omiver with alternative breakfast meal plan suggestions for Sofia. "
            "We have written our feedback regarding your suggestion:\n\n"
            "\"Your veggie egg scramble recipe will be added to Sofia's recommended breakfast meal plan. "
            "We would suggest adding customization with her favorite vegetables, including spinach, broccoli, "
            "mushrooms, peppers. For additional protein, we also recommend adding low-fat cheese. Similarly, "
            "she can also use egg whites instead of whole eggs to lower the recipe's cholesterol levels.\"\n\n"
            "Your suggestion will be taken into account for future meal plan recommendations. If you have "
            "additional feedback regarding your client's meal plans, please do not hesitate to reach out!\n\n"
            "Best Regards,\nMeal Planning Team\nOmiver"
        ),
    },
    {
        "pk": 1,
        "title": "Solution for Your Issue - Login Error",
        "email": "support@omiver.me",
        "snippet": "We sincerely apologize for the inconvenience...",
        "description": (
            "Hello James,\n\n"
            "We sincerely apologize for the inconvenience caused by the difficulty to login. It seems that "
            "the issue you're experiencing is a common one. You can find a detailed solution in this "
            "knowledge base article: faq.omiver.me.\n\n"
            "If you need further assistance or the article doesn't resolve the issue, don't hesitate to reply "
            "to this email.\n\n"
            "Best regards,\nIT Support Team\nOmiver"
        ),
    },
    {
        "pk": 2,
        "title": "Test Kit #4838 Tracking Information",
        "email": "tracking@omiver.me",
        "snippet": "Great news! Your order for an additional...",
        "description": (
            "Hello James,\n\n"
            "Great news! Your order for an additional Omiver Biomarker Test Kit has been shipped and is on its way to you!\n\n"
            "Here are the details:\n"
            "Order Number: #4838\n"
            "Shipping Method: FedEx\n"
            "Tracking Number: 0239480239840293\n"
            "Estimated Delivery Date: 03/11/2025\n\n"
            "You can track your order status anytime using the tracking link above. If you have any questions "
            "or need assistance, please don't hesitate to reach out to us.\n\n"
            "Thank you for choosing us. We hope you enjoy your purchase and look forward to serving you again!\n\n"
            "Best regards,\nTracking Team\nOmiver"
        ),
    },
    {
        "pk": 3,
        "title": "Feature Request Acknowledgement",
        "email": "product@omiver.me",
        "snippet": "Thanks so much for emailing about...",
        "description": (
            "Hello James,\n\n"
            "Thanks so much for emailing about performance tracking from health wearables—that's a great question! "
            "While we don't have a feature like that currently, we are planning on adding something similar to "
            "that in the near future. We will make sure that we reach out to you as soon as this feature goes live.\n\n"
            "Thanks again for reaching out about this and sharing your perspective. Emails like this help keep "
            "our service fresh and new.\n\n"
            "Thanks,\nProduct Team\nOmiver"
        ),
    },
    {
        "pk": 4,
        "title": "Feature Request Feedback",
        "email": "support@omiver.me",
        "snippet": "Thank you for raising a request for...",
        "description": (
            "Hello James,\n\n"
            "Thank you for raising a request for \"Apple Watch Performance Tracking\" on 02/01/2025. We are happy "
            "to tell you that the feature is on our roadmap, and will go live on 04/06/2025. We will inform you "
            "as soon as our feature goes live.\n\n"
            "Thanks for your feedback, it helps us assist you better!\n\n"
            "Thanks,\nIT Support Team\nOmiver"
        ),
    },
]


def _load_demo_profiles():
    data_file = os.path.join(django_settings.BASE_DIR, "demo", "data", "profiles.json")
    with open(data_file, encoding="utf-8") as f:
        return json.load(f)


def _compute_biomarker_cards(biomarkers_dict):
    cards = []
    in_range_count = 0
    for marker, entry in (biomarkers_dict or {}).items():
        if marker == "overall" or not isinstance(entry, dict):
            continue
        low = float(entry.get("low", 0))
        high = float(entry.get("high", 100))
        min_v = float(entry.get("min", low))
        max_v = float(entry.get("max", high))
        val = float(entry.get("value", 0))
        span = high - low if high > low else 1.0

        def _pct(num):
            return max(3.0, min(97.0, ((num - low) / span) * 100.0))

        band_start = max(0.0, min(100.0, ((min_v - low) / span) * 100.0))
        band_end = max(band_start, min(100.0, ((max_v - low) / span) * 100.0))
        in_range = min_v <= val <= max_v
        if in_range:
            in_range_count += 1
            status_label = "Optimal"
        elif val > max_v:
            status_label = "High"
        else:
            status_label = "Low"

        cards.append(
            {
                "marker": marker,
                "value": entry.get("value"),
                "min": entry.get("min"),
                "max": entry.get("max"),
                "in_range": in_range,
                "status_label": status_label,
                "pin_pct": round(_pct(val), 1),
                "band_start": round(band_start, 1),
                "band_width": round(max(4.0, band_end - band_start), 1),
            }
        )

    total = len(cards)
    overall_pct = round((in_range_count / total) * 100) if total else 0
    return cards, in_range_count, total, overall_pct


def _base_context(request, active_nav, uid=None):
    all_profiles = _load_demo_profiles()
    if uid is None:
        uid = request.session.get("profile_id", 0)
    try:
        uid = int(uid)
    except (TypeError, ValueError):
        uid = 0
    if uid < 0 or uid >= len(all_profiles):
        uid = 0
    return {
        "active_nav": active_nav,
        "active_uid": uid,
        "all_profiles": all_profiles,
    }


def support(request):
    ctx = {**_base_context(request, "support"), "tickets": tickets}
    if request.headers.get("HX-Request") == "true":
        return render(request, "dashboard/partials/support.html", ctx)
    return render(request, "dashboard/support.html", ctx)


def ticket_detail_partial(request, pk):
    if pk < 0 or pk >= len(tickets):
        raise Http404("Ticket not found")
    return render(request, "dashboard/ticket_detail_partial.html", tickets[pk])


def dashboard(request):
    uid = request.session.get("profile_id", 0)
    return redirect("profile_page", uid=uid)


def settings(request):
    ctx = _base_context(request, "settings")
    if request.headers.get("HX-Request") == "true":
        return render(request, "dashboard/partials/settings.html", ctx)
    return render(request, "dashboard/settings.html", ctx)


def profile(request, uid):
    all_profiles = _load_demo_profiles()
    if uid < 0 or uid >= len(all_profiles):
        raise Http404("Demo profile not found")
    request.session["profile_id"] = uid
    profile_data = dict(all_profiles[uid])
    biomarker_cards, in_range_count, total_biomarkers, overall_pct = _compute_biomarker_cards(
        profile_data.get("biomarkers")
    )
    profile_data.update(_base_context(request, "profile", uid=uid))
    profile_data.update(
        {
            "biomarker_cards": biomarker_cards,
            "in_range_count": in_range_count,
            "total_biomarkers": total_biomarkers,
            "overall_pct": overall_pct,
        }
    )
    return render(request, "dashboard/profile.html", profile_data)


def plans(request, uid):
    all_profiles = _load_demo_profiles()
    if uid < 0 or uid >= len(all_profiles):
        raise Http404("Demo profile not found")
    request.session["profile_id"] = uid
    profile_data = dict(all_profiles[uid])
    profile_data.update(_base_context(request, "plans", uid=uid))
    return render(request, "dashboard/plans.html", profile_data)


def clients(request):
    ctx = _base_context(request, "clients")
    ctx["profiles"] = ctx["all_profiles"]
    return render(request, "dashboard/clients.html", ctx)


def chatbot(request):
    return render(request, "dashboard/chatbot.html", _base_context(request, "profile"))
