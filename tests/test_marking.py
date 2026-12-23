"""What teachers do afterwards: mark, correct, release, read and export."""

import csv
import io
from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.exceptions import ValidationError

from people.models import Classroom
from sittings import services, stats
from sittings.export import safe_cell
from sittings.models import Assignment

from .conftest import client_for, item, right_value, wrong_value


def sit(world, student, answers=None):
    """Sit the whole exam. ``answers`` maps a kind to a value; "right" and "wrong" pick one."""
    sitting = services.start(world.assignment, student)
    items = []
    for kind, value in (answers or {}).items():
        question = world.questions[kind]
        value = {"right": right_value, "wrong": wrong_value}.get(value, lambda _, v=value: v)(question)
        items.append(item(question, value))
    services.save_answers(sitting.pk, items)
    return services.submit(sitting.pk)


ALL_RIGHT = dict.fromkeys(["single", "multi", "numeric", "short", "written"], "right")


def answer_to(sitting, world, kind):
    return sitting.answers.get(question=world.questions[kind])


def test_automatic_marks_wait_for_the_written_answer(world):
    sitting = sit(world, world.ann, ALL_RIGHT)
    assert (sitting.score, sitting.max_score, sitting.to_mark) == (6, 10, 1)


def test_a_blank_paper_scores_nothing_and_needs_no_marking(world):
    sitting = sit(world, world.ann)
    assert (sitting.score, sitting.to_mark, sitting.answers.count()) == (0, 0, 5)


def test_a_total_never_goes_below_zero(world):
    world.exam.penalty_percent = 100
    world.exam.save()
    sitting = sit(world, world.ann, {"single": "wrong"})
    assert answer_to(sitting, world, "single").marks == -1
    assert sitting.score == 0


def test_marking_a_question_for_the_class(world):
    first = sit(world, world.ann, {"short": "Respiration", "written": "Ann's essay"})
    second = sit(world, world.ben, {"short": " respiration. "})
    third = sit(world, world.cat, {"short": "photosinthesis"})
    client = client_for(world.tara)
    url = f"/set/{world.assignment.pk}/marking/{world.questions['short'].pk}/"
    page = client.get(url)
    groups = page.context["groups"]
    assert [group["size"] for group in groups] == [2, 1]
    assert "2 students wrote this" in page.text
    assert not {"Ann", "Ben", "Cat"} & set(page.text.replace("<", " ").replace(">", " ").split())

    data = {}
    for group, marks in zip(groups, ["0", "1"], strict=True):
        pk = group["first"].pk
        data |= {f"marks_{pk}": marks, f"group_{pk}": group["ids"], f"feedback_{pk}": "See page 12"}
    assert client.post(url, data)["Location"] == f"/set/{world.assignment.pk}/marking/"
    scores = []
    for sitting in (first, second, third):
        sitting.refresh_from_db()
        scores.append((sitting.score, sitting.to_mark))
        assert answer_to(sitting, world, "short").feedback == "See page 12"
    assert scores == [(0, 1), (0, 0), (1, 0)]


def test_an_answer_that_joined_the_group_after_the_page_loaded_is_left_for_later(world):
    first = sit(world, world.ann, {"short": "respiration"})
    client = client_for(world.tara)
    url = f"/set/{world.assignment.pk}/marking/{world.questions['short'].pk}/"
    [group] = client.get(url).context["groups"]
    second = sit(world, world.ben, {"short": "respiration"})
    pk = group["first"].pk
    client.post(url, {f"marks_{pk}": "0", f"group_{pk}": group["ids"]})
    first.refresh_from_db()
    second.refresh_from_db()
    assert (first.to_mark, second.to_mark) == (0, 1)


def test_impossible_marks_are_refused_with_a_reason(world):
    sitting = sit(world, world.ann, {"written": "essay"})
    answer = answer_to(sitting, world, "written")
    for marks in (Decimal("4.25"), Decimal("-1")):
        with pytest.raises(services.Refused, match="from 0 to 4"):
            services.give_marks(answer, marks, world.tara)
    url = f"/set/{world.assignment.pk}/marking/{world.questions['written'].pk}/"
    page = client_for(world.tara).post(url, {f"marks_{answer.pk}": "9", f"group_{answer.pk}": str(answer.pk)})
    assert page.status_code == 422
    assert "Marks for this question go from 0 to 4." in page.text


