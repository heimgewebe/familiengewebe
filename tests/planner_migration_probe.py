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
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        from familiengewebe.planner.models import Event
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
        connection.close()
        print("PASS existing all-day entry, ownership, visibility, revision and interval survive migration")


if __name__ == "__main__":
    main()
