"""Who can open what. Every address in the app has to be listed here, or the first test fails."""

import json
import uuid

import pytest
from django.test import Client
from django.urls import get_resolver, reverse

from papers.models import QuestionBank
from papers.services import duplicate_exam
from people.models import Classroom
from sittings import services
from sittings.models import Answer, Sitting

from .conftest import client_for, make_question, right_value, save_one

PUBLIC = {"healthz", "login"}
ANYONE_SIGNED_IN = {"home", "logout", "password_change"}
ADMIN = {"staff", "staff_action"}
STUDENT = {"student_home", "ready", "sitting", "save", "time_left", "submit"}
TEACHER = {
    "assign", "assignment", "assignment_delete", "assignment_edit", "add_time", "bank_detail", "bank_edit",
    "bank_import", "bank_list", "bank_new", "class_detail", "class_edit", "class_list", "class_new",
    "class_remove_student", "correct_key", "exam_delete", "exam_detail", "exam_duplicate", "exam_edit", "exam_list",
    "exam_new", "exam_pick", "exam_preview", "import_template", "mark_question", "marking", "paper_question",
    "question_delete", "question_edit", "question_new", "release", "results_csv", "roster", "script", "script_mark",
    "statistics", "student_reset_password", "teacher_home",
}  # fmt: skip
# Teacher pages with nothing in the address, so there is no record that could belong to someone else.
NO_RECORD = {
    "bank_list",
    "bank_new",
    "class_list",
    "class_new",
    "exam_list",
    "exam_new",
    "import_template",
    "teacher_home",
}


def all_patterns():
    found = {}

    def walk(patterns):
        for pattern in patterns:
            if hasattr(pattern, "url_patterns"):
                walk(pattern.url_patterns)
            else:
                found[pattern.name] = pattern

    walk(get_resolver().url_patterns)
    return found


def test_every_address_is_accounted_for():
    assert set(all_patterns()) == PUBLIC | ANYONE_SIGNED_IN | ADMIN | STUDENT | TEACHER


@pytest.fixture
def records(world):
    """An address for every page, made from real records that belong to Tara and her class."""
    sitting = services.start(world.assignment, world.ann)
    services.submit(sitting.pk)
    question = world.questions["written"]
    world.sitting = sitting
    kwargs = {
        "bank_pk": world.bank.pk,
        "exam_pk": world.exam.pk,
        "sitting_id": sitting.pk,
        "answer_pk": Answer.objects.get(sitting=sitting, question=question).pk,
        "student_pk": world.ann.pk,
    }

    def address(name):
        prefix = name.split("_")[0]
        owner = {"class": world.classroom, "student": world.classroom, "bank": world.bank, "exam": world.exam}
        pk = owner.get(prefix, world.assignment).pk
        if name.startswith("question"):
            pk = world.bank_questions[0].pk
        elif name == "paper_question":
            pk = world.exam.pk
        elif name == "staff_action":
            pk = world.tara.pk
        values = {**kwargs, "pk": pk, "question_pk": question.pk}
        wanted = all_patterns()[name].pattern.converters
        return reverse(name, kwargs={key: values[key] for key in wanted})

    return address


def both(client, url):
    """The status of a GET and of a POST. 405 means the address doesn't take that method at all."""
    return {client.get(url).status_code, client.post(url, {}).status_code} - {405}


def test_signed_out_people_are_sent_to_sign_in(records):
    client = Client()
    for name in sorted(ADMIN | TEACHER | {"student_home", "ready", "sitting", "home", "password_change"}):
        response = client.get(records(name))
        assert response.status_code in {302, 405}, name
        if response.status_code == 302:
            assert response["Location"].startswith("/sign-in/"), name
    for name in ("save", "submit"):
        assert client.post(records(name)).status_code == 401


def test_students_cannot_open_or_post_to_any_staff_address(world, records):
    client = client_for(world.ann)
    for name in sorted(ADMIN | TEACHER):
        assert both(client, records(name)) == {404}, name


def test_teachers_cannot_reach_what_belongs_to_a_colleague(world, records):
    client = client_for(world.colleague)
    for name in sorted((TEACHER - NO_RECORD) | ADMIN | STUDENT):
        assert both(client, records(name)) == {404}, name


