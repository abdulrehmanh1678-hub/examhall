"""Two things at the same instant. These need a real PostgreSQL, because SQLite takes one writer at a time."""

import threading
import time
from decimal import Decimal

import pytest
from django.db import connection, transaction

from papers.services import PaperLocked, add_questions
from sittings import services
from sittings.models import ExtraTime, Sitting

from .conftest import item

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif("connection.vendor != 'postgresql'", reason="needs PostgreSQL"),
]


def together(*jobs):
    """Run every job in its own thread and connection, released at the same moment."""
    gate = threading.Barrier(len(jobs))
    results = [None] * len(jobs)

    def run(index, job):
        try:
            gate.wait(5)
            results[index] = job()
        except Exception as error:
            results[index] = error
        finally:
            connection.close()

    threads = [threading.Thread(target=run, args=pair) for pair in enumerate(jobs)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(20)
    assert not any(thread.is_alive() for thread in threads), "deadlock"
    return results


def test_pressing_start_many_times_at_once_gives_one_sitting(world):
    results = together(*[lambda: services.start(world.assignment, world.ann)] * 8)
    assert {type(result) for result in results} == {Sitting}
    assert len({result.pk for result in results}) == Sitting.objects.count() == 1


def test_a_whole_class_can_start_at_once(world):
    students = [world.ann, world.ben, world.cat]
    together(*[lambda s=student: services.start(world.assignment, s) for student in students])
    assert Sitting.objects.count() == 3


def test_parallel_saves_keep_the_newest_and_lose_none(world):
    sitting = services.start(world.assignment, world.ann)
    q, other = world.questions["short"], world.questions["written"]
    jobs = [lambda n=n: services.save_answers(sitting.pk, [item(q, f"v{n}", seq=n)]) for n in range(1, 11)]
    jobs.append(lambda: services.save_answers(sitting.pk, [item(other, "essay")]))
    results = together(*jobs)
    assert not [result for result in results if isinstance(result, Exception)]
    assert sitting.answers.get(question=q).value == "v10"
    assert sitting.answers.get(question=other).value == "essay"


def test_a_save_racing_the_hand_in_is_either_counted_or_refused(world):
    q = world.questions["short"]
    for student in (world.ann, world.ben, world.cat):
        sitting = services.start(world.assignment, student)
        (_, saved), done = together(
            lambda pk=sitting.pk: services.save_answers(pk, [item(q, "photosynthesis")]),
            lambda pk=sitting.pk: services.submit(pk),
        )
        assert not isinstance(done, Exception)
        sitting.refresh_from_db()
        assert sitting.score == (1 if saved[q.pk]["status"] == "saved" else 0)


def test_the_paper_cannot_change_in_the_moment_someone_starts(world):
    started = threading.Event()

    def student():
        with transaction.atomic():
            sitting = services.start(world.assignment, world.ann)
            started.set()
            time.sleep(0.4)  # started, but nobody else can see it yet
        return sitting

    def teacher():
        started.wait(5)
        return add_questions(world.exam, [world.bank_questions[0]])

    sitting, added = together(student, teacher)
    assert isinstance(added, PaperLocked), added
    assert world.exam.questions.count() == 5
    services.submit(sitting.pk)
    assert sitting.answers.count() == 5


def test_two_teachers_giving_time_both_count(world):
    sitting = services.start(world.assignment, world.ann)
    before = sitting.deadline
    together(*[lambda: services.add_time(world.assignment, world.ann, 5, world.tara)] * 4)
    sitting.refresh_from_db()
    assert (sitting.deadline - before).total_seconds() == 20 * 60
    assert ExtraTime.objects.get().minutes == 20


def test_marking_by_two_people_keeps_the_total_right(world):
    sitting = services.start(world.assignment, world.ann)
    short, written = world.questions["short"], world.questions["written"]
    services.save_answers(sitting.pk, [item(short, "hmm"), item(written, "essay")])
    services.submit(sitting.pk)
    one, two = sitting.answers.get(question=short), sitting.answers.get(question=written)
    together(
        lambda: services.give_marks(one, Decimal(1), world.tara),
        lambda: services.give_marks(two, Decimal(3), world.admin),
    )
    sitting.refresh_from_db()
    assert (sitting.score, sitting.to_mark) == (4, 0)
