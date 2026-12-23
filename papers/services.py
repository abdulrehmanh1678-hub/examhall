"""Changes to a paper. Each one locks the exam and checks that nobody has started it."""

import csv
import io

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max

from .models import Exam, PaperQuestion, Question
from .questions import CHOICE_KINDS, Kind, clean_spec


class PaperLocked(Exception):
    pass


def _open_for_editing(exam_id):
    # services.start() in sittings locks this row too, so an edit and a student pressing Start can't
    # overlap: whichever comes second sees what the first did.
    exam = Exam.objects.select_for_update().get(pk=exam_id)
    if exam.is_locked:
        raise PaperLocked("A student has already started this exam, so its questions can't change.")
    return exam


@transaction.atomic
def save_exam(form):
    if form.instance.pk:
        _open_for_editing(form.instance.pk)
    return form.save()


@transaction.atomic
def add_questions(exam, questions):
    exam = _open_for_editing(exam.pk)
    position = exam.questions.aggregate(last=Max("position"))["last"] or 0
    copies = []
    for question in questions:
        position += 1
        copied = {field: getattr(question, field) for field in Question.COPIED}
        copies.append(PaperQuestion(exam=exam, source=question, position=position, **copied))
    return PaperQuestion.objects.bulk_create(copies)


@transaction.atomic
def remove_question(question):
    _open_for_editing(question.exam_id)
    question.delete()


@transaction.atomic
def set_marks_available(question, marks):
    _open_for_editing(question.exam_id)
    question.marks = marks
    question.save(update_fields=["marks"])


@transaction.atomic
def move_question(question, step):
    exam = _open_for_editing(question.exam_id)
    order = list(exam.questions.all())
    here = next(index for index, item in enumerate(order) if item.pk == question.pk)
    there = here + step
    if 0 <= there < len(order):
        order[here], order[there] = order[there], order[here]
    for position, item in enumerate(order, start=1):
        item.position = position
    PaperQuestion.objects.bulk_update(order, ["position"])


@transaction.atomic
def duplicate_exam(exam, owner):
    copy = Exam.objects.create(
        school_id=exam.school_id,
        owner=owner,
        title=f"{exam.title[:150]} (copy)",
        instructions=exam.instructions,
        duration_minutes=exam.duration_minutes,
        shuffle_questions=exam.shuffle_questions,
        shuffle_options=exam.shuffle_options,
        penalty_percent=exam.penalty_percent,
    )
    PaperQuestion.objects.bulk_create(
        PaperQuestion(
            exam=copy,
            source_id=question.source_id,
            position=question.position,
            **{field: getattr(question, field) for field in Question.COPIED},
        )
        for question in exam.questions.filter(voided=False)
    )
    return copy


# --- Question import ----------------------------------------------------------------------------

LETTERS = "abcdefgh"
COLUMNS = [
    "kind",
    "question",
    "marks",
    *[f"option_{letter}" for letter in LETTERS[:6]],
    "correct",
    "tolerance",
    "unit",
    "explanation",
    "topic",
]
MAX_ROWS = 500


def _spec_from_row(kind, row):
    correct = row.get("correct", "")
    if kind in CHOICE_KINDS:
        letters = {part.strip().lower() for part in correct.replace(";", ",").split(",") if part.strip()}
        options = [{"text": row.get(f"option_{letter}", ""), "correct": letter in letters} for letter in LETTERS]
        unknown = [letter for letter in sorted(letters) if letter not in LETTERS or not row.get(f"option_{letter}")]
        if unknown:
            raise ValidationError(f"correct names option {unknown[0].upper()}, which isn't in the row.")
        return {"options": options}
    if kind == Kind.NUMERIC:
        return {"answer": correct, "tolerance": row.get("tolerance", ""), "unit": row.get("unit", "")}
    if kind == Kind.SHORT:
        return {"accepted": correct.split("|")}
    return {"guide": correct}


def read_questions(data, bank):
    """Read a CSV file into unsaved questions. Returns (questions, problems); any problem means save none."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return [], ["The file isn't UTF-8 text. In Excel, save it as “CSV UTF-8”."]
    rows = csv.DictReader(io.StringIO(text, newline=""))
    questions, problems = [], []
    try:
        headings = [(name or "").strip().lower() for name in rows.fieldnames or []]
        missing = {"kind", "question", "correct"} - set(headings)
        if missing:
            return [], [f"The first line has no column called {', '.join(sorted(missing))}."]
        rows.fieldnames = headings
        for row in rows:
            cells = {
                name: (value or "").strip()
                for name, value in row.items()
                if isinstance(name, str) and not isinstance(value, list)
            }
            if not any(cells.values()):
                continue
            if len(questions) + len(problems) >= MAX_ROWS:
                return [], [f"The file has more than {MAX_ROWS} questions. Split it into smaller files."]
            kind = cells["kind"].lower()
            try:
                if kind not in Kind.values:
                    raise ValidationError(f"kind has to be one of {', '.join(Kind.values)}.")
                question = Question(
                    bank=bank,
                    kind=kind,
                    text=cells["question"],
                    marks=cells.get("marks") or 1,
                    spec=clean_spec(kind, _spec_from_row(kind, cells)),
                    explanation=cells.get("explanation", ""),
                    topic=cells.get("topic", ""),
                )
                question.full_clean(exclude=["bank"])
                questions.append(question)
            except ValidationError as error:
                problems.append(f"Line {rows.line_num}: {' '.join(error.messages)}")
    except csv.Error as error:
        return [], [f"The file can't be read as CSV: {error}."]
    if not questions and not problems:
        problems = ["The file has no questions in it."]
    return ([], problems) if problems else (questions, [])
