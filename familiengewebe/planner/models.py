"""Family-owned domain, with explicit membership and visibility."""
import uuid
from datetime import timedelta
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, MaxValueValidator
from .appearance import assignment_presentation, validate_color, validate_themes, presentation, MAX_WARNING_MINUTES
from django.conf import settings
from django.db import models
from django.db.models import Q, F
from django.utils import timezone


class Household(models.Model):
    join_digest = models.CharField(max_length=64, unique=True, null=True, editable=False)
    join_until = models.DateTimeField(null=True, editable=False)
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=100)


class Membership(models.Model):
    household = models.ForeignKey(Household, on_delete=models.PROTECT)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    active = models.BooleanField(default=True)
    display_color = models.CharField(max_length=7, blank=True, default="", validators=[validate_color])
    theme_colors = models.JSONField(default=dict, blank=True, validators=[validate_themes])
    reminded_through = models.DateTimeField(null=True, editable=False)
    push_checked_at = models.DateTimeField(null=True, editable=False)
    notify_events = models.BooleanField(default=True, db_default=True)
    notify_tasks = models.BooleanField(default=True, db_default=True)
    notify_shopping = models.BooleanField(default=True, db_default=True)
    notify_chat = models.BooleanField(default=False, db_default=False)
    notify_entry_titles = models.BooleanField(default=False, db_default=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["household", "user"], name="one_membership")]

    @property
    def push_state(self):
        """Whether the host sender serves this member; says nothing about the phone."""
        if self.push_checked_at is None:
            return "missing"
        return "active" if timezone.now() - self.push_checked_at < timedelta(hours=3) else "stale"


class Owned(models.Model):
    class Visibility(models.TextChoices):
        SHARED = "shared", "Gemeinsam"
        PRIVATE = "private", "Privat"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(Membership, on_delete=models.PROTECT)
    title = models.CharField(max_length=200)
    visibility = models.CharField(max_length=7, choices=Visibility.choices, default=Visibility.SHARED)
    revision = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    color = models.CharField(max_length=7, blank=True, default="", validators=[validate_color])
    important = models.BooleanField(default=False)
    reminder = models.CharField("Erinnerungen", max_length=4, default="auto", db_default="auto",
        choices=[("auto", "Standard oder eigene Vorwarnzeit"), ("off", "Aus")])
    reminder_since = models.DateTimeField(null=True, editable=False)
    warning_minutes = models.PositiveSmallIntegerField(null=True, blank=True, default=None,
        validators=[MinValueValidator(1), MaxValueValidator(MAX_WARNING_MINUTES)])

    @property
    def appearance(self):
        return presentation(self)

    @property
    def assignment(self):
        return assignment_presentation(self)

    class Meta:
        abstract = True
        constraints = [models.CheckConstraint(condition=Q(visibility__in=["shared", "private"]),
                                              name="%(app_label)s_%(class)s_visibility"),
                       models.CheckConstraint(
                           condition=Q(warning_minutes__isnull=True) |
                                     Q(warning_minutes__gte=1, warning_minutes__lte=MAX_WARNING_MINUTES),
                           name="%(app_label)s_%(class)s_warning_minutes")]


