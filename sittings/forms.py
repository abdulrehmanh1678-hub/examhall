from django import forms
from django.core.exceptions import ValidationError

from papers.questions import CHOICE_KINDS, Kind
from people.models import Classroom

from .models import Assignment


class LocalDateTime(forms.DateTimeInput):
    input_type = "datetime-local"

    def __init__(self):
        super().__init__(format="%Y-%m-%dT%H:%M")


class AssignmentForm(forms.ModelForm):
    class Meta:
        model = Assignment
        fields = ["classroom", "opens_at", "closes_at"]
        labels = {"classroom": "Class", "opens_at": "Opens", "closes_at": "Closes"}
        widgets = {"opens_at": LocalDateTime, "closes_at": LocalDateTime}

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            del self.fields["classroom"]
        else:
            free = Classroom.objects.for_teacher(user).filter(archived=False)
            self.fields["classroom"].queryset = free.exclude(assignments__exam=self.instance.exam)

    def clean(self):
        cleaned = super().clean()
        opens, closes = cleaned.get("opens_at"), cleaned.get("closes_at")
        if opens and closes:
            allowed = self.instance.exam.duration_minutes
            if closes <= opens:
                self.add_error("closes_at", "Closing has to be after opening.")
            elif (closes - opens).total_seconds() < allowed * 60:
                self.add_error("closes_at", f"That's shorter than the {allowed} minutes students are allowed.")
        return cleaned


class MinutesForm(forms.Form):
    minutes = forms.IntegerField(min_value=1, max_value=300)


class MarkForm(forms.Form):
    marks = forms.DecimalField(max_digits=6, decimal_places=2, min_value=0)
    feedback = forms.CharField(required=False, max_length=2000)


class KeyForm(forms.Form):
    voided = forms.BooleanField(required=False, label="Leave this question out: give everyone full marks")
    partial = forms.BooleanField(required=False, label="Give part marks for some of the right options")
    answer = forms.CharField(required=False, label="Right answer", max_length=60)
    tolerance = forms.CharField(required=False, label="Accept answers within ±", max_length=60)
    accepted = forms.CharField(
        required=False, label="Accepted answers, one to a line", widget=forms.Textarea(attrs={"rows": 4})
    )
    case_sensitive = forms.BooleanField(required=False, label="Capitals matter")
    guide = forms.CharField(required=False, label="Marking guide", widget=forms.Textarea(attrs={"rows": 4}))

    FIELDS = {
        Kind.SINGLE: [],
        Kind.MULTI: ["partial"],
        Kind.NUMERIC: ["answer", "tolerance"],
        Kind.SHORT: ["accepted", "case_sensitive"],
        Kind.WRITTEN: ["guide"],
    }

    def __init__(self, *args, question, **kwargs):
        self.question = question
        spec = question.spec
        kwargs["initial"] = {
            **spec,
            "accepted": "\n".join(spec.get("accepted", [])),
            "voided": question.voided,
        }
        super().__init__(*args, **kwargs)
        keep = {"voided", *self.FIELDS[question.kind]}
        for name in set(self.fields) - keep:
            del self.fields[name]

    @property
    def has_options(self):
        return self.question.kind in CHOICE_KINDS

    def spec(self):
        data, old = self.cleaned_data, self.question.spec
        if self.has_options:
            right = set(self.data.getlist("correct"))
            options = [{**option, "correct": option["id"] in right} for option in old["options"]]
            return {"options": options, "partial": data.get("partial", False)}
        if self.question.kind == Kind.SHORT:
            return {"accepted": data["accepted"].splitlines(), "case_sensitive": data["case_sensitive"]}
        return {**old, **{name: data[name] for name in self.FIELDS[self.question.kind]}}


def parse_save(payload):
    """Check the shape of a save sent by the exam page. What the answers mean is checked under the lock."""
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        raise ValidationError("Expected a list of items.")
    if len(payload["items"]) > 200:
        raise ValidationError("Too many answers at once.")
    items = []
    for item in payload["items"]:
        if not isinstance(item, dict):
            raise ValidationError("Expected an object.")
        for name in ("question", "seq", "base"):
            number = item.get(name)
            if not isinstance(number, int) or isinstance(number, bool) or not 0 <= number < 2**53:
                raise ValidationError(f"{name} has to be a whole number.")
        writer = item.get("writer")
        if (
            not isinstance(writer, str)
            or not 1 <= len(writer) <= 36
            or not writer.isascii()
            or not writer.isprintable()
        ):
            raise ValidationError("writer is missing.")
        items.append({name: item.get(name) for name in ("question", "seq", "base", "writer", "value")})
    return items
