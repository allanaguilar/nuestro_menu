import time

from django.conf import settings
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db import connection
from django.http import FileResponse, JsonResponse
from django.http import Http404
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.views import View
from django.views.generic import TemplateView

from apps.baby.selectors import baby_meals_on
from apps.chores.selectors import open_chores
from apps.shopping.selectors import pending_count
from apps.core.house_chat import house_messages, message_payload, speak
from apps.core.mixins import HouseholdRequiredMixin
from apps.core.summary import summary_for
from apps.recipes.ai import RecipeReadError
from apps.core.week import monday_of, weekday_label, weekday_short, week_dates
from apps.households.selectors import get_user_membership
from apps.meal_plans.forms import ChangeDishForm
from apps.meal_plans.selectors import get_plan_for_week
from apps.recipes.selectors import list_active_recipes, recipe_count


class HealthView(View):
    def get(self, request):
        started = time.perf_counter()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1")
                cursor.fetchone()
        except Exception as exc:
            return JsonResponse(
                {
                    "status": "error",
                    "database": False,
                    "database_ms": _elapsed_ms(started),
                    "error": type(exc).__name__,
                },
                status=503,
            )
        return JsonResponse(
            {
                "status": "ok",
                "database": True,
                "database_ms": _elapsed_ms(started),
            }
        )


class WakeView(View):
    """Respuesta inmediata para que Render arranque sin abrir Neon."""

    def get(self, request):
        return JsonResponse({"status": "ok"})


def _elapsed_ms(started):
    return int((time.perf_counter() - started) * 1000)


class HomeView(LoginRequiredMixin, View):
    def get(self, request):
        membership = get_user_membership(request.user)
        if membership is None:
            return redirect("households:onboarding")
        return redirect("core:dashboard")


class DashboardView(HouseholdRequiredMixin, TemplateView):
    template_name = "core/dashboard.html"

    def get_week_start(self):
        raw = self.request.GET.get("semana")
        if not raw:
            return monday_of(timezone.localdate())
        try:
            from datetime import datetime

            return monday_of(datetime.strptime(raw, "%Y-%m-%d").date())
        except ValueError as exc:
            raise Http404("Semana no válida.") from exc

    def get_context_data(self, **kwargs):
        from datetime import timedelta

        context = super().get_context_data(**kwargs)
        today = timezone.localdate()
        current_week = monday_of(today)
        week_start = self.get_week_start()
        plan = get_plan_for_week(self.request.household, week_start)
        today_plan = plan if week_start == current_week else get_plan_for_week(
            self.request.household, current_week
        )
        entry_map = {}
        if plan:
            entry_map = {item.day: item for item in plan.entries.select_related("recipe")}
        entries = []
        for day in week_dates(week_start):
            entry = entry_map.get(day)
            form = ChangeDishForm(
                household=self.request.household,
                current=entry.recipe_id if entry else None,
                auto_id=f"id_%s_{day.isoformat()}",
            )
            form.fields["recipe"].widget.attrs["data-day"] = day.isoformat()
            if entry:
                source = (
                    "elegido a mano"
                    if entry.selection_source == "manual"
                    else "propuesto"
                )
                form.fields["recipe"].widget.attrs["data-current"] = str(entry.recipe_id)
                form.fields["recipe"].widget.attrs["data-source"] = source
            entries.append(
                {
                    "date": day,
                    "label": weekday_label(day),
                    "short": weekday_short(day),
                    "is_today": day == today,
                    "entry": entry,
                    "form": form,
                }
            )
        today_entry = None
        if today_plan:
            today_entry = today_plan.entries.filter(day=today).select_related("recipe").first()
        baby = baby_meals_on(self.request.household, today)
        context.update(
            {
                "today": today,
                "today_entry": today_entry,
                "today_plan": today_plan,
                "week_start": week_start,
                "prev_week": week_start - timedelta(days=7),
                "next_week": week_start + timedelta(days=7),
                "current_week": current_week,
                "plan": plan,
                "entries": entries,
                "recipe_total": recipe_count(self.request.household),
                "active_recipes": list_active_recipes(self.request.household).count(),
                "recipe_count": list_active_recipes(self.request.household).count(),
                "baby_lunch": baby.get("comida"),
                "baby_snack": baby.get("merienda"),
                "shopping_pending": pending_count(self.request.household),
                "chore_pending": open_chores(self.request.household, today)["pending"],
            }
        )
        return context


def home_for_week(week_start):
    url = reverse("core:dashboard")
    if week_start != monday_of(timezone.localdate()):
        return f"{url}?semana={week_start.isoformat()}"
    return url


class OfflineView(TemplateView):
    template_name = "offline.html"


class ServiceWorkerView(View):
    def get(self, request):
        path = settings.BASE_DIR / "static" / "service-worker.js"
        response = FileResponse(path.open("rb"), content_type="application/javascript")
        response["Service-Worker-Allowed"] = "/"
        response["Cache-Control"] = "no-cache"
        return response


class InstallView(HouseholdRequiredMixin, TemplateView):
    template_name = "core/install.html"


class HouseChatView(HouseholdRequiredMixin, View):
    def get(self, request):
        rows = house_messages(request.household, request.user).order_by("created_at")
        return JsonResponse({"messages": [message_payload(row) for row in rows]})

    def post(self, request):
        text = request.POST.get("text") or ""
        if not " ".join(text.split()):
            return JsonResponse({"error": "Escribe lo que quieres preguntar."}, status=400)
        try:
            result = speak(request.household, request.user, text, request.FILES.get("foto"))
        except RecipeReadError as exc:
            return JsonResponse({"error": str(exc)}, status=502)
        return JsonResponse(result)


class SummaryView(HouseholdRequiredMixin, TemplateView):
    template_name = "core/summary.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(summary_for(self.request.household))
        return context