def test_nobody_can_be_marked_while_still_sitting(world):
    sitting = services.start(world.assignment, world.ann)
    services.save_answers(sitting.pk, [item(world.questions["written"], "so far")])
    with pytest.raises(services.Refused, match="still sitting"):
        services.give_marks(answer_to(sitting, world, "written"), 1, world.tara)


def test_changed_marks_leave_a_trace(world):
    sitting = sit(world, world.ann, {"written": "essay"})
    services.give_marks(answer_to(sitting, world, "written"), Decimal("2.5"), world.tara)
    services.give_marks(answer_to(sitting, world, "written"), 3, world.admin)
    trace = [(event.text, str(event.actor)) for event in sitting.events.all()][-2:]
    assert trace == [("Question 5: unmarked → 2.5", "Tara"), ("Question 5: 2.5 → 3", "Admin")]


# --- Correcting a key ----------------------------------------------------------------------------


def swap_key(question):
    """Make the second option right in place of the first."""
    return {"options": [{**o, "correct": index == 1} for index, o in enumerate(question.spec["options"])]}


def test_correcting_a_key_marks_everyone_again(world):
    lucky, unlucky = sit(world, world.ann, {"single": "right"}), sit(world, world.ben, {"single": "wrong"})
    changed = services.correct_key(world.questions["single"], swap_key(world.questions["single"]), False, world.tara)
    lucky.refresh_from_db()
    unlucky.refresh_from_db()
    assert (changed, lucky.score, unlucky.score) == (2, 0, 1)
    world.bank_questions[0].refresh_from_db()
    assert world.bank_questions[0].spec["options"][1]["correct"], "the bank's copy had the same slip"


def test_marks_given_by_hand_outlive_a_new_key(world):
    sitting = sit(world, world.ann, {"short": "respiration"})
    services.give_marks(answer_to(sitting, world, "short"), Decimal("0.5"), world.tara)
    spec = {"accepted": ["photosynthesis", "respiration"], "case_sensitive": False}
    assert services.correct_key(world.questions["short"], spec, False, world.tara) == 0
    assert answer_to(sitting, world, "short").marks == Decimal("0.5")


def test_accepting_another_answer_clears_it_from_the_marking(world):
    sitting = sit(world, world.ann, {"short": "respiration"})
    spec = {"accepted": ["photosynthesis", "respiration"]}
    services.correct_key(world.questions["short"], spec, False, world.tara)
    sitting.refresh_from_db()
    assert (sitting.score, sitting.to_mark) == (1, 0)


def test_leaving_a_question_out(world):
    sitting = sit(world, world.ann)
    services.correct_key(world.questions["numeric"], world.questions["numeric"].spec, True, world.tara)
    sitting.refresh_from_db()
    assert (sitting.score, sitting.max_score) == (2, 10)


def test_a_key_correction_cannot_rewrite_the_options(world):
    spec = {
        "options": [{**option, "text": option["text"] + "!"} for option in world.questions["single"].spec["options"]]
    }
    with pytest.raises(ValidationError, match="not the options themselves"):
        services.correct_key(world.questions["single"], spec, False, world.tara)


def test_the_key_page(world):
    sitting = sit(world, world.ann, {"single": "wrong"})
    question = world.questions["single"]
    chosen = answer_to(sitting, world, "single").value
    client = client_for(world.tara)
    url = f"/exams/{world.exam.pk}/questions/{question.pk}/key/"
    page = client.post(url, {"correct": chosen}, follow=True)
    assert "1 total changed" in page.text
    numeric = f"/exams/{world.exam.pk}/questions/{world.questions['numeric'].pk}/key/"
    assert "has to be a number" in client.post(numeric, {"answer": "ten"}).text
    client.post(numeric, {"answer": "13", "tolerance": "1"})
    world.questions["numeric"].refresh_from_db()
    assert world.questions["numeric"].spec == {"answer": "13", "tolerance": "1", "unit": "cm"}


