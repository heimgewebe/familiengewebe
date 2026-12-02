from django import forms
from .models import Event, Task, ShoppingItem


class EntryForm(forms.ModelForm):
    def clean_title(self):
        title = self.cleaned_data["title"].strip()
        if not title or any(ord(c) < 32 for c in title):
            raise forms.ValidationError("Ungültiger Titel")
        return title


class EventForm(EntryForm):
    class Meta:
        model = Event
        fields = ["title", "visibility", "start", "end"]
        labels = {"title": "Termin", "visibility": "Sichtbarkeit", "start": "Beginn",
                  "end": "Ende (exklusiv, Folgetag bei eintägigem Termin)"}
        widgets = {k: forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d") for k in ("start", "end")}

    def clean(self):
        data = super().clean()
        if data.get("start") and data.get("end") and data["end"] <= data["start"]:
            self.add_error("end", "Ende muss nach Beginn liegen.")
        return data


class TaskForm(EntryForm):
    class Meta:
        model = Task
        fields = ["title", "visibility", "due"]
        labels = {"title": "Aufgabe", "visibility": "Sichtbarkeit", "due": "Frist"}
        widgets = {"due": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}


class ShoppingForm(EntryForm):
    class Meta:
        model = ShoppingItem
        fields = ["title", "visibility", "quantity"]
        labels = {"title": "Artikel", "visibility": "Sichtbarkeit", "quantity": "Menge"}


class CompletionForm(forms.Form):
    revision = forms.IntegerField(min_value=1, max_value=2147483646)
    done = forms.ChoiceField(choices=[("true", "Erledigt"), ("false", "Offen")])
