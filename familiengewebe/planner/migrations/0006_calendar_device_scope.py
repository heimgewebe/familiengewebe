from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("planner", "0005_calendar_device")]

    operations = [
        migrations.AddField(
            model_name="calendardevice",
            name="scope",
            field=models.CharField(
                choices=[("caldav", "Kalender (CalDAV)"),
                         ("widget", "Widgets (gemeinsame Termine, Aufgaben, Einkauf)")],
                default="caldav", editable=False, max_length=6),
        ),
        migrations.AddConstraint(
            model_name="calendardevice",
            constraint=models.CheckConstraint(
                condition=models.Q(scope__in=["caldav", "widget"]),
                name="device_valid_scope"),
        ),
    ]
