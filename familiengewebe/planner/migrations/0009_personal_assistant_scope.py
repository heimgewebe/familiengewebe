from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("planner", "0008_assistant_scope")]

    operations = [
        migrations.RemoveConstraint(
            model_name="calendardevice",
            name="device_valid_scope",
        ),
        migrations.AlterField(
            model_name="calendardevice",
            name="scope",
            field=models.CharField(
                choices=[
                    ("caldav", "Kalender (CalDAV)"),
                    ("widget", "Widgets (gemeinsame Termine, Aufgaben, Einkauf)"),
                    ("personal_widget", "Persönliches Widget (zusätzlich eigene private Aufgaben)"),
                    ("assistant", "Assistent (gemeinsam lesen, anlegen, erledigen)"),
                    ("personal_assist", "Persönlicher Assistent (auch eigene private Termine)"),
                ],
                default="caldav", editable=False, max_length=15,
            ),
        ),
        migrations.AddConstraint(
            model_name="calendardevice",
            constraint=models.CheckConstraint(
                condition=models.Q(scope__in=["caldav", "widget", "personal_widget", "assistant", "personal_assist"]),
                name="device_valid_scope",
            ),
        ),
    ]
