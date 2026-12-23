"""Everything that changes a sitting.

Two rules hold throughout. Time comes from ``clock.now()`` on the server. And every change first takes
the sitting's row lock, so a save, a hand-in and a teacher adding time can't interleave.
"""

import random
import secrets
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Max

from papers.models import Exam, QuestionBank
from papers.questions import CHOICE_KINDS, Kind, Verdict, clean_spec, clean_value, mark, normalise_text, student_view

from . import clock
from .models import Answer, Assignment, Event, ExtraTime, Sitting


class Refused(Exception):
    """The request made sense but isn't allowed. The message is written for the person who asked."""


def _log(sitting, text, actor=None):
    Event.objects.create(sitting=sitting, at=clock.now(), actor=actor, text=text)


def _locked(sitting_id):
    # "of self" so that saving an answer doesn't also lock the exam the whole class shares.
    return Sitting.objects.select_for_update(of=("self",)).select_related("exam", "assignment").get(pk=sitting_id)


# --- Starting -----------------------------------------------------------------------------------


def extra_minutes(assignment, student):
    row = assignment.extra_times.filter(student=student).first()
    return row.minutes if row else 0


def start_window_end(assignment, student):
    return assignment.closes_at + timedelta(minutes=extra_minutes(assignment, student))


def deadline_for(assignment, started_at, extra):
    """Full time from the start, but never past closing. Extra time moves both."""
    own_time = started_at + timedelta(minutes=assignment.exam.duration_minutes)
    return min(own_time, assignment.closes_at) + timedelta(minutes=extra)


@transaction.atomic
def start(assignment, student):
    """Start a sitting, or hand back the one already started. Pressing Start twice changes nothing."""
    existing = Sitting.objects.filter(exam_id=assignment.exam_id, student=student).first()
    if existing is None:
        if not Assignment.objects.for_student(student).filter(pk=assignment.pk).exists():
            raise Refused("This exam isn't set for a class you're in.")
        # Read again under a lock: a teacher may be changing the times, or the paper, right now.
        # The foreign key alone isn't enough, because Django has it checked only at commit.
        assignment = (
            Assignment.objects.select_for_update(of=("self", "exam")).select_related("exam").get(pk=assignment.pk)
        )
        now = clock.now()
        if now < assignment.opens_at:
            raise Refused("This exam hasn't opened yet.")
        if now >= start_window_end(assignment, student):
            raise Refused("This exam has closed.")
        try:
            with transaction.atomic():
                sitting = Sitting.objects.create(
                    assignment=assignment,
                    exam=assignment.exam,
                    student=student,
                    seed=secrets.randbelow(2**31),
                    started_at=now,
                    deadline=deadline_for(assignment, now, extra_minutes(assignment, student)),
                    last_seen_at=now,
                )
        except IntegrityError:  # the same student pressed Start twice at once
            existing = Sitting.objects.get(exam_id=assignment.exam_id, student=student)
        else:
            if not sitting.exam.questions.exists():
                raise Refused("This exam has no questions yet. Tell your teacher.")
            _log(sitting, "Started", student)
            return sitting
    if existing.assignment_id != assignment.pk:
        raise Refused("You have already sat this exam with another class.")
    return existing


def paper_for(sitting):
    """The student's own copy of the paper: same questions and order every time they open it."""
    questions = list(sitting.exam.questions.all())
    if sitting.exam.shuffle_questions:
        random.Random(f"{sitting.seed}").shuffle(questions)
    paper = []
    for number, question in enumerate(questions, start=1):
        rng = random.Random(f"{sitting.seed}:{question.pk}") if sitting.exam.shuffle_options else None
        paper.append({**student_view(question, rng), "number": number})
    return paper


# --- Saving -------------------------------------------------------------------------------------


