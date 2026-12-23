"""The server owns the time."""

from datetime import timedelta

import pytest

from people.models import Classroom
from sittings import services
from sittings.models import Assignment, Sitting

from .conftest import client_for, item, right_value, save_one


def start(world, student=None):
    return services.start(world.assignment, student or world.ann)


def test_starting_twice_keeps_the_first_start(world):
    first = start(world)
    world.clock.forward(minutes=10)
    again = start(world)
    assert again.pk == first.pk
    assert again.deadline == first.deadline == first.started_at + timedelta(minutes=30)


def test_reloading_the_page_never_adds_time(world):
    sitting = start(world)
    client = client_for(world.ann)
    seen = []
    for _ in range(3):
        page = client.get(f"/sitting/{sitting.pk}/")
        seen.append(page.context["page_data"]["remainingMs"])
        world.clock.forward(minutes=5)
    assert seen == [1_800_000, 1_500_000, 1_200_000]


def test_nobody_goes_on_past_closing(world):
    world.clock.forward(minutes=110)
    sitting = start(world)
    assert sitting.deadline == world.assignment.closes_at
    page = client_for(world.ben).get(f"/my-exams/{world.assignment.pk}/")
    assert "you have 10 minutes, not 30" in page.text


def test_opening_and_closing(world):
    world.clock.forward(minutes=-6)
    with pytest.raises(services.Refused, match="hasn't opened"):
        start(world)
    world.clock.forward(hours=3)
    with pytest.raises(services.Refused, match="has closed"):
        start(world)
    assert not Sitting.objects.exists()


def test_a_refused_start_says_why_on_the_page(world):
    world.clock.forward(minutes=-6)
    page = client_for(world.ann).post(f"/my-exams/{world.assignment.pk}/", follow=True)
    assert "hasn&#x27;t opened yet" in page.text


def test_saves_count_until_the_deadline_and_a_moment_after(world):
    sitting = start(world)
    q = world.questions["short"]
    world.clock.forward(minutes=30)
    assert save_one(sitting, q, "on the bell", seq=1)["status"] == "saved"
    world.clock.forward(seconds=5)
    assert save_one(sitting, q, "just landed", seq=2)["status"] == "saved"
    world.clock.forward(seconds=1)
    assert save_one(sitting, q, "too late", seq=3)["status"] == "late"
    answer = sitting.answers.get(question=q)
    assert (answer.value, answer.late_value) == ("just landed", "too late")


def test_the_clock_ends_the_exam_at_the_deadline_not_when_someone_looks(world):
    sitting = start(world)
    save_one(sitting, world.questions["single"], right_value(world.questions["single"]))
    world.clock.forward(hours=1)
    assert services.close_expired() == 1
    sitting.refresh_from_db()
    assert sitting.submitted_at == sitting.deadline
    assert sitting.ended_by == "clock"
    assert sitting.score == 1


def test_handing_in_after_the_deadline_counts_as_time_running_out(world):
    sitting = start(world)
    world.clock.forward(minutes=30, seconds=2)
    assert services.submit(sitting.pk).ended_by == "clock"


def test_time_claimed_by_the_browser_is_ignored(world):
    sitting = start(world)
    world.clock.forward(hours=1)
    q = world.questions["short"]
    body = {
        "items": [{**item(q, "photosynthesis"), "saved_at": "2001-01-01T00:00:00Z", "now": 0}],
        "remainingMs": 999_999_999,
    }
    reply = client_for(world.ann).post(f"/sitting/{sitting.pk}/save/", body, content_type="application/json").json()
    assert reply["results"][str(q.pk)]["status"] == "late"
    assert (reply["open"], reply["remainingMs"]) == (False, 0)
    assert sitting.answers.get(question=q).value is None


# --- Extra time ---------------------------------------------------------------------------------


def test_extra_time_agreed_beforehand_moves_the_deadline_and_the_close(world):
    services.add_time(world.assignment, world.ann, 15, world.tara)
    assert start(world).deadline == world.clock.time + timedelta(minutes=45)
    services.add_time(world.assignment, world.ben, 15, world.tara)
    world.clock.time = world.assignment.closes_at + timedelta(minutes=5)
    late_start = start(world, world.ben)
    assert late_start.deadline == world.assignment.closes_at + timedelta(minutes=15)


