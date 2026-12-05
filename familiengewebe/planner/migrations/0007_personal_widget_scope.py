from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("planner", "0006_calendar_device_scope")]

    operations = [
        migrations.RemoveConstraint(
            model_name="calendardevice", name="device_valid_scope",
        ),
        migrations.AlterField(
            model_name="calendardevice",
            name="scope",
            field=models.CharField(
                choices=[("caldav", "Kalender (CalDAV)"),
                         ("widget", "Widgets (gemeinsame Termine, Aufgaben, Einkauf)"),
                         ("personal_widget", "Persönliches Widget (zusätzlich eigene private Aufgaben)")],
                default="caldav", editable=False, max_length=15),
        ),
        migrations.AddConstraint(
            model_name="calendardevice",
            constraint=models.CheckConstraint(
                condition=models.Q(scope__in=["caldav", "widget", "personal_widget"]),
                name="device_valid_scope"),
        ),
    ]
