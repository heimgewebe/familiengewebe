from django.urls import path
from . import views, import_views, device_views, widget_views, pwa_views, offline_sync, appearance_views
from .login import PrivateLoginView

urlpatterns = [
    path("login/", PrivateLoginView.as_view(template_name="planner/login.html"), name="login"),
    path("logout/", pwa_views.PrivateLogoutView.as_view(), name="logout"),
    path("", views.home, name="home"),
    path("offline/", pwa_views.offline_page, name="offline"),
    path("service-worker.js", pwa_views.service_worker, name="service_worker"),
    path("h/<uuid:household_id>/", views.dashboard, name="dashboard"),
    path("h/<uuid:household_id>/add/<str:kind>/", views.add, name="add"),
    path("h/<uuid:household_id>/take/<uuid:item_id>/", views.responsibility, name="responsibility"),
    path("h/<uuid:household_id>/take/<str:kind>/<uuid:item_id>/", views.responsibility, name="list_responsibility"),
    path("h/<uuid:household_id>/prepare/<uuid:item_id>/", views.prepare_event, name="prepare_event"),
    path("h/<uuid:household_id>/mark/<str:kind>/<uuid:item_id>/", views.mark, name="mark"),
    path("h/<uuid:household_id>/item/<str:kind>/<uuid:item_id>/", views.item_detail, name="item_detail"),
    path("h/<uuid:household_id>/event/<uuid:item_id>/", views.event_detail, name="event_detail"),
    path("h/<uuid:household_id>/calendar.ics", views.calendar_export, name="calendar_export"),
    path("h/<uuid:household_id>/calendar/import/", import_views.calendar_import, name="calendar_import"),
    path("h/<uuid:household_id>/calendar/devices/", device_views.calendar_devices, name="calendar_devices"),
    path("h/<uuid:household_id>/appearance/", appearance_views.appearance_settings, name="appearance_settings"),
    path("h/<uuid:household_id>/notifications/", views.notification_preferences, name="notification_preferences"),
    path("api/v1/assistant/", widget_views.assistant_access, name="assistant_access"),
    path("api/v1/personal-assistant/", widget_views.assistant_access, {"personal": True}, name="personal_assistant_access"),
    path("api/v1/calendar-assistant/", widget_views.calendar_assistant, name="calendar_assistant"),
    path("api/v1/widget/snapshot/", widget_views.widget_snapshot, name="widget_snapshot"),
    path("api/v1/h/<uuid:household_id>/snapshot/", views.snapshot, name="snapshot"),
    path("api/v1/h/<uuid:household_id>/offline-sync/", offline_sync.offline_sync, name="offline_sync"),
]