class Event(Owned):
    """Local calendar dates; timed events additionally store absolute instants."""
    start = models.DateField()
    end = models.DateField()
    start_at = models.DateTimeField(null=True, blank=True)
    end_at = models.DateTimeField(null=True, blank=True)
    zone = models.CharField(max_length=80, blank=True, default="")
    # Unknown end: stored with the minimal technical interval (start + 1 minute)
    # because intervals must be non-empty; projections show no end at all.
    open_end = models.BooleanField(default=False, db_default=False)
    frequency = models.CharField(max_length=7, choices=[
        ("none", "Keine"), ("daily", "Täglich"), ("weekly", "Wöchentlich"),
        ("monthly", "Monatlich"), ("yearly", "Jährlich")], default="none")
    # NULL means: the series has no end. Finite series keep their exact count.
    repeat_count = models.PositiveSmallIntegerField(default=1, null=True, blank=True)
    # The chosen inclusive end date; repeat_count stays authoritative for expansion.
    repeat_until = models.DateField(null=True, blank=True)
    cancelled_dates = models.JSONField(default=list, blank=True)
    removed = models.BooleanField(default=False)
    occurrence_overrides = models.JSONField(default=dict, blank=True)
    series_start = models.DateField(editable=False, db_index=True, null=True)
    # NULL only for a series without end: it never leaves a query window.
    series_end = models.DateField(editable=False, db_index=True, null=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def series_ends(self):
        """How the series ends: "" for a single event, else never, until or count."""
        if self.frequency == "none":
            return ""
        if self.repeat_count is None:
            return "never"
        return "until" if self.repeat_until else "count"

    def calculate_series_bounds(self):
        from .calendar_core import series_bounds
        field = self._meta.get_field("start")
        return series_bounds(field.to_python(self.start), field.to_python(self.end),
                             self.frequency, self.repeat_count, self.occurrence_overrides)

    def calculate_series_end(self):
        return self.calculate_series_bounds()[1]

    def save(self, *args, **kwargs):
        # Model creates (including fixtures/management) and ordinary saves
        # maintain the bound. Revision-CAS updates maintain it in services.
        fields = kwargs.get("update_fields")
        if fields is None or {"start", "end", "frequency", "repeat_count", "occurrence_overrides"} & set(fields):
            self.series_start, self.series_end = self.calculate_series_bounds()
            if fields is not None:
                kwargs["update_fields"] = set(fields) | {"series_start", "series_end"}
        if kwargs.get("update_fields"):
            kwargs["update_fields"] = set(kwargs["update_fields"]) | {"updated_at"}
        return super().save(*args, **kwargs)

    def clean(self):
        from .calendar_core import expand
        if self.start is None or self.end is None:
            return
        try:
            if not isinstance(self.cancelled_dates, list) or not all(isinstance(d, str) for d in self.cancelled_dates):
                raise ValueError("Ungültige Serienausnahmen.")
            # Finite series are checked completely. An endless one has a rule for
            # every future day, so one day plus all its exceptions suffices.
            window = (self.start, self.start + timedelta(days=1)) if self.repeat_count is None else ()
            list(expand(self, *window))
            self.series_start, self.series_end = self.calculate_series_bounds()
        except (ValueError, OverflowError) as error:
            raise ValidationError(str(error)) from None

    class Meta(Owned.Meta):
        constraints = Owned.Meta.constraints + [
            models.CheckConstraint(condition=(
                Q(start_at__isnull=True, end_at__isnull=True, end__gt=F("start"), zone="") |
                (Q(start_at__isnull=False, end_at__isnull=False, end__gte=F("start"),
                   end_at__gt=F("start_at")) & ~Q(zone=""))
            ), name="event_valid_interval",
                violation_error_message="Das Ende muss nach dem Beginn liegen."),
            models.CheckConstraint(condition=(
                Q(series_end__isnull=False, repeat_count__isnull=False, series_end__gte=F("end")) |
                Q(series_end__isnull=True, repeat_count__isnull=True)),
                name="event_series_end_bound",
                violation_error_message="Das Serienende passt nicht zur Wiederholung."),
            models.CheckConstraint(condition=Q(open_end=False) | Q(start_at__isnull=False),
                                   name="event_open_end_timed"),
            models.CheckConstraint(condition=Q(series_start__isnull=True) | Q(series_start__lte=F("start")),
                                   name="event_series_start_bound"),
            models.CheckConstraint(condition=Q(repeat_count__isnull=True) |
                                   Q(repeat_count__gte=1, repeat_count__lte=100),
                                   name="event_bounded_count",
                                   violation_error_message="Eine Serie umfasst höchstens 100 Termine oder hat kein Ende."),
            models.CheckConstraint(condition=(
                Q(frequency="none", repeat_count__isnull=False, repeat_count=1, repeat_until__isnull=True) |
                Q(frequency__in=["daily", "weekly", "monthly", "yearly"],
                  repeat_count__isnull=False, repeat_count__gte=2) |
                Q(frequency__in=["daily", "weekly", "monthly", "yearly"],
                  repeat_count__isnull=True, repeat_until__isnull=True)),
                name="event_valid_frequency",
                violation_error_message="Wiederholung und Serienende passen nicht zusammen."),
        ]
        ordering = ["start", "end", "id"]


class Task(Owned):
    assignee = models.ForeignKey(Membership, null=True, blank=True, editable=False,
                                 on_delete=models.SET_NULL, related_name="accepted_tasks")
    preparation_for = models.ForeignKey(Event, null=True, blank=True, editable=False,
                                        on_delete=models.PROTECT, related_name="preparations")
    lead_days = models.PositiveSmallIntegerField(null=True, blank=True, editable=False)
    due = models.DateField(null=True, blank=True)
    due_time = models.TimeField("Uhrzeit", null=True, blank=True)
    done = models.BooleanField(default=False)
    frequency = models.CharField(max_length=7, choices=[
        ("none", "Keine"), ("daily", "Täglich"), ("weekly", "Wöchentlich"),
        ("monthly", "Monatlich"), ("yearly", "Jährlich"),
        ("fort14", "Alle zwei Wochen"), ("weekday", "Montag bis Freitag"),
        ("firstsu", "Erster Sonntag im Monat"), ("after7", "7 Tage nach Erledigung")], default="none")
    completed_at = models.DateTimeField(null=True, blank=True, editable=False)
    # Historical reference, not a cascading relationship. A deleted successor
    # stops the routine; an older completion must not silently restart it.
    next_task_id = models.UUIDField(null=True, blank=True, editable=False, unique=True)

    def clean(self):
        if self.frequency != "none":
            if self.due is None:
                raise ValidationError({"due": "Eine wiederkehrende Aufgabe braucht eine Frist."})
            from .calendar_core import next_task_due
            try:
                next_task_due(self.due, self.frequency, self.due)
            except (ValueError, OverflowError) as error:
                raise ValidationError({"due": str(error)}) from None

    class Meta(Owned.Meta):
        constraints = Owned.Meta.constraints + [
            models.CheckConstraint(
                condition=Q(assignee__isnull=True) | Q(visibility="shared"), name="task_shared_claim"),
            models.CheckConstraint(
                condition=Q(preparation_for__isnull=True, lead_days__isnull=True) |
                          Q(preparation_for__isnull=False, lead_days__isnull=False, lead_days__lte=365,
                            due__isnull=False, frequency="none"), name="task_preparation"),
            models.CheckConstraint(
                condition=Q(frequency="none") | Q(frequency__in=["daily", "weekly", "monthly", "yearly",
                    "fort14", "weekday", "firstsu", "after7"], due__isnull=False),
                name="task_valid_frequency"),
            models.CheckConstraint(
                condition=Q(next_task_id__isnull=True) | (Q(done=True) & ~Q(frequency="none")),
                name="task_valid_successor"),
            models.CheckConstraint(
                condition=Q(completed_at__isnull=True) | Q(done=True),
                name="task_valid_completion_time"),
        ]
        ordering = ["done", "due", "created_at", "id"]


class ShoppingItem(Owned):
    due = models.DateField("Einkaufsdatum", null=True, blank=True)
    due_time = models.TimeField("Uhrzeit", null=True, blank=True)
    assignee = models.ForeignKey(Membership, null=True, blank=True, editable=False,
                                 on_delete=models.SET_NULL, related_name="accepted_shopping")
    quantity = models.CharField(max_length=100, blank=True)
    done = models.BooleanField(default=False)

    class Meta(Owned.Meta):
        constraints = Owned.Meta.constraints + [
            models.CheckConstraint(
                condition=Q(assignee__isnull=True) | Q(visibility="shared"), name="shopping_shared_claim"),
        ]
        ordering = ["done", "created_at", "id"]


class ChangeNotice(models.Model):
    """Bounded coalesced marker; references and actions only, never titles or secrets."""
    member = models.ForeignKey(Membership, on_delete=models.CASCADE)
    category = models.CharField(max_length=8, choices=[
        ("events", "Termine"), ("tasks", "Aufgaben"), ("shopping", "Einkauf"), ("chat", "Gespräch")])
    generation = models.UUIDField(default=uuid.uuid4, editable=False)
    queued_at = models.DateTimeField(auto_now=True)
    details = models.JSONField(default=list, blank=True,
                               db_default=models.Value([], output_field=models.JSONField()))
    overflow = models.PositiveIntegerField(default=0, db_default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["member", "category"], name="one_pending_change_category"),
            models.CheckConstraint(condition=Q(category__in=["events", "tasks", "shopping", "chat"]),
                                   name="valid_change_category"),
        ]


