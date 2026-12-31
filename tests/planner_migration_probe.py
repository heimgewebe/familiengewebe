"""Verify the old all-day schema upgrades without changing its meaning."""
import os
from pathlib import Path
import tempfile


def check_endless_series(Event, pk, before, fields, stored):
    from datetime import date
    from django.db import connection
    from django.db.migrations.exceptions import IrreversibleError
    from django.db.migrations.executor import MigrationExecutor
    for changes in ({"repeat_count": None, "series_end": None}, {"repeat_until": date(2027, 5, 31)}):
        original = Event.objects.filter(pk=pk).values("repeat_count", "series_end", "repeat_until").get()
        Event.objects.filter(pk=pk).update(**changes)
        try:
            MigrationExecutor(connection).migrate(before)
        except IrreversibleError:
            pass
        else:
            raise AssertionError("Downgrade discarded how a series ends")
        assert Event.objects.filter(pk=pk, **{k: v for k, v in changes.items() if v is not None}).exists()
        Event.objects.filter(pk=pk).update(**original)
    MigrationExecutor(connection).migrate(before)
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())
    assert list(Event.objects.order_by("pk").values(*fields)) == stored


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
        before = [("planner", "0021_timed_reminders")]
        executor = MigrationExecutor(connection)
        executor.migrate(before)
        fields = ("pk", "owner_id", "title", "visibility", "revision", "start", "end", "start_at", "end_at", "zone",
                  "frequency", "repeat_count", "cancelled_dates", "occurrence_overrides", "series_start", "series_end",
                  "removed", "updated_at")
        old_events = executor.loader.project_state(before).apps.get_model("planner", "Event").objects
        old_events.filter(pk=series.pk).update(cancelled_dates=["2027-03-31"])
        stored = list(old_events.order_by("pk").values(*fields))
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        from familiengewebe.planner.models import Event, Task
        assert list(Event.objects.order_by("pk").values(*fields)) == stored
        assert not Event.objects.filter(repeat_until__isnull=False).exists()
        check_endless_series(Event, series.pk, before, fields, stored)
        print("PASS schema 0022 keeps every existing event; downgrade refuses endless series and end dates")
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
        assert len(list(expand(recurring))) == 2 and recurring.series_ends == "count"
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
        from familiengewebe.planner.models import ChatMessage
        chat_msg = ChatMessage.objects.create(household_id=home.pk, author_id=member.pk, body="Migration probe chat")
        try:
            MigrationExecutor(connection).migrate([("planner", "0025_event_info_organizer")])
        except IrreversibleError:
            pass
        else:
            raise AssertionError("Lossy downgrade of family chat messages accepted")
        assert ChatMessage.objects.filter(pk=chat_msg.pk).exists()
        chat_msg.delete()
        MigrationExecutor(connection).migrate([("planner", "0025_event_info_organizer")])
        reapply = MigrationExecutor(connection)
        reapply.migrate(reapply.loader.graph.leaf_nodes())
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
