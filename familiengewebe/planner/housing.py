"""Projection of existing, permission-filtered tasks. Never fetch linked sites."""
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.core.validators import URLValidator

from .models import Task
from .services import visible

PREFIX = "Wohnungssuche · "
validate = URLValidator(schemes=["https"])


def leads(member):
    return visible(Task, member).filter(title__startswith=PREFIX)


def card(task):
    name = task.title.removeprefix(PREFIX)
    label, _, url = name.rpartition(" ")
    try:
        validate(url)
        target = urlsplit(url)
        if target.username is None and target.hostname and "\\" not in url and label:
            return task, label, url, target.hostname.removeprefix("www.")
    except (ValueError, ValidationError):
        pass
    return task, name, "", ""


def search_context(member, query, page):
    rows = leads(member)
    if query:
        rows = rows.filter(title__icontains=query)
    results = Paginator(rows.order_by("done", "-created_at", "id"), 24).get_page(page)
    return {"housing_page": results, "housing_cards": [card(row) for row in results],
            "housing_open": rows.filter(done=False).count(), "list_query": query}