@transaction.atomic
def save_answers(sitting_id, items):
    """Save a batch of answers and report on each.

    ``saved``     stored (or already stored by an earlier try of the same save)
    ``stale``     a newer save from the same tab arrived first; nothing to do
    ``conflict``  another tab or device changed this answer since this one last saw it
    ``late``      time was up; kept aside for the teacher
    ``closed``    handed in, or results are out; not kept
    ``invalid``   not a possible answer to this question
    """
    sitting = _locked(sitting_id)
    now = clock.now()
    if sitting.is_open and now > sitting.cutoff:
        _finish(sitting, Sitting.EndedBy.CLOCK, sitting.deadline)
    if sitting.is_open:
        sitting.last_seen_at = now
        sitting.save(update_fields=["last_seen_at"])

    questions = {question.pk: question for question in sitting.exam.questions.all()}
    answers = {answer.question_id: answer for answer in sitting.answers.all()}
    results = {}
    for item in items:
        question = questions.get(item["question"])
        if question is None:
            results[item["question"]] = {"status": "invalid"}
            continue
        answer = answers.get(question.pk) or Answer(sitting=sitting, question=question)
        answers[question.pk] = answer
        try:
            value = clean_value(question, item["value"])
        except ValidationError:
            results[question.pk] = {"status": "invalid", "version": answer.version}
            continue
        if sitting.is_open:
            status = _save_one(sitting, answer, item, value, now)
        else:
            status = _save_late(sitting, answer, value, now)
        results[question.pk] = {"status": status, "version": answer.version}
        if status == "conflict":
            results[question.pk]["value"] = answer.value
    return sitting, results


def _save_one(sitting, answer, item, value, now):
    same_tab = answer.writer == item["writer"]
    if same_tab and item["seq"] <= answer.writer_seq:
        return "stale" if item["seq"] < answer.writer_seq else "saved"
    if not same_tab and item["base"] != answer.version:
        if value != answer.value:
            _log(sitting, "An answer was changed in two tabs or devices at once", sitting.student)
            return "conflict"
        return "saved"
    answer.value = value
    answer.version += 1
    answer.writer, answer.writer_seq = item["writer"], item["seq"]
    answer.saved_at = now
    # If the exam was opened again, this replaces whatever had arrived late before.
    answer.late_value = answer.late_at = None
    answer.save()
    return "saved"


def _save_late(sitting, answer, value, now):
    if sitting.ended_by != Sitting.EndedBy.CLOCK or sitting.assignment.released_at:
        return "closed"
    if value == answer.value:
        return "saved"
    if answer.late_at is None:
        _log(sitting, "An answer arrived after time was up", sitting.student)
    answer.late_value, answer.late_at = value, now
    answer.save()
    return "late"


# --- Finishing ----------------------------------------------------------------------------------


@transaction.atomic
def submit(sitting_id):
    """The student hands in. At or after the deadline it counts as the clock ending it, not them."""
    sitting = _locked(sitting_id)
    if sitting.is_open:
        now = clock.now()
        if now >= sitting.deadline:
            _finish(sitting, Sitting.EndedBy.CLOCK, sitting.deadline)
        else:
            _finish(sitting, Sitting.EndedBy.STUDENT, now)
    return sitting


@transaction.atomic
def close_if_expired(sitting_id):
    sitting = _locked(sitting_id)
    if sitting.is_open and clock.now() > sitting.cutoff:
        _finish(sitting, Sitting.EndedBy.CLOCK, sitting.deadline)
    return sitting


def close_expired(sittings=None):
    """Finish every sitting whose time is up, for students who never came back. Returns how many."""
    sittings = Sitting.objects.all() if sittings is None else sittings
    due = sittings.filter(submitted_at=None, deadline__lt=clock.now()).values_list("pk", flat=True)
    return sum(not close_if_expired(pk).is_open for pk in list(due))


def _finish(sitting, ended_by, at):
    sitting.submitted_at, sitting.ended_by = at, ended_by
    _log(
        sitting,
        "Handed in" if ended_by == Sitting.EndedBy.STUDENT else "Time ran out",
        sitting.student if ended_by == Sitting.EndedBy.STUDENT else None,
    )
    answers = {answer.question_id: answer for answer in sitting.answers.all()}
    missing = [
        Answer(sitting=sitting, question=question)
        for question in sitting.exam.questions.all()
        if question.pk not in answers
    ]
    Answer.objects.bulk_create(missing)
    _mark_automatically(sitting)


def _mark_automatically(sitting):
    """Mark everything a teacher hasn't marked by hand, then add up."""
    answers = list(sitting.answers.select_related("question"))
    changed = []
    for answer in answers:
        if answer.marked_by_id is None:
            result = mark(answer.question, answer.value, sitting.exam.penalty_percent)
            answer.verdict, answer.marks = result.verdict, result.marks
            changed.append(answer)
    Answer.objects.bulk_update(changed, ["verdict", "marks"])
    _add_up(sitting, answers)


