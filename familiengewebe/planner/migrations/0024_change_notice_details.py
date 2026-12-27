from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("planner", "0023_push_checked_at")]

    operations = [
        migrations.AddField(
            model_name="membership", name="notify_entry_titles",
            field=models.BooleanField(default=False, db_default=False),
        ),
        migrations.AddField(
            model_name="changenotice", name="details",
            field=models.JSONField(blank=True, default=list,
                                   db_default=models.Value([], output_field=models.JSONField())),
        ),
        migrations.AddField(
            model_name="changenotice", name="overflow",
            field=models.PositiveIntegerField(default=0, db_default=0),
        ),
    ]
