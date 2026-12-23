from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.core.cache import cache
from django.test import Client
from django.utils import timezone

from papers.models import Exam, Question, QuestionBank
from papers.questions import clean_spec
from papers.services import add_questions
from people.models import Classroom, School, User
from sittings import services
from sittings.models import Assignment


@pytest.fixture(autouse=True)
def empty_cache():
    cache.clear()


class FakeClock:
    """The server's clock, under a test's control."""

    def __init__(self):
        self.time = timezone.now().replace(microsecond=0)

    def __call__(self):
        return self.time

    def forward(self, **delta):
        self.time += timedelta(**delta)
        return self.time


@pytest.fixture
def clock(monkeypatch):
    fake = FakeClock()
    monkeypatch.setattr("sittings.clock.now", fake)
    return fake


def options(*texts, right=(0,), **more):
    return {"options": [{"text": text, "correct": index in right} for index, text in enumerate(texts)], **more}


def make_user(school, username, role=User.Role.STUDENT, **more):
    user = User(username=username, full_name=more.pop("full_name", username.title()), role=role, school=school, **more)
    user.set_password("a-good-password")
    user.save()
    return user


def make_question(bank, kind="single", marks=1, spec=None, **more):
    spec = (
        spec
        or {
            "single": options("KEY right", "wrong one", "wrong two"),
            "multi": options("KEY a", "KEY b", "wrong c", right=(0, 1), partial=True),
            "numeric": {"answer": "12.5", "tolerance": "0.1", "unit": "cm"},
            "short": {"accepted": ["Photosynthesis"]},
            "written": {"guide": "KEY guide"},
        }[kind]
    )
    more.setdefault("text", f"A {kind} question")
    question = Question(bank=bank, kind=kind, marks=marks, spec=clean_spec(kind, spec), **more)
    question.save()
    return question


@pytest.fixture
def world(db, clock):
    """Two schools. The first has a class of three, taught by Tara, with a five-question exam open now."""
    w = SimpleNamespace(clock=clock)
    w.school = School.objects.create(name="Hillside", timezone="Asia/Karachi")
    w.other_school = School.objects.create(name="Lakeside")
    w.admin = make_user(w.school, "admin", User.Role.ADMIN)
    w.tara = make_user(w.school, "tara", User.Role.TEACHER)
    w.colleague = make_user(w.school, "colleague", User.Role.TEACHER)
    w.stranger = make_user(w.other_school, "stranger", User.Role.ADMIN)
    w.ann, w.ben, w.cat = (make_user(w.school, name) for name in ("ann", "ben", "cat"))
    w.outsider = make_user(w.school, "outsider")
    w.classroom = Classroom.objects.create(school=w.school, name="10A")
    w.classroom.teachers.add(w.tara)
    w.classroom.students.add(w.ann, w.ben, w.cat)
    w.bank = QuestionBank.objects.create(school=w.school, owner=w.tara, name="Science")
    kinds = [("single", 1), ("multi", 2), ("numeric", 2), ("short", 1), ("written", 4)]
    w.bank_questions = [make_question(w.bank, kind, marks) for kind, marks in kinds]
    w.exam = Exam.objects.create(school=w.school, owner=w.tara, title="Unit test", duration_minutes=30)
    w.questions = dict(zip([kind for kind, _ in kinds], add_questions(w.exam, w.bank_questions), strict=True))
    w.assignment = Assignment.objects.create(
        exam=w.exam,
        classroom=w.classroom,
        opens_at=clock.time - timedelta(minutes=5),
        closes_at=clock.time + timedelta(hours=2),
    )
    return w


def client_for(user):
    client = Client()
    client.force_login(user)
    return client


def right_value(question):
    if question.kind == "single":
        return next(option["id"] for option in question.spec["options"] if option["correct"])
    if question.kind == "multi":
        return [option["id"] for option in question.spec["options"] if option["correct"]]
    return {"numeric": "12.5", "short": "photosynthesis", "written": "An essay"}[question.kind]


def wrong_value(question):
    if question.kind == "single":
        return next(option["id"] for option in question.spec["options"] if not option["correct"])
    if question.kind == "multi":
        return [option["id"] for option in question.spec["options"] if not option["correct"]]
    return {"numeric": "99", "short": "respiration", "written": "No idea"}[question.kind]


def item(question, value, seq=1, base=0, writer="tab-1"):
    return {"question": question.pk, "value": value, "seq": seq, "base": base, "writer": writer}


def save_one(sitting, question, value, **more):
    """Save one answer and return what the server said about it."""
    _, results = services.save_answers(sitting.pk, [item(question, value, **more)])
    return results[question.pk]