def test_extra_time_during_the_exam(world):
    sitting = start(world)
    before = sitting.deadline
    services.add_time(world.assignment, world.ann, 10, world.tara)
    sitting.refresh_from_db()
    assert sitting.deadline == before + timedelta(minutes=10)
    assert "Given 10 more minutes" in sitting.events.values_list("text", flat=True)


def test_an_exam_that_ended_too_soon_can_be_opened_again(world):
    sitting = start(world)
    q = world.questions["short"]
    save_one(sitting, q, "photosynthesis")
    services.submit(sitting.pk)
    world.clock.forward(hours=3)
    services.add_time(world.assignment, world.ann, 10, world.tara)
    sitting.refresh_from_db()
    assert sitting.is_open and sitting.score is None
    assert sitting.deadline == world.clock.time + timedelta(minutes=10)
    assert sitting.answers.get(question=q).value == "photosynthesis"
    assert save_one(sitting, q, "changed", seq=2)["status"] == "saved"


def test_an_exam_already_being_marked_stays_closed(world):
    sitting = start(world)
    save_one(sitting, world.questions["written"], "essay")
    services.submit(sitting.pk)
    services.give_marks(sitting.answers.get(question=world.questions["written"]), 3, world.tara)
    with pytest.raises(services.Refused, match="already being marked"):
        services.add_time(world.assignment, world.ann, 10, world.tara)
    assert services.extra_minutes(world.assignment, world.ann) == 0


def test_time_for_everyone_leaves_finished_papers_alone(world):
    done, going = start(world), start(world, world.ben)
    services.submit(done.pk)
    before = going.deadline
    client_for(world.tara).post(f"/set/{world.assignment.pk}/time/", {"student": "all", "minutes": 5})
    done.refresh_from_db()
    going.refresh_from_db()
    assert not done.is_open
    assert going.deadline == before + timedelta(minutes=5)
    assert services.extra_minutes(world.assignment, world.cat) == 5


# --- Changing the window ------------------------------------------------------------------------


def test_closing_later_gives_back_time_that_closing_had_cut(world):
    world.clock.forward(minutes=110)
    sitting = start(world)
    later = world.assignment.closes_at + timedelta(minutes=60)
    services.reschedule(world.assignment, world.assignment.opens_at, later)
    sitting.refresh_from_db()
    assert sitting.deadline == sitting.started_at + timedelta(minutes=30)


def test_the_window_cannot_shrink_under_someone(world):
    start(world)
    with pytest.raises(services.Refused, match="only move later"):
        services.reschedule(
            world.assignment, world.assignment.opens_at, world.assignment.closes_at - timedelta(minutes=1)
        )
    with pytest.raises(services.Refused, match="opening time"):
        services.reschedule(
            world.assignment, world.assignment.opens_at + timedelta(minutes=1), world.assignment.closes_at
        )


def test_a_window_shorter_than_the_exam_is_refused(world):
    other = Classroom.objects.create(school=world.school, name="10B")
    other.teachers.add(world.tara)
    client = client_for(world.tara)
    times = {"classroom": other.pk, "opens_at": "2030-05-01T09:00", "closes_at": "2030-05-01T09:20"}
    page = client.post(f"/exams/{world.exam.pk}/set/", times)
    assert "shorter than the 30 minutes" in page.text
    client.post(f"/exams/{world.exam.pk}/set/", {**times, "closes_at": "2030-05-01T10:00"})
    made = Assignment.objects.get(classroom=other)
    # Typed on the school's clock in Karachi, five hours ahead of UTC.
    assert made.opens_at.isoformat() == "2030-05-01T04:00:00+00:00"


def test_one_attempt_even_when_two_classes_share_the_exam(world):
    second = Classroom.objects.create(school=world.school, name="10B")
    second.students.add(world.ann)
    other = Assignment.objects.create(
        exam=world.exam, classroom=second, opens_at=world.assignment.opens_at, closes_at=world.assignment.closes_at
    )
    start(world)
    with pytest.raises(services.Refused, match="another class"):
        services.start(other, world.ann)
