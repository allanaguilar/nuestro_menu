from datetime import datetime

from django.contrib import messages
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.utils import timezone
from django.views import View

from apps.core.mixins import HouseholdRequiredMixin
from apps.core.views import home_for_week
from apps.core.week import monday_of
from apps.meal_plans.forms import ChangeDishForm
from apps.meal_plans.models import MealPlanEntry
from apps.meal_plans.selectors import get_plan_for_week, list_history
from apps.meal_plans.services.generator import (
    ApprovedPlanProtectedError,
    InsufficientRecipesError,
    generate_week_menu,
)
from apps.meal_plans.services.planning import (
    PlanningError,
    approve_plan,
    change_entry,
    suggest_alternative,
)
from apps.preferences.selectors import preference_map
from apps.recipes.models import Recipe


def _return_to(request, week_start):
    return redirect(home_for_week(week_start))


def _parse_week(value):
    try:
        parsed = datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError) as exc:
        raise Http404("Semana no válida.") from exc
    return monday_of(parsed)


def save_companion_days(request, household, week_start, skip_day):
    saved = []
    for raw in request.POST.getlist("tambien"):
        if "|" not in raw:
            continue
        day_text, recipe_id = raw.split("|", 1)
        try:
            day_date = datetime.strptime(day_text, "%Y-%m-%d").date()
        except ValueError:
            continue
        if day_date == skip_day:
            continue
        recipe = Recipe.objects.filter(pk=recipe_id, household=household).first()
        if recipe is None:
            continue
        change_entry(household, week_start, day_date, recipe)
        saved.append((day_date, recipe))
    return saved


def _wants_instant(request):
    return request.headers.get("X-Instant") == "1"


def _day_payload(request, day, recipe, source):
    prefs = preference_map(request.user, [recipe.pk])
    html = render_to_string(
        "includes/day_detail.html",
        {
            "recipe": recipe,
            "show_title": True,
            "show_actions": True,
            "favorite_ids": {
                recipe_id for recipe_id, pref in prefs.items() if pref.is_favorite
            },
        },
        request=request,
    )
    return {
        "day": day.isoformat(),
        "recipe_id": str(recipe.pk),
        "name": recipe.name,
        "category": recipe.get_category_display(),
        "source": source,
        "detail": html,
    }


def _instant_menu(request, week_start, days):
    plan = get_plan_for_week(request.household, week_start)
    return JsonResponse(
        {
            "ok": True,
            "status": plan.status if plan else "draft",
            "days": days,
        }
    )


class WeeklyMenuView(HouseholdRequiredMixin, View):
    def get(self, request, week_start=None):
        start = _parse_week(week_start) if week_start else monday_of(timezone.localdate())
        return redirect(home_for_week(start))


class GenerateMenuView(HouseholdRequiredMixin, View):
    def post(self, request, week_start):
        start = _parse_week(week_start)
        confirm = request.POST.get("confirm_replace") == "1"
        try:
            generate_week_menu(
                request.household, start, request.user, confirm_replace=confirm
            )
            messages.success(request, "Menú generado como borrador.")
        except ApprovedPlanProtectedError as exc:
            messages.error(request, str(exc))
        except InsufficientRecipesError as exc:
            messages.error(request, str(exc))
        return redirect(home_for_week(start))


class ChangeDishView(HouseholdRequiredMixin, View):
    def post(self, request, week_start, day):
        start = _parse_week(week_start)
        try:
            day_date = datetime.strptime(day, "%Y-%m-%d").date()
        except ValueError as exc:
            raise Http404("Día no válido.") from exc
        form = ChangeDishForm(request.POST, household=request.household)
        if not form.is_valid():
            if _wants_instant(request):
                return JsonResponse({"ok": False, "error": "Elige un plato válido."}, status=400)
            messages.error(request, "Elige un plato válido.")
            return _return_to(request, start)
        try:
            recipe = form.cleaned_data["recipe"]
            change_entry(request.household, start, day_date, recipe)
            others = save_companion_days(request, request.household, start, day_date)
            if _wants_instant(request):
                days = [
                    _day_payload(request, day_date, recipe, "elegido a mano"),
                    *[
                        _day_payload(request, day, other, "elegido a mano")
                        for day, other in others
                    ],
                ]
                return _instant_menu(request, start, days)
            if others:
                messages.success(request, "Platos actualizados.")
            else:
                messages.success(request, "Plato actualizado.")
        except PlanningError as exc:
            if _wants_instant(request):
                return JsonResponse({"ok": False, "error": str(exc)}, status=400)
            messages.error(request, str(exc))
        return _return_to(request, start)


class AlternativeDishView(HouseholdRequiredMixin, View):
    def post(self, request, week_start, day):
        start = _parse_week(week_start)
        try:
            day_date = datetime.strptime(day, "%Y-%m-%d").date()
        except ValueError as exc:
            raise Http404("Día no válido.") from exc
        try:
            others = save_companion_days(request, request.household, start, day_date)
            alternative = suggest_alternative(request.household, start, day_date)
            change_entry(
                request.household,
                start,
                day_date,
                alternative,
                source=MealPlanEntry.Source.ALGORITHM,
            )
            if _wants_instant(request):
                days = [
                    *[
                        _day_payload(request, day, other, "elegido a mano")
                        for day, other in others
                    ],
                    _day_payload(request, day_date, alternative, "propuesto"),
                ]
                return _instant_menu(request, start, days)
            messages.success(request, f"Alternativa: {alternative.name}.")
        except PlanningError as exc:
            if _wants_instant(request):
                return JsonResponse({"ok": False, "error": str(exc)}, status=400)
            messages.error(request, str(exc))
        return redirect(home_for_week(start))


class ApproveMenuView(HouseholdRequiredMixin, View):
    def post(self, request, week_start):
        start = _parse_week(week_start)
        try:
            approve_plan(request.household, start)
            messages.success(request, "Menú aprobado. Quedará en el historial.")
        except PlanningError as exc:
            messages.error(request, str(exc))
        return redirect(home_for_week(start))


class HistoryView(HouseholdRequiredMixin, View):
    def get(self, request):
        plans = list_history(request.household)
        return render(request, "meal_plans/history.html", {"plans": plans})
