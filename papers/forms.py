from django import forms
from django.core.exceptions import ValidationError

from .models import Exam, Question, QuestionBank
from .questions import CHOICE_KINDS, MAX_OPTIONS, Kind, clean_spec


class BankForm(forms.ModelForm):
    class Meta:
        model = QuestionBank
        fields = ["name", "shared"]


class QuestionForm(forms.ModelForm):
    """One form for all five kinds. The page shows the parts that belong to the chosen kind."""

    partial = forms.BooleanField(required=False, label="Give part marks for some of the right options")
    answer = forms.CharField(required=False, label="Right answer", max_length=60)
    tolerance = forms.CharField(
        required=False, label="Accept answers within ±", max_length=60, help_text="0 or empty for an exact match."
    )
    unit = forms.CharField(required=False, label="Unit", max_length=20, help_text="Shown beside the answer box.")
    accepted = forms.CharField(
        required=False,
        label="Accepted answers, one to a line",
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="Capitals, accents and extra spaces don't matter. Anything else comes to you to mark.",
    )
    case_sensitive = forms.BooleanField(required=False, label="Capitals matter")
    guide = forms.CharField(
        required=False,
        label="Marking guide",
        widget=forms.Textarea(attrs={"rows": 4}),
        help_text="What earns the marks. You see it while marking.",
    )

    class Meta:
        model = Question
        fields = ["kind", "text", "marks", "topic", "explanation"]
        widgets = {
            "kind": forms.RadioSelect,
            "text": forms.Textarea(attrs={"rows": 4, "dir": "auto"}),
            "explanation": forms.Textarea(attrs={"rows": 3, "dir": "auto"}),
        }
        help_texts = {"explanation": "Students see this with their result, if you show them the answers."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["kind"].choices = Kind.choices
        self.fields["marks"].widget.attrs.update({"step": "0.25", "min": "0.25"})
        spec = self.instance.spec or {} if self.instance.pk else {}
        if self.instance.pk and not self.is_bound:
            for name in ("partial", "answer", "tolerance", "unit", "case_sensitive", "guide"):
                self.initial[name] = spec.get(name)
            self.initial["accepted"] = "\n".join(spec.get("accepted", []))
        elif not self.is_bound:
            self.initial.setdefault("kind", Kind.SINGLE)
        self._saved_options = spec.get("options", [])

    @property
    def option_rows(self):
        """What to put in the option boxes: what was just typed, or what is stored."""
        options = self._posted_options() if self.is_bound else self._saved_options
        blank = {"id": "", "text": "", "correct": False}
        options = [*options, *[blank] * (MAX_OPTIONS - len(options))]
        return [{**option, "index": index, "letter": "ABCDEFGH"[index]} for index, option in enumerate(options)]

    def _posted_options(self):
        correct = set(self.data.getlist("correct"))
        return [
            {
                "id": self.data.get(f"option_id_{index}", ""),
                "text": self.data.get(f"option_{index}", ""),
                "correct": str(index) in correct,
            }
            for index in range(MAX_OPTIONS)
        ]

    def clean(self):
        cleaned = super().clean()
        kind = cleaned.get("kind")
        if not kind:
            return cleaned
        if kind in CHOICE_KINDS:
            spec = {"options": self._posted_options(), "partial": cleaned.get("partial")}
        elif kind == Kind.SHORT:
            spec = {
                "accepted": (cleaned.get("accepted") or "").splitlines(),
                "case_sensitive": cleaned.get("case_sensitive"),
            }
        else:
            spec = {name: cleaned.get(name) for name in ("answer", "tolerance", "unit", "guide")}
        try:
            self.instance.spec = clean_spec(kind, spec)
        except ValidationError as error:
            self.add_error(None, error)
        return cleaned


class ImportForm(forms.Form):
    MAX_BYTES = 1_000_000

    file = forms.FileField(label="CSV file", widget=forms.ClearableFileInput(attrs={"accept": ".csv,text/csv"}))

    def clean_file(self):
        file = self.cleaned_data["file"]
        if file.size > self.MAX_BYTES:
            raise ValidationError("The file is larger than 1 MB. Split it into smaller files.")
        return file


class ExamForm(forms.ModelForm):
    class Meta:
        model = Exam
        fields = [
            "title",
            "instructions",
            "duration_minutes",
            "penalty_percent",
            "shuffle_questions",
            "shuffle_options",
        ]
        widgets = {"instructions": forms.Textarea(attrs={"rows": 4, "dir": "auto"})}


class MarksForm(forms.ModelForm):
    class Meta:
        model = Question
        fields = ["marks"]