class CreationReceipt(models.Model):
    """Stable create/offline-update identity. No copied payload or response body."""
    member = models.ForeignKey(Membership, on_delete=models.PROTECT)
    operation_id = models.UUIDField()
    kind = models.CharField(max_length=8)
    payload_digest = models.CharField(max_length=64)
    item_id = models.UUIDField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["member", "operation_id"],
                                    name="one_create_operation_per_member"),
            models.CheckConstraint(condition=Q(kind__in=["event", "task", "shopping"]),
                                   name="valid_create_kind"),
        ]


class CalendarDevice(models.Model):
    """One revocable scoped capability for exactly one membership."""
    class Scope(models.TextChoices):
        CALDAV = "caldav", "Kalender (CalDAV)"
        WIDGET = "widget", "Widgets (gemeinsame Termine, Aufgaben, Einkauf)"
        PERSONAL_WIDGET = "personal_widget", "Persönliches Widget (zusätzlich eigene private Aufgaben)"
        ASSISTANT = "assistant", "Assistent (gemeinsam lesen, anlegen, erledigen)"
        PERSONAL_ASSISTANT = "personal_assist", "Persönlicher Assistent (auch eigene private Termine)"
        CALENDAR_ASSISTANT = "calendar_assist", "Persönliche Kalenderassistenz (lesen, anlegen, bearbeiten, löschen)"
        FULL_ASSISTANT = "personal_full", "Persönliche Vollassistenz (Kalender, Aufgaben, Einkauf)"

    scope = models.CharField(max_length=15, choices=Scope.choices, default=Scope.CALDAV, editable=False)
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    member = models.ForeignKey(Membership, on_delete=models.PROTECT)
    label = models.CharField(max_length=100)
    secret_digest = models.CharField(max_length=64, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(null=True, editable=False)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(scope__in=["caldav", "widget", "personal_widget", "assistant", "personal_assist", "calendar_assist", "personal_full"]),
                                              name="device_valid_scope")]


