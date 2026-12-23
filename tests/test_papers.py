"""Question banks, imports and building a paper."""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from papers.models import Exam, Question
from papers.services import COLUMNS, read_questions

from .conftest import client_for


def upload(world, text, client=None):
    file = SimpleUploadedFile("q.csv", text if isinstance(text, bytes) else text.encode())
    return (client or client_for(world.tara)).post(f"/banks/{world.bank.pk}/import/", {"file": file}, follow=True)


def test_the_example_file_imports_cleanly(world):
    client = client_for(world.tara)
    example = client.get("/banks/template.csv").content
    before = world.bank.questions.count()
    assert "Added 5 questions" in upload(world, example, client).text
    added = list(world.bank.questions.order_by("pk"))[before:]
    assert [question.kind for question in added] == ["single", "multi", "numeric", "short", "written"]
    assert [question.key for question in added[:4]] == ["Carbon dioxide", "2; 11", "75 km/h", "Ankara"]


def test_one_bad_line_stops_the_whole_file_and_is_named(world):
    before = world.bank.questions.count()
    page = upload(
        world,
        "kind,question,option_a,option_b,correct,marks\n"
        "single,Fine,a,b,A,1\n"
        "single,No such option,a,b,D,1\n"
        "riddle,What am I,,,x,1\n"
        "numeric,Not a number,,,ten,1\n"
        "single,,a,b,A,1\n"
        "single,Too many marks,a,b,A,1000\n",
    )
    assert page.status_code == 422
    for line, reason in [(3, "option D"), (4, "kind has to be"), (5, "has to be a number"), (6, "blank"), (7, "100")]:
        assert f"<li>Line {line}: " in page.text
        assert reason in page.text
    assert world.bank.questions.count() == before


@pytest.mark.parametrize(
    ("data", "problem"),
    [
        (b"", "no column called correct, kind, question"),
        (b"kind,question,correct\n", "no questions in it"),
        (b"kind,question,correct\nshort,\xff\xfe,x\n", "UTF-8"),
        (b"kind,question,correct\n" + b"short,Q,A\n" * 501, "more than 500"),
        (b"kind,question,correct\nshort,Q,A,extra,cells\n", None),
        (b"kind,question,correct\nshort\n", "Line 2"),
    ],
)
def test_odd_files(world, data, problem):
    questions, problems = read_questions(data, world.bank)
    if problem is None:
        assert (len(questions), problems) == (1, [])
    else:
        assert not questions
        assert problem in problems[0]


def test_every_template_column_is_understood():
    assert {"kind", "question", "correct", "tolerance", "unit", "option_f"} <= set(COLUMNS)


def question_data(**more):
    return {"kind": "single", "text": "2 + 2?", "marks": "1", "option_0": "3", "option_1": "4", "correct": "1", **more}


def test_writing_and_editing_a_question(world):
    client = client_for(world.tara)
    url = f"/banks/{world.bank.pk}/questions/new/"
    assert client.get(url).text.count(" checked") == 1, "one kind is chosen to begin with"
    client.post(url, question_data())
    question = Question.objects.get(text="2 + 2?")
    ids = [option["id"] for option in question.spec["options"]]
    edit = f"/banks/{world.bank.pk}/questions/{question.pk}/"
    assert 'value="4"' in client.get(edit).text
    client.post(edit, question_data(option_1="four", option_id_0=ids[0], option_id_1=ids[1]))
    question.refresh_from_db()
    assert question.spec["options"][1] == {"id": ids[1], "text": "four", "correct": True}


def test_a_mistake_in_the_form_keeps_what_was_typed(world):
    client = client_for(world.tara)
    page = client.post(f"/banks/{world.bank.pk}/questions/new/", question_data(correct=[]))
    assert "exactly one option" in page.text
    assert 'value="4"' in page.text
    assert not Question.objects.filter(text="2 + 2?").exists()


def test_text_from_teachers_is_shown_as_text(world):
    client = client_for(world.tara)
    client.post(f"/banks/{world.bank.pk}/questions/new/", question_data(text="<script>alert(1)</script>"))
    page = client.get(f"/banks/{world.bank.pk}/").text
    assert "<script>alert(1)" not in page
    assert "&lt;script&gt;alert(1)" in page


def test_building_a_paper(world):
    client = client_for(world.tara)
    client.post("/exams/new/", {"title": "Built", "duration_minutes": 20, "penalty_percent": 0})
    exam = Exam.objects.get(title="Built")
    assert "Add questions" in client.get(f"/exams/{exam.pk}/set/", follow=True).text
    client.post(f"/exams/{exam.pk}/questions/", {"question": [q.pk for q in world.bank_questions[:3]]})
    first, second, third = exam.questions.all()
    client.post(f"/exams/{exam.pk}/questions/{third.pk}/", {"action": "up"})
    client.post(f"/exams/{exam.pk}/questions/{first.pk}/", {"action": "up"})
    client.post(f"/exams/{exam.pk}/questions/{second.pk}/", {"action": "remove"})
    client.post(f"/exams/{exam.pk}/questions/{first.pk}/", {"action": "marks", "marks": "2.5"})
    client.post(f"/exams/{exam.pk}/questions/{first.pk}/", {"action": "marks", "marks": "0"})
    assert list(exam.questions.values_list("pk", flat=True)) == [first.pk, third.pk]
    assert exam.total_marks == 4.5


def test_a_copy_leaves_the_original_alone(world):
    page = client_for(world.tara).post(f"/exams/{world.exam.pk}/duplicate/", follow=True)
    copy = Exam.objects.get(title="Unit test (copy)")
    assert copy.questions.count() == 5
    assert "new copy" in page.text
    copy.questions.all().delete()
    assert world.exam.questions.count() == 5


def test_an_exam_set_for_a_class_is_not_deleted_by_accident(world):
    client = client_for(world.tara)
    assert "Take it back" in client.post(f"/exams/{world.exam.pk}/delete/", follow=True).text
    client.post(f"/set/{world.assignment.pk}/delete/")
    client.post(f"/exams/{world.exam.pk}/delete/")
    assert not Exam.objects.filter(pk=world.exam.pk).exists()


def test_the_preview_is_what_a_student_gets(world):
    page = client_for(world.tara).get(f"/exams/{world.exam.pk}/preview/")
    assert all("spec" not in question for question in page.context["questions"])
    assert "checked" not in page.text
