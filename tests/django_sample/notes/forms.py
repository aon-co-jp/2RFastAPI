from django import forms
from django.core.exceptions import ValidationError

from .models import Attachment, Board, Note, Tag


class ContactForm(forms.Form):
    name = forms.CharField(max_length=20)
    email = forms.EmailField()
    age = forms.IntegerField(min_value=0, max_value=150, required=False)
    topic = forms.ChoiceField(choices=[("bug", "Bug"), ("idea", "Idea")])
    agree = forms.BooleanField()

    def clean_name(self):
        name = self.cleaned_data["name"]
        if name.lower() == "admin":
            raise ValidationError("This name is reserved.")
        return name.title()

    def clean(self):
        data = super().clean()
        if data.get("topic") == "bug" and not data.get("age"):
            raise ValidationError("Bug reports need an age (test rule).")
        return data


class NoteForm(forms.ModelForm):
    class Meta:
        model = Note
        fields = ["title", "body", "priority", "done", "tag"]


class AttachmentForm(forms.ModelForm):
    class Meta:
        model = Attachment
        fields = ["title", "file"]


class UploadForm(forms.Form):
    doc = forms.FileField(max_length=12)


class BoardForm(forms.ModelForm):
    class Meta:
        model = Board
        fields = ["name", "notes"]


class LineForm(forms.Form):
    item = forms.CharField(max_length=20)
    qty = forms.IntegerField(min_value=1)


LineFormSet = forms.formset_factory(LineForm, extra=2, max_num=3, validate_max=True, min_num=1, validate_min=True, can_delete=True)
TagFormSet = forms.modelformset_factory(Tag, fields=["name"], extra=1, can_delete=True)
TagNoteFormSet = forms.inlineformset_factory(Tag, Note, fields=["title", "priority"], extra=1)
