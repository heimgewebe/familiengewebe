from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("planner", "0014_entry_appearance")]

    operations = [
        migrations.CreateModel(
            name="WidgetPrivateEvents",
            fields=[
                ("device", models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE, primary_key=True,
                    related_name="private_events_grant", serialize=False, to="planner.calendardevice",
                )),
            ],
        ),
    ]