def _add_up(sitting, answers=None):
    answers = list(sitting.answers.select_related("question")) if answers is None else answers
    given = [answer.marks for answer in answers if answer.marks is not None]
    sitting.to_mark = len(answers) - len(given)
    # Lost marks can cancel out gained ones but never take a paper below nothing.
    sitting.score = max(Decimal(0), sum(given, Decimal(0)))
    sitting.max_score = sum((answer.question.marks for answer in answers), Decimal(0))
    sitting.save()


# --- Teacher: time ------------------------------------------------------------------------------


@transaction.atomic
def add_time(assignment, student, minutes, actor):
    """Give one student more time: before they start, while they sit, or after it ended too soon."""
    assignment = Assignment.objects.select_for_update(of=("self",)).select_related("exam").get(pk=assignment.pk)
    if assignment.released_at:
        raise Refused("Results are out, so nobody can be given more time.")
    row, _ = ExtraTime.objects.get_or_create(assignment=assignment, student=student, defaults={"minutes": 0})
    row.minutes += minutes
    row.save(update_fields=["minutes"])

    found = Sitting.objects.filter(assignment=assignment, student=student).first()
    if found is None:
        return None
    sitting = close_if_expired(found.pk)
    if sitting.is_open:
        sitting.deadline += timedelta(minutes=minutes)
        sitting.save(update_fields=["deadline"])
        _log(sitting, f"Given {minutes} more minutes", actor)
        return sitting
    if sitting.answers.exclude(marked_by=None).exists():
        raise Refused(f"{student}'s answers are already being marked, so their exam can't be opened again.")
    sitting.deadline = clock.now() + timedelta(minutes=minutes)
    sitting.submitted_at, sitting.ended_by = None, ""
    sitting.score = sitting.max_score = None
    sitting.to_mark = 0
    sitting.save()
    sitting.answers.update(verdict="", marks=None)
    _log(sitting, f"Opened again for {minutes} minutes", actor)
    return sitting


@transaction.atomic
def reschedule(assignment, opens_at, closes_at):
    assignment = Assignment.objects.select_for_update(of=("self",)).select_related("exam").get(pk=assignment.pk)
    if assignment.sittings.exists():
        if opens_at != assignment.opens_at:
            raise Refused("A student has already started, so the opening time can't change.")
        if closes_at < assignment.closes_at:
            raise Refused("A student has already started, so closing can only move later.")
    if assignment.released_at:
        raise Refused("Results are out, so the times can't change.")
    assignment.opens_at, assignment.closes_at = opens_at, closes_at
    assignment.save(update_fields=["opens_at", "closes_at"])
    for pk in assignment.sittings.filter(submitted_at=None).values_list("pk", flat=True):
        sitting = close_if_expired(pk)
        if sitting.is_open:
            extra = extra_minutes(assignment, sitting.student)
            sitting.deadline = max(sitting.deadline, deadline_for(assignment, sitting.started_at, extra))
            sitting.save(update_fields=["deadline"])
    return assignment


# --- Teacher: marks -----------------------------------------------------------------------------


def _check_marks(answer, marks):
    if not 0 <= marks <= answer.question.marks:
        raise Refused(f"Marks for this question go from 0 to {answer.question.marks.normalize():f}.")


def _verdict_for(marks, full):
    if marks == full:
        return Verdict.RIGHT
    return Verdict.PART if marks > 0 else Verdict.WRONG


@transaction.atomic
def give_marks(answer, marks, actor, feedback=None):
    """A teacher's mark. It stays whatever happens to the key later."""
    sitting = _locked(answer.sitting_id)
    if sitting.is_open:
        raise Refused("This student is still sitting the exam.")
    answer = sitting.answers.select_related("question").get(pk=answer.pk)
    _check_marks(answer, marks)
    before = answer.marks
    answer.marks, answer.marked_by = marks, actor
    answer.verdict = _verdict_for(marks, answer.question.marks)
    if feedback is not None:
        answer.feedback = feedback
    answer.save()
    if before != marks:
        old = "unmarked" if before is None else f"{before.normalize():f}"
        number = _number_on_paper(answer.question)
        _log(sitting, f"Question {number}: {old} → {Decimal(marks).normalize():f}", actor)
    _add_up(sitting)
    return answer


def _number_on_paper(question):
    return question.exam.questions.filter(position__lt=question.position).count() + 1


