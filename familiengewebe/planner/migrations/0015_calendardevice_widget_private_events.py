from django.db import migrations, models
import django.db.models.deletion


def protect_private_opt_ins(apps, schema_editor):
    # Reverse only. Preserve even inactive grants for an application rollback.
    from django.db.migrations.exceptions import IrreversibleError
    grants = apps.get_model("planner", "WidgetPrivateEvents")
    if grants.objects.using(schema_editor.connection.alias).exists():
        raise IrreversibleError("Refusing to drop personal widget opt-ins. Roll back the app on schema 0015.")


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
        migrations.RunPython(migrations.RunPython.noop, reverse_code=protect_private_opt_ins),
    ]