class WidgetPrivateEvents(models.Model):
    """Explicit opt-in for one personal widget credential. Absent by default."""
    device = models.OneToOneField(CalendarDevice, on_delete=models.CASCADE, primary_key=True,
                                  related_name="private_events_grant")


class WidgetChatSettings(models.Model):
    """Per-device explicit opt-in and visibility for the standalone chat widget."""
    class PreviewMode(models.TextChoices):
        OFF = "off", "Aus (nicht freigeschaltet)"
        COUNT_ONLY = "count_only", "Nur Anzahl und Zeitpunkt"
        SENDER = "sender", "Anzahl, Zeitpunkt und Absender"
        PREVIEW = "preview", "Nachrichtenvorschau"

    device = models.OneToOneField(CalendarDevice, on_delete=models.CASCADE, primary_key=True,
                                  related_name="chat_widget_settings")
    preview_mode = models.CharField(max_length=12, choices=PreviewMode.choices,
                                    default=PreviewMode.OFF)

    class Meta:
        constraints = [models.CheckConstraint(
            condition=Q(preview_mode__in=["off", "count_only", "sender", "preview"]),
            name="widget_chat_valid_preview_mode")]


class ButlerDeviceGrant(models.Model):
    """Explicit opt-in granting one personal_full device access to private Butler turns.

    Absent by default so existing personal_full credentials never gain Butler rights
    automatically. ``last_polled_at`` records authenticated Butler worker polling
    as a member- and device-bound liveness signal.
    """
    device = models.OneToOneField(CalendarDevice, on_delete=models.CASCADE, primary_key=True,
                                  related_name="butler_grant")
    last_polled_at = models.DateTimeField(null=True, blank=True, editable=False)


