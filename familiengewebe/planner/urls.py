from django.urls import path
from django.contrib.auth import views as auth
from . import views, import_views, device_views, widget_views
from .login import PrivateLoginView

urlpatterns = [
    path("login/", PrivateLoginView.as_view(template_name="planner/login.html"), name="login"),
    path("logout/", auth.LogoutView.as_view(), name="logout"),
    path("", views.home, name="home"),
    path("h/<uuid:household_id>/", views.dashboard, name="dashboard"),
    path("h/<uuid:household_id>/add/<str:kind>/", views.add, name="add"),
    path("h/<uuid:household_id>/mark/<str:kind>/<uuid:item_id>/", views.mark, name="mark"),
    path("h/<uuid:household_id>/event/<uuid:item_id>/", views.event_detail, name="event_detail"),
    path("h/<uuid:household_id>/calendar.ics", views.calendar_export, name="calendar_export"),
    path("h/<uuid:household_id>/calendar/import/", import_views.calendar_import, name="calendar_import"),
    path("h/<uuid:household_id>/calendar/devices/", device_views.calendar_devices, name="calendar_devices"),
    path("api/v1/widget/snapshot/", widget_views.widget_snapshot, name="widget_snapshot"),
    path("api/v1/h/<uuid:household_id>/snapshot/", views.snapshot, name="snapshot"),
]