# --- The paper stays fixed -----------------------------------------------------------------------


def test_a_started_paper_cannot_change(world):
    client = client_for(world.tara)
    services.start(world.assignment, world.ann)
    question = world.questions["single"]
    before = list(world.exam.questions.values_list("pk", "marks", "position"))
    for action in ({"action": "remove"}, {"action": "down"}, {"action": "marks", "marks": "9"}):
        page = client.post(f"/exams/{world.exam.pk}/questions/{question.pk}/", action, follow=True)
        assert "already started" in page.text
    client.post(f"/exams/{world.exam.pk}/questions/", {"question": [world.bank_questions[0].pk]})
    client.post(f"/exams/{world.exam.pk}/edit/", {"title": "New", "duration_minutes": 5, "penalty_percent": 0})
    client.post(f"/exams/{world.exam.pk}/delete/")
    client.post(f"/set/{world.assignment.pk}/delete/")
    world.exam.refresh_from_db()
    assert (world.exam.title, world.exam.duration_minutes) == ("Unit test", 30)
    assert list(world.exam.questions.values_list("pk", "marks", "position")) == before


def test_editing_the_bank_does_not_touch_the_paper(world):
    question = world.bank_questions[0]
    question.text = "Rewritten"
    question.save()
    world.questions["single"].refresh_from_db()
    assert world.questions["single"].text == "A single question"
    question.delete()
    world.questions["single"].refresh_from_db()
    assert world.questions["single"].source is None


def test_each_student_keeps_their_own_order(world):
    world.exam.shuffle_questions = True
    world.exam.save()
    papers = set()
    for student in (world.ann, world.ben, world.cat):
        sitting = services.start(world.assignment, student)
        paper = services.paper_for(sitting)
        assert paper == services.paper_for(sitting)
        assert {question["id"] for question in paper} == {question.pk for question in world.questions.values()}
        papers.add(tuple(question["id"] for question in paper))
    sitting.seed += 1
    papers.add(tuple(question["id"] for question in services.paper_for(sitting)))
    assert len(papers) > 1


# --- Releasing -----------------------------------------------------------------------------------


def test_results_wait_until_the_class_has_closed_and_everything_is_marked(world):
    sitting = sit(world, world.ann, {"written": "essay"})
    services.start(world.assignment, world.ben)
    assert "can still sit" in services.release_problem(world.assignment, "total")
    world.clock.forward(hours=3)
    assert "need marking" in services.release_problem(world.assignment, "total")
    services.give_marks(answer_to(sitting, world, "written"), 4, world.tara)
    assert services.release_problem(world.assignment, "total") is None
    assert not world.assignment.sittings.filter(submitted_at=None).exists()


def test_a_student_with_extra_time_holds_the_results_back(world):
    sit(world, world.ann)
    services.add_time(world.assignment, world.cat, 30, world.tara)
    world.clock.time = world.assignment.closes_at + timedelta(minutes=10)
    assert "can still sit" in services.release_problem(world.assignment, "total")
    world.clock.forward(minutes=20)
    assert services.release_problem(world.assignment, "total") is None


def test_answers_wait_for_every_class_that_shares_the_exam(world):
    other = Classroom.objects.create(school=world.school, name="10B")
    Assignment.objects.create(
        exam=world.exam,
        classroom=other,
        opens_at=world.clock.time + timedelta(days=1),
        closes_at=world.clock.time + timedelta(days=1, hours=1),
    )
    sit(world, world.ann)
    world.clock.forward(hours=3)
    page = client_for(world.tara).post(f"/set/{world.assignment.pk}/release/", {"level": "full"}, follow=True)
    assert "10B still has to finish the same exam" in page.text
    assert services.release(world.assignment, "total").release_level == "total"
    world.clock.forward(days=2)
    assert services.release(world.assignment, "full").shows_answers
    # Asking for less afterwards doesn't take the answers back.
    assert services.release(world.assignment, "total").shows_answers


