import json
import os
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render


def _load_demo_profiles():
    data_file = os.path.join(settings.BASE_DIR, "demo", "data", "profiles.json")
    with open(data_file, encoding="utf-8") as f:
        return json.load(f)


def index_page(request):
    return render(request, "demo/index.html")


def welcome_page(request, index=0):
    pages = [
        {
            "heading": "Omiver is a Wellness Technology Company",
            "description": (
                "Thank you for your interest in Omiver! Our demo provides an overview "
                "of our full-scale service, our proprietary model, and reporting "
                "platform. You will get the opportunity to try our model through the lens "
                "of our three demo profiles: Marcus Thompson, Sofia Riviera, and Jackson "
                "Lee. Their lifestyle profiles and metabolic data have already been prepared "
                "for your convenience."
            ),
            "cartoon_url": "demo/welcome/1/cartoon.svg",
            "cartoon_alt": "Illustration of reviewing an Omiver profile layout on a phone",
            "photo_url": "demo/welcome/1/athlete.png",
            "photo_alt": "Athlete adjusting a smartphone on their arm",
        },
        {
            "heading": "Nutrition & Fitness Management",
            "description": (
                "Omiver integrates biomarker technology and AI models to provide accessible, "
                "scientifically backed regimens designed for your clients' specific nutrition "
                "and fitness goals."
            ),
            "cartoon_url": "demo/welcome/2/cartoon.svg",
            "cartoon_alt": "Illustration of a provider and client reviewing biomarker charts together",
            "photo_url": "demo/welcome/2/athlete.png",
            "photo_alt": "An athlete running along the lakeshore",
        },
        {
            "heading": "Exclusively for Wellness Purposes",
            "description": (
                "Omiver cannot diagnose you with any disease or condition. Omiver tests are "
                "intended exclusively for wellness purposes and are not intended as a substitute "
                "for medical advice or the advice of a medical professional."
            ),
            "cartoon_url": "demo/welcome/3/cartoon.svg",
            "cartoon_alt": "Illustration of users communicating around the Omiver mobile app",
            "photo_url": "demo/welcome/3/athlete.png",
            "photo_alt": "An athlete stretching with arms raised overhead",
        },
    ]
    try:
        idx = int(index)
    except (TypeError, ValueError):
        idx = 0

    if idx > len(pages) - 1:
        if request.headers.get("HX-Request") == "true":
            response = HttpResponse()
            response["HX-Redirect"] = "/login"
            return response
        return redirect("/login")

    if idx < 0:
        if request.headers.get("HX-Request") == "true":
            response = HttpResponse()
            response["HX-Redirect"] = "/demo/"
            return response
        return redirect("/demo/")

    return render(
        request,
        "demo/welcome.html",
        {
            "page": pages[idx],
            "current_index": idx,
            "step_number": idx + 1,
            "total_steps": len(pages),
            "step_indices": list(range(len(pages))),
            "next_index": idx + 1,
            "prev_index": idx - 1,
            "is_last_step": idx == len(pages) - 1,
        },
    )


@login_required
def select_page(request):
    profile_data = _load_demo_profiles()
    return render(request, "demo/select.html", {"profiles": profile_data})


def profile_detail(request, id):
    all_profiles = _load_demo_profiles()
    if id < 0 or id >= len(all_profiles):
        raise Http404("Demo profile not found")
    profile_data = all_profiles[id]
    request.session["profile_id"] = id
    return render(request, "demo/profile_detail.html", profile_data)


def process(request):
    return render(request, "demo/process.html")


def layout(request):
    return render(request, "demo/two_column_layout.html")


def dashboard(request):
    return render(request, "demo/dashboard.html")