class LoginAttempt(models.Model):
    """Password attempt marker for throttling; stores only a login digest."""
    key = models.CharField(max_length=64)
    at = models.DateTimeField(db_index=True)

    class Meta:
        indexes = [models.Index(fields=["key", "at"], name="login_attempt_key_at")]


class LoginThrottle(models.Model):
    """Single row locked to serialize throttle decisions across workers."""
    id = models.PositiveSmallIntegerField(primary_key=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(id=1), name="one_login_throttle")]


class EventInfo(models.Model):
    """Optional invitation details. Visibility and ownership follow the event.

    Kept out of calendar projections (CalDAV, Google, widgets, push): those only
    carry the established event fields, so no private detail leaks through them.
    """
    class Reply(models.TextChoices):
        NONE = "", "Keine Rückmeldung nötig"
        OPEN = "open", "Rückmeldung offen"
        REPLIED = "replied", "Antwort gesendet"
        YES = "yes", "Zugesagt"
        MAYBE = "maybe", "Vielleicht"
        NO = "no", "Abgesagt"

    event = models.OneToOneField(Event, on_delete=models.CASCADE, primary_key=True, related_name="info")
    location = models.CharField(max_length=300, blank=True, default="")
    description = models.TextField(max_length=5000, blank=True, default="")
    program = models.TextField(max_length=5000, blank=True, default="")
    organizer = models.CharField(max_length=200, blank=True, default="", db_default="")
    participants = models.CharField(max_length=500, blank=True, default="")
    reply = models.CharField(max_length=7, blank=True, default="", choices=Reply.choices)
    reply_due = models.DateField(null=True, blank=True)

    class Meta:
        constraints = [models.CheckConstraint(
            condition=Q(reply__in=["", "open", "replied", "yes", "maybe", "no"]), name="eventinfo_valid_reply")]


class Document(models.Model):
    """One private-by-default file per owner and content (deduplicated by SHA-256).

    Bytes live in the database so the existing encrypted database backup and
    restore cover files, links and permissions together.
    """
    class Visibility(models.TextChoices):
        SHARED = "shared", "Gemeinsam"
        PRIVATE = "private", "Privat"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(Membership, on_delete=models.PROTECT)
    visibility = models.CharField(max_length=7, choices=Visibility.choices, default=Visibility.PRIVATE)
    kind = models.CharField(max_length=5)
    filename = models.CharField(max_length=200)
    sha256 = models.CharField(max_length=64)
    size = models.PositiveIntegerField()
    data = models.BinaryField()
    # Keyed digest of the RFC 5322 Message-ID per owner; never the header itself.
    message_key = models.CharField(max_length=64, blank=True, default="")
    chat_copy = models.BooleanField(default=False, db_default=False)
    source = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL,
                               related_name="parts")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["owner", "sha256"],
                                    condition=Q(chat_copy=False),
                                    name="one_document_per_owner_content"),
            models.CheckConstraint(condition=Q(visibility__in=["shared", "private"]), name="document_visibility"),
            models.CheckConstraint(condition=Q(kind__in=["eml", "image", "pdf", "ics", "text", "other"]),
                                   name="document_valid_kind"),
        ]
        indexes = [models.Index(fields=["owner", "message_key"], name="document_owner_message")]
        ordering = ["created_at", "id"]


class DocumentLink(models.Model):
    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="links")
    event = models.ForeignKey(Event, null=True, blank=True, on_delete=models.CASCADE, related_name="document_links")
    task = models.ForeignKey(Task, null=True, blank=True, on_delete=models.CASCADE, related_name="document_links")

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(event__isnull=False, task__isnull=True) |
                                   Q(event__isnull=True, task__isnull=False), name="documentlink_one_target"),
            models.UniqueConstraint(fields=["document", "event"], name="one_document_event_link"),
            models.UniqueConstraint(fields=["document", "task"], name="one_document_task_link"),
        ]


