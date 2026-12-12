"""Verify the old all-day schema upgrades without changing its meaning."""
import os
from pathlib import Path
import tempfile


def main():
    with tempfile.TemporaryDirectory(prefix="familiengewebe-upgrade-") as directory:
        os.environ.update(DJANGO_SETTINGS_MODULE="familiengewebe.planner.settings",
                          FAMILIENGEWEBE_LOCAL_DEMO="1",
                          FAMILIENGEWEBE_PLANNER_DB=str(Path(directory) / "upgrade.sqlite3"))
        import django
        django.setup()
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor
        from datetime import date
        executor = MigrationExecutor(connection)
        old = [("planner", "0001_initial")]
        executor.migrate(old)
        apps = executor.loader.project_state(old).apps
        user = apps.get_model("auth", "User").objects.create(username="migration-probe")
        home = apps.get_model("planner", "Household").objects.create(name="Migration probe")
        member = apps.get_model("planner", "Membership").objects.create(user=user, household=home)
        event = apps.get_model("planner", "Event").objects.create(
            owner=member, title="Existing all-day marker", start=date(2027, 1, 2),
            end=date(2027, 1, 4), visibility="private", revision=7)
        middle = [("planner", "0003_creationreceipt")]
        executor = MigrationExecutor(connection)
        executor.migrate(middle)
        apps = executor.loader.project_state(middle).apps
        series = apps.get_model("planner", "Event").objects.create(
            owner_id=member.pk, title="Existing monthly marker", start=date(2027, 1, 31),
            end=date(2027, 2, 1), frequency="monthly", repeat_count=3, revision=5)
        Task = apps.get_model("planner", "Task")
        task = Task.objects.create(owner_id=member.pk, title="Existing completed task",
                                   due=date(2027, 1, 4), done=True, revision=9, visibility="private")
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        from familiengewebe.planner.models import Event, Task
        from familiengewebe.planner.calendar_core import expand
        row = Event.objects.get(pk=event.pk)
        assert row.owner_id == member.pk and row.visibility == "private" and row.revision == 7
        assert row.start_at is None and row.end_at is None and row.frequency == "none"
        assert not row.removed and row.repeat_count == 1 and row.cancelled_dates == []
        result = list(expand(row))
        assert len(result) == 1 and result[0].all_day and result[0].id == str(event.pk)
        assert result[0].start == date(2027, 1, 2) and result[0].end == date(2027, 1, 4)
        assert row.series_end == date(2027, 1, 4)
        recurring = Event.objects.get(pk=series.pk)
        assert recurring.series_end == date(2027, 6, 1) and recurring.revision == 5
        assert len(list(expand(recurring))) == 3
        row = Task.objects.get(pk=task.pk)
        assert row.done and row.revision == 9 and row.visibility == "private"
        assert row.frequency == "none" and row.completed_at is None and row.next_task_id is None
        assert row.owner_id == member.pk and row.due == date(2027, 1, 4)
        from django.db.migrations.exceptions import IrreversibleError
        from familiengewebe.planner.models import CalendarDevice, WidgetPrivateEvents
        device = CalendarDevice.objects.create(member_id=member.pk, scope="personal_widget",
                                               label="migration", secret_digest="fixture")
        grant = WidgetPrivateEvents.objects.create(device=device)
        prior = [("planner", "0014_entry_appearance")]
        try:
            MigrationExecutor(connection).migrate(prior)
        except IrreversibleError:
            pass
        else:
            raise AssertionError("Downgrade discarded personal widget access decision")
        assert WidgetPrivateEvents.objects.filter(pk=grant.pk).exists()
        grant.delete()
        MigrationExecutor(connection).migrate(prior)
        again = MigrationExecutor(connection)
        again.migrate(again.loader.graph.leaf_nodes())
        assert not WidgetPrivateEvents.objects.exists()
        row.frequency = "weekly"
        row.save(update_fields=["frequency"])
        try:
            MigrationExecutor(connection).migrate([("planner", "0012_occurrence_overrides")])
        except IrreversibleError:
            pass
        else:
            raise AssertionError("Lossy downgrade of task recurrence accepted")
        print("PASS existing task preserved; lossy recurrence rollback refused")
        connection.close()
        print("PASS existing all-day entry, ownership, visibility, revision and interval survive migration")


if __name__ == "__main__":
    main()
