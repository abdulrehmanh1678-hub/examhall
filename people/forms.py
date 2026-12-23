from django import forms
from django.contrib.auth.forms import AuthenticationForm

from . import throttle
from .accounts import parse_names
from .models import Classroom, User


class SignInForm(AuthenticationForm):
    def clean(self):
        username = self.cleaned_data.get("username") or ""
        if throttle.is_blocked(self.request, username):
            raise forms.ValidationError(
                "Too many wrong passwords for this username. Wait five minutes, then try again."
            )
        try:
            cleaned = super().clean()
        except forms.ValidationError:
            throttle.record_failure(self.request, username)
            raise
        throttle.clear(self.request, username)
        return cleaned


class ClassroomForm(forms.ModelForm):
    class Meta:
        model = Classroom
        fields = ["name", "teachers", "archived"]
        labels = {"name": "Class name", "archived": "Archived (hidden from lists)"}
        widgets = {"teachers": forms.CheckboxSelectMultiple}

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields["teachers"].queryset = User.objects.filter(
            school_id=user.school_id, role__in=[User.Role.TEACHER, User.Role.ADMIN], is_active=True
        )
        if not user.is_admin:
            del self.fields["teachers"]
        if self.instance.pk is None:
            del self.fields["archived"]

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        clash = Classroom.objects.filter(school_id=self.user.school_id, name__iexact=name)
        if clash.exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError("Your school already has a class with this name.")
        return name


class NamesForm(forms.Form):
    LIMIT = 200

    names = forms.CharField(
        label="Full names, one to a line",
        widget=forms.Textarea(attrs={"rows": 6, "placeholder": "Amna Farooq\nBilal Qureshi"}),
    )

    def clean_names(self):
        names = parse_names(self.cleaned_data["names"])
        if not names:
            raise forms.ValidationError("Type at least one name.")
        if len(names) > self.LIMIT:
            raise forms.ValidationError(f"Add at most {self.LIMIT} people at a time.")
        too_long = [name for name in names if len(name) > 120]
        if too_long:
            raise forms.ValidationError(f"This name is too long: {too_long[0][:60]}…")
        return names


class ExistingStudentsForm(forms.Form):
    students = forms.ModelMultipleChoiceField(
        label="Students already in the school", queryset=User.objects.none(), widget=forms.CheckboxSelectMultiple
    )

    def __init__(self, *args, classroom, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["students"].queryset = User.objects.filter(
            school_id=classroom.school_id, role=User.Role.STUDENT, is_active=True
        ).exclude(attends=classroom)
