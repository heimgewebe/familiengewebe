import uuid
from datetime import datetime, timedelta
from django import forms
from .models import Event, Task, ShoppingItem
from .appearance import normalize_color, MAX_WARNING_MINUTES, valid_color
from .calendar_core import MAX_COUNT, count_until, event_zone, local_instant, occurrence_days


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
    repeat_count = forms.IntegerField(required=False, min_value=1, max_value=MAX_COUNT, initial=1, label="Anzahl Termine")
    open_end = forms.BooleanField(required=False, label="Ende offen",
                                  help_text="Für Uhrzeittermine ohne bekannte Endzeit; Ende-Uhrzeit leer lassen.")
    repeat_until = forms.DateField(required=False, label="Oder Serie bis einschließlich",
                                   help_text=f"Statt einer Anzahl; höchstens {MAX_COUNT} Termine.",
                                   widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))

    class Meta:
        model = Event
        fields = ["title", "visibility", "start", "start_time", "end", "end_time", "open_end", "zone", "frequency",
                  "repeat_count", "color", "important", "warning_minutes", "reminder"]
        labels = {"title": "Termin", "visibility": "Sichtbarkeit", "start": "Beginn",
                  "end": "Enddatum (bei Ganztag exklusiv)"}
        widgets = {k: forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d") for k in ("start", "end")}

    def __init__(self, *args, inclusive_dates=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.inclusive_dates = inclusive_dates
        if inclusive_dates:
            self.fields["end"].label = "Bis (einschließlich)"
            self.fields["end"].required = False
            self.fields["end"].help_text = "Leer lassen für einen Termin am selben Tag."
        if not self.instance._state.adding and not self.is_bound:
            if inclusive_dates and self.instance.start_at is None:
                self.initial["end"] = self.instance.end - timedelta(days=1)
            if self.instance.start_at is not None:
                zone = event_zone(self.instance.zone)
                self.initial["start_time"] = self.instance.start_at.astimezone(zone).time()
                if not self.instance.open_end:
                    self.initial["end_time"] = self.instance.end_at.astimezone(zone).time()
            else:
                self.initial["zone"] = "Europe/Berlin"

    def _apply_repeat_until(self, data):
        """Translate an inclusive series end date into the stored occurrence count."""
        start, until = data.get("start"), data["repeat_until"]
        if data["frequency"] == "none":
            self.add_error("repeat_until", "Ein Serienende braucht eine Wiederholung.")
            return False
        if start is None:
            return False
        if self.data.get(self.add_prefix("repeat_count")) not in (None, "", "1") and self.instance._state.adding:
            self.add_error("repeat_until", "Entweder Anzahl oder Serienende angeben.")
            return False
        try:
            count = count_until(start, data["frequency"], until)
        except (ValueError, OverflowError) as error:
            self.add_error("repeat_until", str(error))
            return False
        data["repeat_count"] = count
        return True

    def clean(self):
        data = super().clean()
        data["frequency"] = data.get("frequency") or "none"
        data["repeat_count"] = data.get("repeat_count") or 1
        if data.get("repeat_until") is not None and not self._apply_repeat_until(data):
            return data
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
        try:
            days = {d.isoformat() for d in occurrence_days(start, data["frequency"], data["repeat_count"])}
            self.instance.cancelled_dates = sorted(set(self.instance.cancelled_dates) & days) if data["frequency"] != "none" else []
            if self.instance.occurrence_overrides and (data["frequency"] == "none" or
                    not set(self.instance.occurrence_overrides).issubset(days)):
                self.add_error(None, "Geänderte Vorkommen zuerst auf die Serie zurücksetzen; die Serienänderung würde sie verlieren.")
        except (ValueError, OverflowError) as error:
            self.add_error(None, str(error))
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
                self.instance.start_at = local_instant(start, first, zone)
                self.instance.end_at = local_instant(end, last, zone)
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