def test_no_more_time_once_results_are_out(world):
    sit(world, world.ann)
    world.clock.forward(hours=3)
    services.release(world.assignment, "total")
    with pytest.raises(services.Refused, match="Results are out"):
        services.add_time(world.assignment, world.ann, 5, world.tara)


# --- Figures and files ---------------------------------------------------------------------------


def test_correlation():
    assert stats.correlation([1, 2, 3], [2, 4, 6]) == pytest.approx(1)
    assert stats.correlation([1, 2, 3], [3, 2, 1]) == pytest.approx(-1)
    assert stats.correlation([1, 1, 1], [1, 2, 3]) is None
    assert stats.correlation([1], [1]) is None


def test_class_figures(world):
    sit(world, world.ann, {k: v for k, v in ALL_RIGHT.items() if k != "written"})
    sit(world, world.ben, {"single": "wrong"})
    figures = stats.for_assignment(world.assignment)
    assert (figures.sat, figures.mean, figures.highest, figures.lowest) == (2, 30, 60, 0)
    assert figures.bands == [1, 0, 0, 0, 0, 0, 1, 0, 0, 0]
    first, numeric = figures.questions[0], figures.questions[2]
    assert (first.facility, first.blank, [option["count"] for option in first.options]) == (0.5, 0, [1, 1, 0])
    assert (numeric.answered, numeric.blank) == (1, 1)
    assert first.discrimination is None, "two students are too few to say"


def test_a_wrong_key_shows_up_in_the_figures(world):
    from .conftest import make_user

    students = [make_user(world.school, f"s{number}") for number in range(12)]
    world.classroom.students.add(*students)
    for number, student in enumerate(students):
        strong = number < 6
        grade = "right" if strong else "wrong"
        sit(world, student, {"single": "wrong" if strong else "right", "multi": grade, "numeric": grade})
    figures = stats.for_assignment(world.assignment)
    assert figures.questions[0].discrimination == pytest.approx(-1)
    assert "chose “wrong one”, which the key calls wrong. Check the key." in figures.questions[0].note
    assert [question.key_looks_wrong for question in figures.questions] == [True, False, False, False, False]
    page = client_for(world.tara).get(f"/set/{world.assignment.pk}/statistics/").text
    assert "Most of the strongest students chose “wrong one”" in page
    assert f"/questions/{world.questions['single'].pk}/key/" in page


def test_a_small_dip_below_zero_is_not_called_a_wrong_key(world):
    question = world.questions["numeric"]
    common = {"question": question, "number": 1, "answered": 20, "blank": 0, "facility": 0.5}
    assert not stats.QuestionStats(**common, discrimination=-0.3, papers=20).key_looks_wrong
    clear = stats.QuestionStats(**common, discrimination=-0.6, papers=20)
    assert "did worse here" in clear.note
    question.voided = True
    assert not clear.key_looks_wrong


def test_results_file(world):
    world.ben.full_name = '=HYPERLINK("http://example.com")'
    world.ben.save()
    sit(world, world.ann, {"single": "right", "written": "essay"})
    sit(world, world.ben)
    response = client_for(world.tara).get(f"/set/{world.assignment.pk}/results.csv")
    assert response["Content-Disposition"] == 'attachment; filename="unit-test-10a.csv"'
    rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))
    by_username = {row["Username"]: row for row in rows}
    assert by_username["ann"]["Status"] == "1 to mark"
    assert (by_username["ann"]["Mark"], by_username["ann"]["Q1 (1)"], by_username["ann"]["Q5 (4)"]) == (
        "1.00",
        "1.00",
        "",
    )
    assert by_username["ben"]["Name"].startswith("'=")
    assert by_username["cat"]["Status"] == "Did not sit"


@pytest.mark.parametrize("text", ["=1+1", "+1", "-1", "@x", "\tx", "\rx"])
def test_cells_that_look_like_formulas_are_defused(text):
    assert safe_cell(text) == "'" + text
    assert safe_cell("Ann") == "Ann"