def test_another_school_cannot_reach_anything_even_as_admin(world, records):
    client = client_for(world.stranger)
    for name in sorted((TEACHER - NO_RECORD) | {"staff_action"} | STUDENT):
        assert both(client, records(name)) == {404}, name


def test_students_cannot_reach_each_others_sittings(world, records):
    client = client_for(world.ben)
    for name in ("sitting", "save", "time_left", "submit"):
        assert both(client, records(name)) == {404}, name


def test_the_owner_can_open_every_page(world, records):
    client = client_for(world.tara)
    for name in sorted(TEACHER):
        assert client.get(records(name)).status_code in {200, 405}, name


def test_the_schools_admin_can_open_every_page(world, records):
    client = client_for(world.admin)
    for name in sorted(TEACHER | ADMIN):
        assert client.get(records(name)).status_code in {200, 405}, name


def test_students_outside_the_class_see_and_start_nothing(world):
    client = client_for(world.outsider)
    url = f"/my-exams/{world.assignment.pk}/"
    assert both(client, url) == {404}
    assert "Unit test" not in client.get("/my-exams/").text
    with pytest.raises(services.Refused):
        services.start(world.assignment, world.outsider)
    assert not Sitting.objects.exists()


def test_a_student_taken_out_of_the_class_keeps_their_result(world):
    sitting = services.start(world.assignment, world.ann)
    services.submit(sitting.pk)
    client_for(world.tara).post(f"/classes/{world.classroom.pk}/students/{world.ann.pk}/remove/")
    assert client_for(world.ann).get(f"/sitting/{sitting.pk}/").status_code == 200
    assert "Ann" in client_for(world.tara).get(f"/set/{world.assignment.pk}/").text


# --- Mixing records from two places --------------------------------------------------------------


def test_a_class_teacher_may_mark_but_not_change_a_colleagues_paper(world):
    world.classroom.teachers.add(world.colleague)
    client = client_for(world.colleague)
    assert client.get(f"/set/{world.assignment.pk}/").status_code == 200
    assert client.get(f"/exams/{world.exam.pk}/").status_code == 404


def test_teachers_cannot_set_an_exam_for_a_class_they_do_not_teach(world):
    other = Classroom.objects.create(school=world.school, name="11C")
    times = {"opens_at": "2030-05-01T09:00", "closes_at": "2030-05-01T10:00"}
    client_for(world.tara).post(f"/exams/{world.exam.pk}/set/", {**times, "classroom": other.pk})
    assert not other.assignments.exists()


def test_questions_come_only_from_banks_the_teacher_may_use(world):
    private = QuestionBank.objects.create(school=world.school, owner=world.colleague, name="Private")
    shared = QuestionBank.objects.create(school=world.school, owner=world.colleague, name="Shared", shared=True)
    foreign = QuestionBank.objects.create(school=world.other_school, owner=world.stranger, name="F", shared=True)
    hidden, visible, abroad = (make_question(bank, text=bank.name) for bank in (private, shared, foreign))
    copy = duplicate_exam(world.exam, world.tara)
    client = client_for(world.tara)
    assert "Private" not in client.get(f"/exams/{copy.pk}/questions/").text
    client.post(f"/exams/{copy.pk}/questions/", {"question": [hidden.pk, visible.pk, abroad.pk]})
    assert set(copy.questions.values_list("text", flat=True)) & {"Private", "Shared", "F"} == {"Shared"}
    assert client.get(f"/banks/{shared.pk}/").status_code == 200
    assert client.get(f"/banks/{shared.pk}/edit/").status_code == 404


def test_extra_time_only_for_people_in_the_class(world):
    client = client_for(world.tara)
    url = f"/set/{world.assignment.pk}/time/"
    assert client.post(url, {"student": world.outsider.pk, "minutes": 5}).status_code == 404
    assert client.post(url, {"student": "x", "minutes": 5}).status_code == 404


def test_the_class_form_offers_no_teachers_from_elsewhere(world):
    client = client_for(world.admin)
    client.post(f"/classes/{world.classroom.pk}/edit/", {"name": "10A", "teachers": [world.stranger.pk]})
    assert list(world.classroom.teachers.all()) == [world.tara]


