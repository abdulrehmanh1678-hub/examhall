from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

from .questions import Kind, describe_key

MARKS = {
    "max_digits": 6,
    "decimal_places": 2,
    "validators": [MinValueValidator(Decimal("0.25")), MaxValueValidator(Decimal("100"))],
}


class QuestionContent(models.Model):
    """What a bank question and its copy on a paper have in common."""

    kind = models.CharField(max_length=10, choices=Kind)
    text = models.TextField("question", max_length=5000)
    marks = models.DecimalField(default=1, **MARKS)
    spec = models.JSONField()
    explanation = models.TextField(blank=True, max_length=3000)
    topic = models.CharField(max_length=80, blank=True)

    class Meta:
        abstract = True

    COPIED = ("kind", "text", "marks", "spec", "explanation", "topic")

    @property
    def key(self):
        return describe_key(self)


class BankQuerySet(models.QuerySet):
    def visible_to(self, user):
        mine = self.filter(school_id=user.school_id)
        return mine if user.is_admin else mine.filter(Q(owner=user) | Q(shared=True))

    def editable_by(self, user):
        mine = self.filter(school_id=user.school_id)
        return mine if user.is_admin else mine.filter(owner=user)


class QuestionBank(models.Model):
    school = models.ForeignKey("people.School", on_delete=models.CASCADE, related_name="banks")
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="banks")
    name = models.CharField(max_length=120)
    shared = models.BooleanField("Let other teachers in the school use these questions", default=False)

    objects = BankQuerySet.as_manager()

    class Meta:
        ordering = ["name", "id"]

    def __str__(self):
        return self.name


class Question(QuestionContent):
    bank = models.ForeignKey(QuestionBank, on_delete=models.CASCADE, related_name="questions")

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return self.text[:80]


class ExamQuerySet(models.QuerySet):
    def editable_by(self, user):
        mine = self.filter(school_id=user.school_id)
        return mine if user.is_admin else mine.filter(owner=user)


class Exam(models.Model):
    school = models.ForeignKey("people.School", on_delete=models.CASCADE, related_name="exams")
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="exams")
    title = models.CharField(max_length=160)
    instructions = models.TextField(blank=True, max_length=4000)
    duration_minutes = models.PositiveSmallIntegerField(
        "time allowed, in minutes", default=60, validators=[MinValueValidator(1), MaxValueValidator(600)]
    )
    shuffle_questions = models.BooleanField("Give each student the questions in a different order", default=False)
    shuffle_options = models.BooleanField("Give each student the options in a different order", default=True)
    penalty_percent = models.PositiveSmallIntegerField(
        "marks lost for a wrong option, as a % of the question's marks",
        default=0,
        validators=[MaxValueValidator(100)],
        help_text="0 for no negative marking. A blank answer never loses marks.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    objects = ExamQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return self.title

    @property
    def total_marks(self):
        return self.questions.aggregate(total=models.Sum("marks"))["total"] or Decimal(0)

    @property
    def is_locked(self):
        """Once anyone has started, the paper can't change under them. Only the key can be put right."""
        return self.sittings.exists()


class PaperQuestion(QuestionContent):
    """A copy, not a link: editing the bank later never changes an exam that was already set."""

    exam = models.ForeignKey(Exam, on_delete=models.CASCADE, related_name="questions")
    source = models.ForeignKey(Question, on_delete=models.SET_NULL, null=True, blank=True, related_name="copies")
    position = models.PositiveIntegerField()
    voided = models.BooleanField(default=False)

    class Meta:
        ordering = ["position", "id"]

    def __str__(self):
        return self.text[:80]
