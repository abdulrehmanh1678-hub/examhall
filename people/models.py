import zoneinfo

from django.contrib.auth.models import AbstractUser, UserManager
from django.core.exceptions import ValidationError
from django.db import models


def validate_timezone(value):
    if value not in zoneinfo.available_timezones():
        raise ValidationError(f"{value} is not a time zone name. Use one like Asia/Karachi.")


class School(models.Model):
    name = models.CharField(max_length=120, unique=True)
    timezone = models.CharField(max_length=64, default="UTC", validators=[validate_timezone])

    def __str__(self):
        return self.name


class User(AbstractUser):
    """One account. Students are often under age, so no email address is ever asked for."""

    class Role(models.TextChoices):
        ADMIN = "admin", "School admin"
        TEACHER = "teacher", "Teacher"
        STUDENT = "student", "Student"

    first_name = None
    last_name = None
    email = None

    full_name = models.CharField(max_length=120)
    role = models.CharField(max_length=10, choices=Role, default=Role.STUDENT)
    school = models.ForeignKey(School, on_delete=models.PROTECT, null=True, blank=True, related_name="users")
    must_change_password = models.BooleanField(default=False)

    REQUIRED_FIELDS = ["full_name"]
    EMAIL_FIELD = ""

    objects = UserManager()

    class Meta:
        ordering = ["full_name", "id"]

    def __str__(self):
        return self.full_name or self.username

    def clean(self):
        # AbstractUser.clean() normalises an email field that this model doesn't have.
        self.username = self.normalize_username(self.username)

    def get_full_name(self):
        return self.full_name

    def get_short_name(self):
        return self.full_name.split(" ")[0]

    @property
    def is_student(self):
        return self.role == self.Role.STUDENT

    @property
    def is_admin(self):
        return self.role == self.Role.ADMIN

    @property
    def is_teaching(self):
        return self.role in {self.Role.TEACHER, self.Role.ADMIN}


class ClassroomQuerySet(models.QuerySet):
    def for_teacher(self, user):
        """Admins see every class in their school, teachers the ones they teach."""
        mine = self.filter(school_id=user.school_id)
        return mine if user.is_admin else mine.filter(teachers=user)


class Classroom(models.Model):
    school = models.ForeignKey(School, on_delete=models.CASCADE, related_name="classrooms")
    name = models.CharField(max_length=120)
    teachers = models.ManyToManyField(User, related_name="teaches", blank=True)
    students = models.ManyToManyField(User, related_name="attends", blank=True)
    archived = models.BooleanField(default=False)

    objects = ClassroomQuerySet.as_manager()

    class Meta:
        ordering = ["name", "id"]
        constraints = [models.UniqueConstraint(fields=["school", "name"], name="class_name_once_per_school")]

    def __str__(self):
        return self.name