class ChatMessage(models.Model):
    """Private household-shared conversation entry; works independently of AI."""
    class SenderKind(models.TextChoices):
        MEMBER = "member", "Mitglied"
        BUTLER = "butler", "Butler"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    household = models.ForeignKey(Household, on_delete=models.PROTECT, related_name="chat_messages")
    author = models.ForeignKey(Membership, on_delete=models.PROTECT, related_name="chat_messages")
    sender_kind = models.CharField(max_length=8, choices=SenderKind.choices, default=SenderKind.MEMBER)
    body = models.TextField(max_length=4000, blank=True, default="")
    photo = models.ForeignKey(Document, null=True, blank=True, on_delete=models.SET_NULL,
                              related_name="chat_messages")
    request_id = models.UUIDField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(sender_kind__in=["member", "butler"]),
                                   name="chat_valid_sender_kind"),
            models.CheckConstraint(condition=~Q(body="") | Q(photo__isnull=False),
                                   name="chat_message_nonempty"),
            models.UniqueConstraint(fields=["author", "request_id"],
                                    condition=Q(request_id__isnull=False),
                                    name="one_chat_request_per_author"),
        ]
        indexes = [models.Index(fields=["household", "created_at", "id"], name="chat_household_created")]
        ordering = ["created_at", "id"]


class ChatReadState(models.Model):
    """Monotonic last read marker per membership for unread chat counts."""
    member = models.OneToOneField(Membership, on_delete=models.CASCADE, primary_key=True,
                                  related_name="chat_read_state")
    last_read_at = models.DateTimeField(null=True, blank=True)
    last_read_message_id = models.UUIDField(null=True, blank=True)


class ButlerTurn(models.Model):
    """Member-private Butler interaction; never exposed in shared widgets."""
    class Status(models.TextChoices):
        PENDING = "pending", "Offen"
        NEEDS_CLARIFICATION = "needs_clarification", "Rückfrage"
        NEEDS_CONFIRMATION = "needs_confirmation", "Bestätigung nötig"
        CONFIRMED = "confirmed", "Bestätigt"
        EXECUTING = "executing", "Wird ausgeführt"
        COMPLETED = "completed", "Erledigt"
        CANCELLED = "cancelled", "Abgebrochen"
        FAILED = "failed", "Fehlgeschlagen"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    household = models.ForeignKey(Household, on_delete=models.PROTECT, related_name="butler_turns")
    member = models.ForeignKey(Membership, on_delete=models.PROTECT, related_name="butler_turns")
    context_message = models.ForeignKey(ChatMessage, null=True, blank=True, on_delete=models.SET_NULL,
                                        related_name="butler_context_turns")
    request_id = models.UUIDField(null=True, blank=True, editable=False)
    payload_sha256 = models.CharField(max_length=64, blank=True, default="")
    allow_external_public = models.BooleanField(default=False, db_default=False)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    input_text = models.TextField(max_length=4000, blank=True, default="")
    audio_data = models.BinaryField(null=True, blank=True)
    audio_mime = models.CharField(max_length=64, blank=True, default="")
    want_voice_reply = models.BooleanField(default=False, db_default=False)
    reply_audio_data = models.BinaryField(null=True, blank=True)
    reply_audio_mime = models.CharField(max_length=64, blank=True, default="", db_default="")
    transcript = models.TextField(max_length=4000, blank=True, default="")
    reply_text = models.TextField(max_length=8000, blank=True, default="")
    route_kind = models.CharField(max_length=32, blank=True, default="")
    pending_action = models.JSONField(null=True, blank=True)
    executed_operation_id = models.UUIDField(null=True, blank=True)
    executed_summary = models.CharField(max_length=400, blank=True, default="")
    shared_message = models.ForeignKey(ChatMessage, null=True, blank=True, on_delete=models.SET_NULL,
                                       related_name="shared_from_turns")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(status__in=["pending", "needs_clarification", "needs_confirmation",
                                        "confirmed", "executing", "completed", "cancelled", "failed"]),
                name="butler_turn_valid_status"),
            models.UniqueConstraint(fields=["member", "request_id"],
                                    condition=Q(request_id__isnull=False),
                                    name="one_butler_request_per_member"),
        ]
        indexes = [models.Index(fields=["member", "status", "created_at"], name="butler_member_status")]
        ordering = ["-created_at", "-id"]
