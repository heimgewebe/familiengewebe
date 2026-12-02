from datetime import datetime, time
from dateutil.rrule import rrule, DAILY, WEEKLY, MONTHLY, YEARLY
from django.db import migrations, models


def backfill(apps, schema_editor):
    Event = apps.get_model("planner", "Event")
    rows = Event.objects.using(schema_editor.connection.alias)
    frequencies = {"daily": DAILY, "weekly": WEEKLY, "monthly": MONTHLY, "yearly": YEARLY}
    batch = []
    for row in rows.all().iterator(chunk_size=500):
        row.series_end = row.end if row.frequency == "none" else (
            rrule(frequencies[row.frequency], dtstart=datetime.combine(row.start, time()),
                  count=row.repeat_count)[-1].date() + (row.end - row.start))
        batch.append(row)
        if len(batch) == 500:
            rows.bulk_update(batch, ["series_end"])
            batch.clear()
    if batch:
        rows.bulk_update(batch, ["series_end"])


class Migration(migrations.Migration):
    dependencies = [("planner", "0003_creationreceipt")]
    operations = [
        migrations.AddField(model_name="event", name="series_end",
                            field=models.DateField(editable=False, db_index=True, null=True)),
        migrations.RunPython(backfill, migrations.RunPython.noop),
        migrations.AlterField(model_name="event", name="series_end",
                              field=models.DateField(editable=False, db_index=True)),
        migrations.AddConstraint(model_name="event",
            constraint=models.CheckConstraint(condition=models.Q(series_end__gte=models.F("end")),
                                              name="event_series_end_bound")),
    ]