def test_guessing_an_address_gives_nothing_away(world):
    client = client_for(world.ann)
    assert client.get(f"/sitting/{uuid.uuid4()}/").status_code == 404
    assert client.get("/nothing-here/").status_code == 404


# --- Keys never reach a student early ------------------------------------------------------------

SECRETS = ["KEY-ACCEPTED", "KEY-GUIDE", "KEY-BECAUSE", "KEY-TOPIC", "81234.5", "0.0625"]


@pytest.fixture
def marked_paper(world):
    """Put a string in every part of a key that must not leak, so that a search can find it."""
    for question in world.questions.values():
        question.explanation, question.topic = "KEY-BECAUSE", "KEY-TOPIC"
        if question.kind == "numeric":
            question.spec.update(answer="81234.5", tolerance="0.0625")
        if question.kind == "short":
            question.spec["accepted"] = ["KEY-ACCEPTED"]
        if question.kind == "written":
            question.spec["guide"] = "KEY-GUIDE"
        question.save()
    return world


def everything_sent_to(client, world, sitting):
    pages = [
        client.get("/my-exams/"),
        client.get(f"/my-exams/{world.assignment.pk}/", follow=True),
        client.get(f"/sitting/{sitting.pk}/"),
        client.get(f"/sitting/{sitting.pk}/time/"),
    ]
    for question in world.questions.values():
        body = {"items": [{"question": question.pk, "value": None, "seq": 1, "base": 0, "writer": "w"}]}
        pages.append(client.post(f"/sitting/{sitting.pk}/save/", body, content_type="application/json"))
    return "\n".join(page.text + json.dumps(dict(page.headers)) for page in pages)


def assert_no_key(sent):
    for secret in SECRETS:
        assert secret not in sent
    for word in ['"correct"', "tolerance", "accepted", "verdict"]:
        assert word not in sent


def test_the_key_never_reaches_a_student_before_release(marked_paper):
    world, client = marked_paper, client_for(marked_paper.ann)
    sitting = services.start(world.assignment, world.ann)
    assert_no_key(everything_sent_to(client, world, sitting))
    services.submit(sitting.pk)
    assert_no_key(everything_sent_to(client, world, sitting))
    world.clock.forward(hours=3)
    services.release(world.assignment, "total")
    sent = everything_sent_to(client, world, sitting)
    assert_no_key(sent)
    assert "/ 10" in client.get(f"/sitting/{sitting.pk}/").text.replace("<small>", "")


def test_the_right_option_looks_like_the_others_in_the_page(marked_paper):
    world = marked_paper
    sitting = services.start(world.assignment, world.ann)
    page = client_for(world.ann).get(f"/sitting/{sitting.pk}/").text
    spec = world.questions["single"].spec["options"]
    shapes = set()
    for option in spec:
        start = page.index(f'value="{option["id"]}"')
        end = page.index("</label>", start)
        html = page[start:end].replace(option["id"], "").replace(option["text"], "")
        for letter in "ABC":
            html = html.replace(f'aria-hidden="true">{letter}<', ">?<")
        shapes.add(html)
    assert len(shapes) == 1


def test_students_get_the_key_once_everything_is_released(marked_paper):
    world, client = marked_paper, client_for(marked_paper.ann)
    sitting = services.start(world.assignment, world.ann)
    save_one(sitting, world.questions["single"], right_value(world.questions["single"]))
    world.clock.forward(hours=3)
    services.close_expired()
    services.release(world.assignment, "full")
    page = client.get(f"/sitting/{sitting.pk}/").text
    assert "KEY-ACCEPTED" in page and "KEY-BECAUSE" in page and "81234.5 ± 0.0625 cm" in page
    # The marking guide is a note between teachers.
    assert "KEY-GUIDE" not in page


def test_exam_pages_are_not_left_in_the_browsers_cache(world):
    sitting = services.start(world.assignment, world.ann)
    client = client_for(world.ann)
    assert "no-store" in client.get(f"/sitting/{sitting.pk}/")["Cache-Control"]


def test_pages_forbid_scripts_from_anywhere_else(world):
    policy = client_for(world.ann).get("/my-exams/")["Content-Security-Policy"]
    assert "default-src 'none'" in policy
    assert "script-src 'self'" in policy
    assert "unsafe" not in policy
