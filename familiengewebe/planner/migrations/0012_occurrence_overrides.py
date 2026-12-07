from django.db import migrations, models
from django.db.migrations.exceptions import IrreversibleError


def protect_overrides(apps, schema_editor):
    Event = apps.get_model("planner", "Event")
    if Event.objects.using(schema_editor.connection.alias).exclude(occurrence_overrides={}).exists():
        raise IrreversibleError("Einzelvorkommen zuerst sichern; Rückmigration würde Ausnahmen verlieren.")


class Migration(migrations.Migration):
    dependencies = [("planner", "0011_personal_full_scope")]
    operations = [
        migrations.AddField(model_name="event", name="occurrence_overrides",
                            field=models.JSONField(default=dict, blank=True)),
        migrations.AddField(model_name="event", name="series_start",
                            field=models.DateField(editable=False, db_index=True, null=True)),
        migrations.AddConstraint(model_name="event", constraint=models.CheckConstraint(
            condition=models.Q(series_start__isnull=True) | models.Q(series_start__lte=models.F("start")),
            name="event_series_start_bound")),
        migrations.RunPython(migrations.RunPython.noop, protect_overrides),
    ]
