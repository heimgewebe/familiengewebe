"""Projection of existing, permission-filtered tasks. Never fetch linked sites."""
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.core.validators import URLValidator
from django.db.models import Case, IntegerField, Q, Value, When

from .models import Task
from .services import visible

PREFIX = "Wohnungssuche · "
PROFILE_PREFIX = PREFIX + "[P] "
# The one definition of a housing entry, for the housing view and for lists that leave them out.
IS_LEAD = Q(title__startswith=PREFIX)
STRATEGIES = {
    "K": ("short", "Kurzfristig · Verfügbarkeit prüfen"),
    "L": ("long", "Langfristig"),
    "M": ("participate", "Langfristig · Mitgestalten"),
    "E": ("initiative", "Langfristig · Eigene Initiative"),
    "?": ("unknown", "Zeithorizont unklar"),
}
FILTERS = [
    ("@langfristig", "Langfristig"),
    ("@mitgestalten", "Mitgestalten"),
    ("@initiative", "Eigene Initiative"),
    ("@kurzfristig", "Kurzfristig"),
    ("@unklar", "Unklar"),
]
validate = URLValidator(schemes=["https"])


def leads(member):
    return visible(Task, member).filter(IS_LEAD)


def strategy_match(*codes):
    condition = Q(pk__in=[])
    for code in codes:
        condition |= Q(title__startswith=PREFIX + f"[{code}] ")
    return condition


def card(task):
    name = task.title.removeprefix(PREFIX)
    code = "?"
    if len(name) >= 4 and name[0] == "[" and name[2:4] == "] " and name[1] in STRATEGIES:
        code, name = name[1], name[4:]
    key, caption = STRATEGIES[code]
    label, _, url = name.rpartition(" ")
    try:
        validate(url)
        target = urlsplit(url)
        if target.username is None and target.hostname and "\\" not in url and label:
            return task, label, url, target.hostname.removeprefix("www."), key, caption
    except (ValueError, ValidationError):
        pass
    return task, name, "", "", key, caption


def search_context(member, query, page):
    rows = leads(member)
    profiles = list(rows.filter(title__startswith=PROFILE_PREFIX, done=False).order_by("-created_at", "id")[:8])
    rows = rows.exclude(title__startswith=PROFILE_PREFIX)
    long_term = strategy_match("L", "M", "E")
    known = strategy_match("L", "M", "E", "K")
    criteria = {
        "@langfristig": long_term,
        "@mitgestalten": strategy_match("M", "E"),
        "@initiative": strategy_match("E"),
        "@kurzfristig": strategy_match("K"),
        "@unklar": ~known,
    }
    active_filter = query if query in criteria else ""
    if active_filter:
        rows = rows.filter(criteria[active_filter])
    elif query:
        rows = rows.filter(title__icontains=query)
    priority = Case(When(long_term, then=Value(0)),
                    When(strategy_match("K"), then=Value(1)),
                    default=Value(2), output_field=IntegerField())
    results = Paginator(rows.order_by("done", priority, "-created_at", "id"), 24).get_page(page)
    return {
        "housing_page": results,
        "housing_cards": [card(row) for row in results],
        "housing_open": rows.filter(done=False).count(),
        "housing_profiles": [(row, row.title.removeprefix(PROFILE_PREFIX)) for row in profiles],
        "housing_filters": FILTERS,
        "housing_active_filter": active_filter,
        "housing_search_query": "" if active_filter else query,
        "list_query": query,
    }
