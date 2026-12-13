import uuid
import django.db.models.deletion
from django.db import migrations, models


def protect_shopping_claims(apps, schema_editor):
    from django.db.migrations.exceptions import IrreversibleError
    items = apps.get_model("planner", "ShoppingItem").objects.using(schema_editor.connection.alias)
    if items.filter(assignee__isnull=False).exists():
        raise IrreversibleError("Preserve shopping assignments on schema 0017.")
    members = apps.get_model("planner", "Membership").objects.using(schema_editor.connection.alias)
    if members.filter(models.Q(notify_events=False) | models.Q(notify_tasks=False) |
                      models.Q(notify_shopping=False)).exists():
        raise IrreversibleError("Preserve notification preferences on schema 0017.")


class Migration(migrations.Migration):
    dependencies = [("planner", "0016_household_tasks")]

    operations = [
        migrations.AddField(
            model_name="shoppingitem", name="assignee",
            field=models.ForeignKey(blank=True, editable=False, null=True,
                on_delete=django.db.models.deletion.SET_NULL, related_name="accepted_shopping",
                to="planner.membership"),
        ),
        migrations.AddConstraint(
            model_name="shoppingitem",
            constraint=models.CheckConstraint(condition=models.Q(assignee__isnull=True) |
                models.Q(visibility="shared"), name="shopping_shared_claim"),
        ),
        migrations.AddField(model_name="membership", name="notify_events",
                            field=models.BooleanField(default=True, db_default=True)),
        migrations.AddField(model_name="membership", name="notify_tasks",
                            field=models.BooleanField(default=True, db_default=True)),
        migrations.AddField(model_name="membership", name="notify_shopping",
                            field=models.BooleanField(default=True, db_default=True)),
        migrations.CreateModel(
            name="ChangeNotice",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False,
                                           verbose_name="ID")),
                ("category", models.CharField(max_length=8, choices=[
                    ("events", "Termine"), ("tasks", "Aufgaben"), ("shopping", "Einkauf")])),
                ("generation", models.UUIDField(default=uuid.uuid4, editable=False)),
                ("queued_at", models.DateTimeField(auto_now=True)),
                ("member", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,
                                              to="planner.membership")),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=["member", "category"], name="one_pending_change_category"),
                models.CheckConstraint(condition=models.Q(category__in=["events", "tasks", "shopping"]),
                                       name="valid_change_category"),
            ]},
        ),
        migrations.RunPython(migrations.RunPython.noop, reverse_code=protect_shopping_claims),
    ]
