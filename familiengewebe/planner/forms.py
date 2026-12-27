import uuid
from datetime import datetime, timedelta
from django import forms
from .models import Event, Task, ShoppingItem
from .appearance import normalize_color, MAX_WARNING_MINUTES, valid_color
from .calendar_core import MAX_COUNT, count_until, event_zone, local_instant, series_contains, series_end_date


class EntryForm(forms.ModelForm):
    operation_id = forms.UUIDField(required=False, widget=forms.HiddenInput, initial=uuid.uuid4)

    color = forms.CharField(required=False, max_length=7, label="Eintragsfarbe",
        help_text="Leer lassen für die persönliche Standardfarbe.",
        widget=forms.TextInput(attrs={"data-color-field": "", "placeholder": "#RRGGBB",
                                      "pattern": "#[0-9a-fA-F]{6}"}))
    important = forms.BooleanField(required=False, label="Wichtig")
    warning_minutes = forms.IntegerField(required=False, min_value=1, max_value=MAX_WARNING_MINUTES,
        label="Vorwarnzeit in Minuten", help_text="Standard bei leerem Feld – 3 Tage, 1 Tag und 1 Stunde vorher. Eine eigene Minutenzahl ersetzt alle drei. Ohne Uhrzeit zählt 09:00 Uhr, ohne Datum entfällt der Hinweis.")

    def __init__(self, *args, appearance_member=None, edit_appearance=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.appearance_member_id = getattr(appearance_member, "pk", None)
        self.theme_choices = {}
        if self.instance._state.adding:
            self.fields["operation_id"].required = True
        else:
            self.fields.pop("operation_id", None)
        if self.instance._state.adding or edit_appearance:
            if appearance_member is not None:
                self.theme_choices = {name: color for name, color in appearance_member.theme_colors.items()
                                      if valid_color(color)}
                if self.theme_choices:
                    self.fields["theme"] = forms.ChoiceField(required=False,
                        label="Gespeicherte Themenfarbe",
                        choices=[("", "Keine Vorlage")] + [(name, name) for name in sorted(self.theme_choices)])
            if self.is_bound and self.add_prefix("reminder") not in self.data:
                self.fields.pop("reminder", None)
        else:
            # API, occurrence and older web clients keep their partial-edit contract.
            for field in ("color", "important", "warning_minutes", "reminder"):
                self.fields.pop(field, None)

        if "due_time" in self.fields:
            self.fields["due_time"].widget = forms.TimeInput(attrs={"type": "time"}, format="%H:%M")
            if self.is_bound and not self.instance._state.adding:
                for name in ("due_time", "due") if isinstance(self.instance, ShoppingItem) else ("due_time",):
                    if self.add_prefix(name) not in self.data:
                        self.fields.pop(name, None)

    def clean(self):
        data = super().clean()
        if ("due" in data and data["due"] is None and self.instance.due is not None
                and data.get("due_time") == self.instance.due_time):
            # The time belongs to the date just removed. A changed time is a mistake.
            data["due_time"] = None
        if "due_time" in self.fields and data.get("due_time") is not None:
            from .calendar_core import HOUSEHOLD_ZONE
            due = data.get("due", self.instance.due)
            if not due:
                self.add_error("due_time", "Bitte auch ein Datum wählen.")
            else:
                try:
                    local_instant(due, data["due_time"], HOUSEHOLD_ZONE)
                except (ValueError, OverflowError):
                    self.add_error("due_time", "Bitte eine eindeutige Ortszeit wählen.")
        if "color" in data:
            color = self.theme_choices.get(data.get("theme"), data["color"])
            try:
                data["color"] = normalize_color(color)
            except forms.ValidationError as exc:
                self.add_error("color", exc)
        return data

    def clean_title(self):
        title = self.cleaned_data["title"].strip()
        if not title or any(ord(c) < 32 for c in title):
            raise forms.ValidationError("Ungültiger Titel")
        return title


class EventForm(EntryForm):
    start_time = forms.TimeField(required=False, label="Beginn Uhrzeit", widget=forms.TimeInput(format="%H:%M", attrs={"type": "time"}))
    end_time = forms.TimeField(required=False, label="Ende Uhrzeit", widget=forms.TimeInput(format="%H:%M", attrs={"type": "time"}))
    zone = forms.CharField(required=False, max_length=80, initial="Europe/Berlin", label="Zeitzone (bei Uhrzeitterminen)")
    frequency = forms.ChoiceField(required=False, choices=Event._meta.get_field("frequency").choices, label="Wiederholung")
    series_ends = forms.ChoiceField(required=False, label="Serie endet", initial="never", choices=[
        ("never", "Kein Ende"), ("until", "An einem Datum"), ("count", "Nach einer Anzahl")])
    repeat_count = forms.IntegerField(required=False, min_value=1, max_value=MAX_COUNT, label="Anzahl Termine",
                                      help_text=f"2 bis {MAX_COUNT}, der erste Termin zählt mit.")
    open_end = forms.BooleanField(required=False, label="Ende offen",
                                  help_text="Für Uhrzeittermine ohne bekannte Endzeit; Ende-Uhrzeit leer lassen.")
    repeat_until = forms.DateField(required=False, label="Letzter Tag der Serie",
                                   help_text=f"Einschließlich; höchstens {MAX_COUNT} Termine.",
                                   widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))

    class Meta:
        model = Event
        fields = ["title", "visibility", "start", "start_time", "end", "end_time", "open_end", "zone", "frequency",
                  "series_ends", "repeat_count", "repeat_until", "color", "important", "warning_minutes", "reminder"]
        labels = {"title": "Termin", "visibility": "Sichtbarkeit", "start": "Beginn",
                  "end": "Enddatum (bei Ganztag exklusiv)"}
        widgets = {k: forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d") for k in ("start", "end")}

    def __init__(self, *args, inclusive_dates=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.inclusive_dates = inclusive_dates
        # clean() overwrites both; an unchanged local time keeps its instant.
        self.stored_instants = [at for at in (self.instance.start_at, self.instance.end_at) if at is not None]
        if inclusive_dates:
            self.fields["end"].label = "Bis (einschließlich)"
            self.fields["end"].required = False
            self.fields["end"].help_text = "Leer lassen für einen Termin am selben Tag."
        if not self.instance._state.adding and not self.is_bound:
            self.initial["series_ends"] = self.instance.series_ends or "never"
            if self.instance.series_ends != "count":
                self.initial["repeat_count"] = None
            if inclusive_dates and self.instance.start_at is None:
                self.initial["end"] = self.instance.end - timedelta(days=1)
            if self.instance.start_at is not None:
                zone = event_zone(self.instance.zone)
                self.initial["start_time"] = self.instance.start_at.astimezone(zone).time()
                if not self.instance.open_end:
                    self.initial["end_time"] = self.instance.end_at.astimezone(zone).time()
            else:
                self.initial["zone"] = "Europe/Berlin"

    def _series_ends(self, data):
        """The chosen end; older clients omit it and send only a count or a date."""
        if data.get("series_ends"):
            return data["series_ends"]
        count = self.data.get(self.add_prefix("repeat_count"))
        if data.get("repeat_until") is not None or self.has_error("repeat_until"):
            if count not in (None, "", "1", 1):
                self.add_error("repeat_until", "Entweder Anzahl oder Serienende angeben.")
            return "until"
        return "never" if count in (None, "") else "count"

    def _clean_single(self, data):
        """Without recurrence. An explicit but hidden choice in the web form has no effect."""
        if not data.get("series_ends"):
            if data.get("repeat_until") is not None:
                self.add_error("repeat_until", "Ein Serienende braucht eine Wiederholung.")
            elif (data.get("repeat_count") or 1) != 1:
                self.add_error("repeat_count", "Mehrere Termine brauchen eine Wiederholung.")
        else:
            self._forget_errors("repeat_count", "repeat_until")
        return 1, None

    def _forget_errors(self, *names):
        # Values of alternatives that were not chosen are ignored, valid or not.
        for name in names:
            self._errors.pop(name, None)

    def _clean_series(self, data):
        """Return the stored (count, until) pair; errors go to the field that can fix them.

        After an error the shortest valid series stands in, so that one mistake
        does not produce further messages about the same choice.
        """
        frequency, start, until = data["frequency"], data.get("start"), data.get("repeat_until")
        if frequency == "none":
            return self._clean_single(data)
        ends = self._series_ends(data)
        if ends == "never":
            self._forget_errors("repeat_count", "repeat_until")
            return None, None
        if ends == "count":
            self._forget_errors("repeat_until")
            count = data.get("repeat_count")
            if not self.has_error("repeat_count") and (count is None or count < 2):
                self.add_error("repeat_count", f"Bitte 2 bis {MAX_COUNT} Termine angeben oder „Kein Ende“ wählen.")
            return (2 if self.has_error("repeat_count") else count), None
        self._forget_errors("repeat_count")
        if until is None and not self.has_error("repeat_until"):
            self.add_error("repeat_until", "Bitte den letzten Tag angeben oder „Kein Ende“ wählen.")
        if until is None or start is None or self.has_error("repeat_until"):
            return 2, None
        try:
            return count_until(start, frequency, until), until
        except (ValueError, OverflowError) as error:
            self.add_error("repeat_until", str(error))
            return 2, None

    def _keep_exceptions(self, start, end, data):
        """Skipped dates outside the new rule vanish; edited occurrences must not."""
        row = self.instance
        rule = Event(start=start, frequency=data["frequency"], repeat_count=data["repeat_count"])
        try:
            series_end_date(start, end, rule.frequency, rule.repeat_count)
        except (ValueError, OverflowError) as error:
            self.add_error("start", str(error))
            return
        repeats = rule.frequency != "none"
        row.cancelled_dates = sorted(day for day in set(row.cancelled_dates)
                                     if series_contains(rule, [day])) if repeats else []
        if row.occurrence_overrides and not (repeats and series_contains(rule, row.occurrence_overrides)):
            self.add_error(None, "Geänderte Vorkommen zuerst auf die Serie zurücksetzen; "
                                 "die Serienänderung würde sie verlieren.")

    def _instant(self, day, clock, zone):
        """New times must be unambiguous. An occurrence of a series without end may
        already lie in the repeated hour; editing its title must not fail on that."""
        for at in self.stored_instants:
            if at.astimezone(zone).replace(tzinfo=None) == datetime.combine(day, clock):
                return at
        return local_instant(day, clock, zone)

    def clean(self):
        data = super().clean()
        data["frequency"] = data.get("frequency") or "none"
        data["repeat_count"], data["repeat_until"] = self._clean_series(data)
        # An omitted form value would otherwise fall back to the model default.
        self.instance.repeat_count, self.instance.repeat_until = data["repeat_count"], data["repeat_until"]
        self.instance.start_at = self.instance.end_at = None
        start, end = data.get("start"), data.get("end")
        first, last = data.get("start_time"), data.get("end_time")
        if data.get("open_end"):
            if first is None:
                self.add_error("open_end", "„Ende offen“ braucht eine Beginn-Uhrzeit.")
                return data
            if last is not None:
                self.add_error("end_time", "Bei „Ende offen“ keine Ende-Uhrzeit angeben.")
                return data
            data["end"] = end = start
            # Minimal technical interval; every projection hides it as "no end".
            last = (datetime.combine(start, first) + timedelta(minutes=1)).time() if start else None
            if last is not None and last < first:
                self.add_error("open_end", "„Ende offen“ ab 23:59 Uhr nicht möglich.")
                return data
        if self.inclusive_dates and start is not None and not self.has_error("end"):
            end = end or start
            if first is None and last is None:
                try:
                    end += timedelta(days=1)
                except OverflowError:
                    self.add_error("end", "Ungültiges Enddatum.")
                    return data
            data["end"] = end
        if start is None or end is None:
            return data
        if not (self.has_error("repeat_count") or self.has_error("repeat_until")):
            self._keep_exceptions(start, end, data)
        if first is None and last is None:
            data["zone"] = ""
            if end <= start:
                self.add_error("end", "Ganztags: Ende muss nach Beginn liegen.")
        elif first is None or last is None:
            self.add_error(None, "Beide Uhrzeiten sind erforderlich.")
        else:
            try:
                zone = event_zone(data.get("zone"))
                if any(t.second or t.microsecond for t in (first, last)):
                    raise ValueError("Uhrzeiten bitte minutengenau eingeben.")
                self.instance.start_at = self._instant(start, first, zone)
                self.instance.end_at = self._instant(end, last, zone)
            except (ValueError, OverflowError) as error:
                self.add_error(None, str(error))
        return data


class TaskForm(EntryForm):
    frequency = forms.ChoiceField(required=False, choices=Task._meta.get_field("frequency").choices,
                                  label="Wiederholung")

    def clean(self):
        data = super().clean()
        frequency = data.get("frequency") or (
            self.instance.frequency if not self.instance._state.adding else "none")
        data["frequency"] = frequency
        if self.instance.done and (frequency != self.instance.frequency
                or (frequency != "none" and data.get("due") != self.instance.due)):
            self.add_error("frequency", "Wiederholung und Frist erledigter Serienaufgaben nicht ändern.")
        return data

    class Meta:
        model = Task
        fields = ["title", "visibility", "due", "due_time", "frequency", "color", "important", "warning_minutes", "reminder"]
        labels = {"title": "Aufgabe", "visibility": "Sichtbarkeit", "due": "Frist"}
        widgets = {"due": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
                   "title": forms.TextInput(attrs={"placeholder": "Aufgabe hinzufügen …"})}


class ShoppingForm(EntryForm):
    class Meta:
        model = ShoppingItem
        fields = ["title", "visibility", "quantity", "due", "due_time", "color", "important", "warning_minutes", "reminder"]
        labels = {"title": "Artikel", "visibility": "Sichtbarkeit", "quantity": "Menge"}
        widgets = {"due": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
                   "title": forms.TextInput(attrs={"placeholder": "Artikel hinzufügen …", "list": "shopping-suggestions"})}


class PreparationForm(forms.Form):
    title = forms.CharField(max_length=200, label="Aufgabe")
    lead_days = forms.IntegerField(min_value=0, max_value=365, initial=1, label="Tage vorher")
    revision = forms.IntegerField(min_value=1, widget=forms.HiddenInput)
    operation_id = forms.UUIDField(initial=uuid.uuid4, widget=forms.HiddenInput)


class CompletionForm(forms.Form):
    revision = forms.IntegerField(min_value=1, max_value=2147483646)
    done = forms.ChoiceField(choices=[("true", "Erledigt"), ("false", "Offen")])
