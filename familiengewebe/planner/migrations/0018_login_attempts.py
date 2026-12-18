from django.db import migrations, models


def create_throttle(apps, schema_editor):
    apps.get_model("planner", "LoginThrottle").objects.using(schema_editor.connection.alias).get_or_create(id=1)


class Migration(migrations.Migration):
    dependencies = [("planner", "0017_shopping_claims_and_change_notices")]

    operations = [
        migrations.CreateModel(
            name="LoginAttempt",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("key", models.CharField(max_length=64)),
                ("at", models.DateTimeField(db_index=True)),
            ],
            options={"indexes": [models.Index(fields=["key", "at"], name="login_attempt_key_at")]},
        ),
        migrations.CreateModel(
            name="LoginThrottle",
            fields=[("id", models.PositiveSmallIntegerField(primary_key=True, serialize=False))],
            options={"constraints": [models.CheckConstraint(condition=models.Q(id=1), name="one_login_throttle")]},
        ),
        migrations.RunPython(create_throttle, migrations.RunPython.noop),
    ]
