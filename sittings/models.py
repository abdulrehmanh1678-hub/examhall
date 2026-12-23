import uuid
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.db.models import Exists, OuterRef, Q

from papers.models import Exam, PaperQuestion
from papers.questions import Verdict, describe_value
from people.models import Classroom

from . import clock


class AssignmentQuerySet(models.QuerySet):
    def for_teacher(self, user):
        """An exam's owner and the teachers of the class can run it. So can the school's admins."""
        mine = self.filter(classroom__school_id=user.school_id)
        if user.is_admin:
            return mine
        teaches = Classroom.teachers.through.objects.filter(classroom=OuterRef("classroom"), user=user)
        return mine.filter(Q(exam__owner=user) | Exists(teaches))

    def for_student(self, user):
        return self.filter(classroom__students=user, classroom__archived=False)


class Assignment(models.Model):
    """An exam set for one class, with the times between which students may sit it."""

    class Release(models.TextChoices):
        TOTAL = "total", "The total mark only"
        FULL = "full", "Marks, feedback and right answers"

    exam = models.ForeignKey(Exam, on_delete=models.PROTECT, related_name="assignments")
    classroom = models.ForeignKey(Classroom, on_delete=models.PROTECT, related_name="assignments")
    opens_at = models.DateTimeField("opens")
    closes_at = models.DateTimeField("closes")
    released_at = models.DateTimeField(null=True, blank=True)
    release_level = models.CharField(max_length=10, choices=Release, blank=True)

    objects = AssignmentQuerySet.as_manager()

    class Meta:
        ordering = ["opens_at", "id"]
        constraints = [
            models.UniqueConstraint(fields=["exam", "classroom"], name="exam_once_per_class"),
            models.CheckConstraint(condition=Q(closes_at__gt=models.F("opens_at")), name="closes_after_opening"),
        ]

    def __str__(self):
        return f"{self.exam} · {self.classroom}"

    @property
    def shows_answers(self):
        return self.released_at is not None and self.release_level == self.Release.FULL


class ExtraTime(models.Model):
    """Minutes added for one student: agreed beforehand, or given during the exam."""

    assignment = models.ForeignKey(Assignment, on_delete=models.CASCADE, related_name="extra_times")
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    minutes = models.PositiveSmallIntegerField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["assignment", "student"], name="one_extra_time_each")]


class Sitting(models.Model):
    """One student's attempt. ``deadline`` is fixed by the server at the start and only a teacher can move it."""

    class EndedBy(models.TextChoices):
        STUDENT = "student", "Handed in"
        CLOCK = "clock", "Time ran out"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    assignment = models.ForeignKey(Assignment, on_delete=models.PROTECT, related_name="sittings")
    # Repeats assignment.exam so that the database itself can hold a student to one attempt per exam,
    # even when two of their classes were set the same one.
    exam = models.ForeignKey(Exam, on_delete=models.PROTECT, related_name="sittings")
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="sittings")
    seed = models.PositiveIntegerField()
    started_at = models.DateTimeField()
    deadline = models.DateTimeField()
    last_seen_at = models.DateTimeField()
    submitted_at = models.DateTimeField(null=True, blank=True)
    ended_by = models.CharField(max_length=10, choices=EndedBy, blank=True)
    score = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    max_score = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    to_mark = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["student__full_name", "started_at"]
        constraints = [models.UniqueConstraint(fields=["exam", "student"], name="one_attempt_per_exam")]
        indexes = [models.Index(fields=["submitted_at", "deadline"])]

    def __str__(self):
        return f"{self.student} · {self.exam}"

    @property
    def is_open(self):
        return self.submitted_at is None

    @property
    def cutoff(self):
        return self.deadline + timedelta(seconds=settings.SAVE_GRACE_SECONDS)

    @property
    def remaining_ms(self):
        if not self.is_open:
            return 0
        return max(0, int((self.deadline - clock.now()).total_seconds() * 1000))

    @property
    def late_count(self):
        return self.answers.exclude(late_at=None).count()

    @property
    def percent(self):
        if self.score is None or not self.max_score:
            return None
        return self.score * 100 / self.max_score


class Answer(models.Model):
    """The latest saved answer to one question.

    ``version`` counts accepted saves. ``writer`` and ``writer_seq`` say which browser tab made the
    last one and which of its saves it was, so a retry isn't mistaken for a second person typing.
    """

    sitting = models.ForeignKey(Sitting, on_delete=models.CASCADE, related_name="answers")
    question = models.ForeignKey(PaperQuestion, on_delete=models.PROTECT, related_name="answers")
    value = models.JSONField(null=True, blank=True)
    version = models.PositiveIntegerField(default=0)
    writer = models.CharField(max_length=36, blank=True)
    writer_seq = models.PositiveBigIntegerField(default=0)
    saved_at = models.DateTimeField(null=True, blank=True)

    # Reached the server after time was up. Never counted unless a teacher accepts it.
    late_value = models.JSONField(null=True, blank=True)
    late_at = models.DateTimeField(null=True, blank=True)

    verdict = models.CharField(max_length=10, choices=Verdict, blank=True)
    marks = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    marked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    feedback = models.TextField(blank=True, max_length=2000)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["sitting", "question"], name="one_answer_per_question")]

    @property
    def shown(self):
        return describe_value(self.question, self.value)

    @property
    def late_shown(self):
        return describe_value(self.question, self.late_value)


class Event(models.Model):
    """What happened during a sitting, for the day somebody asks."""

    sitting = models.ForeignKey(Sitting, on_delete=models.CASCADE, related_name="events")
    at = models.DateTimeField()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, related_name="+")
    text = models.CharField(max_length=300)

    class Meta:
        ordering = ["at", "id"]
