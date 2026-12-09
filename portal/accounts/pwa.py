from django.http import JsonResponse
from django.shortcuts import render
from django.templatetags.static import static
from django.urls import reverse
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_safe


@require_safe
def manifest(request):
    home = reverse("home")
    return JsonResponse({
        "id": home,
        "name": "SJ業務ポータル",
        "short_name": "SJポータル",
        "lang": "ja",
        "start_url": home,
        "scope": home,
        "display": "standalone",
        "background_color": "#0b0c0f",
        "theme_color": "#0b0c0f",
        "icons": [
            {"src": static(f"portal/app-{size}.png"), "sizes": f"{size}x{size}", "type": "image/png", "purpose": "any maskable"}
            for size in (192, 512)
        ],
    }, content_type="application/manifest+json", json_dumps_params={"ensure_ascii": False})


@require_safe
@cache_control(no_cache=True)
def service_worker(request):
    return render(request, "accounts/service_worker.js", content_type="text/javascript")