@transaction.atomic
def accept_late(answer, actor):
    """Count an answer that arrived after time, for a teacher who is satisfied about why it was late."""
    sitting = _locked(answer.sitting_id)
    answer = sitting.answers.select_related("question").get(pk=answer.pk)
    if answer.late_at is None or sitting.is_open or sitting.assignment.released_at:
        raise Refused("There is no late answer here that can still be accepted.")
    answer.value, answer.version = answer.late_value, answer.version + 1
    answer.late_value = answer.late_at = answer.marked_by = None
    answer.save()
    _log(sitting, f"Question {_number_on_paper(answer.question)}: late answer accepted", actor)
    _mark_automatically(sitting)


def group_key(answer):
    """Short answers that say the same thing are marked together; anything else on its own."""
    if answer.question.kind == Kind.SHORT:
        return normalise_text(answer.value or "", answer.question.spec["case_sensitive"])
    return answer.pk


def pending_groups(assignment, question):
    """Unmarked answers to one question, most common first. Carries no names."""
    waiting = Answer.objects.filter(
        sitting__assignment=assignment, question=question, verdict=Verdict.REVIEW, marks=None
    ).order_by("pk")
    groups = {}
    for answer in waiting.select_related("question"):
        groups.setdefault(group_key(answer), []).append(answer)
    return sorted(groups.values(), key=lambda group: (-len(group), group[0].pk))


@transaction.atomic
def correct_key(question, spec, voided, actor):
    """Put right a wrong key after students have sat the exam, and mark everyone again.

    Marks a teacher gave by hand stay. Returns how many students' totals changed.
    """
    Exam.objects.select_for_update().get(pk=question.exam_id)
    question.refresh_from_db()
    old_spec = question.spec
    new_spec = clean_spec(question.kind, spec)
    if question.kind in CHOICE_KINDS:
        words = [(option["id"], option["text"]) for option in old_spec["options"]]
        if words != [(option["id"], option["text"]) for option in new_spec["options"]]:
            raise ValidationError("Only which options are right can change, not the options themselves.")
    question.spec, question.voided = new_spec, voided
    question.save(update_fields=["spec", "voided"])

    source = question.source
    same_slip = source and source.kind == question.kind and source.spec == old_spec
    if same_slip and QuestionBank.objects.editable_by(actor).filter(pk=source.bank_id).exists():
        # It's still in the bank, waiting for the next exam.
        source.spec = new_spec
        source.save(update_fields=["spec"])

    changed = 0
    number = _number_on_paper(question)
    done = Sitting.objects.filter(exam_id=question.exam_id).exclude(submitted_at=None).order_by("pk")
    for pk in done.values_list("pk", flat=True):
        sitting = _locked(pk)
        before = sitting.score
        _mark_automatically(sitting)
        if sitting.score != before:
            changed += 1
            _log(sitting, f"Question {number}'s key was corrected: {before} → {sitting.score}", actor)
    return changed


# --- Teacher: results ---------------------------------------------------------------------------


def _still_running(assignment):
    longest = assignment.extra_times.aggregate(longest=Max("minutes"))["longest"] or 0
    if clock.now() < assignment.closes_at + timedelta(minutes=longest):
        return True
    return assignment.sittings.filter(submitted_at=None).exists()


def release_problem(assignment, level):
    """Why results can't go out yet, or None if they can."""
    close_expired(Sitting.objects.filter(exam_id=assignment.exam_id))
    if not assignment.sittings.exists():
        return "Nobody has sat this exam yet."
    if _still_running(assignment):
        return "This class can still sit the exam. Wait until it closes."
    if assignment.sittings.filter(to_mark__gt=0).exists():
        return "Some answers still need marking."
    if level == Assignment.Release.FULL:
        for other in assignment.exam.assignments.exclude(pk=assignment.pk).select_related("classroom"):
            if _still_running(other):
                return f"{other.classroom} still has to finish the same exam, and this would show them the answers."
    return None


@transaction.atomic
def release(assignment, level):
    assignment = Assignment.objects.select_for_update(of=("self",)).select_related("exam").get(pk=assignment.pk)
    problem = release_problem(assignment, level)
    if problem:
        raise Refused(problem)
    if assignment.shows_answers:
        return assignment
    assignment.released_at = assignment.released_at or clock.now()
    assignment.release_level = level
    assignment.save(update_fields=["released_at", "release_level"])
    return assignment
