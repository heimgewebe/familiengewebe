"""One answer for forms that were overtaken by another edit: explain and link onwards."""
from django.shortcuts import render


def stale_page(request, member, url, message="Der Eintrag wurde inzwischen geändert."):
    return render(request, "planner/stale.html",
                  {"household": member.household, "message": message, "current_url": url}, status=409)
