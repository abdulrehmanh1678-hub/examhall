from collections import Counter

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Count, Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.text import slugify
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from papers.models import Exam, PaperQuestion
from papers.questions import Verdict
from people.access import teacher_required
from people.models import User

from . import clock, export, services, stats
from .forms import AssignmentForm, KeyForm, MarkForm, MinutesForm
from .models import Answer, Assignment, Sitting


def _assignment(request, pk):
    queryset = Assignment.objects.for_teacher(request.user).select_related("exam", "classroom")
    return get_object_or_404(queryset, pk=pk)


@teacher_required
@never_cache
def teacher_home(request):
    assignments = Assignment.objects.for_teacher(request.user)
    services.close_expired(Sitting.objects.filter(assignment__in=assignments))
    now = clock.now()
    assignments = (
        assignments.select_related("exam", "classroom")
        .annotate(
            started=Count("sittings"),
            sitting_now=Count("sittings", filter=Q(sittings__submitted_at=None)),
            finished=Count("sittings", filter=Q(sittings__submitted_at__isnull=False)),
            waiting=Sum("sittings__to_mark"),
        )
        .order_by("opens_at")
    )
    live = [a for a in assignments if a.sitting_now or a.opens_at <= now < a.closes_at]
    over = [a for a in assignments if a not in live and a.closes_at <= now]
    return render(
        request,
        "sittings/teacher_home.html",
        {
            "live": live,
            "to_mark": [a for a in over if a.waiting],
            "to_release": [a for a in over if a.started and not a.waiting and not a.released_at],
            "upcoming": [a for a in assignments if a.opens_at > now and a not in live],
            "released": [a for a in reversed(over) if a.released_at][:10],
            "unsat": [a for a in over if not a.started],
        },
    )


@teacher_required
def assign(request, exam_pk):
    exam = get_object_or_404(Exam.objects.editable_by(request.user), pk=exam_pk)
    if not exam.questions.exists():
        messages.error(request, "Add questions to the exam before you set it for a class.")
        return redirect("exam_detail", exam.pk)
    form = AssignmentForm(request.POST or None, instance=Assignment(exam=exam), user=request.user)
    if request.method == "POST" and form.is_valid():
        assignment = form.save()
        messages.success(request, f"{assignment.classroom} can now see {exam} in their list.")
        return redirect("assignment", assignment.pk)
    answers_out = exam.assignments.filter(release_level=Assignment.Release.FULL).select_related("classroom")
    return render(request, "sittings/assign.html", {"form": form, "exam": exam, "answers_out": answers_out})


@teacher_required
def assignment_edit(request, pk):
    assignment = _assignment(request, pk)
    form = AssignmentForm(request.POST or None, instance=assignment, user=request.user)
    if request.method == "POST" and form.is_valid():
        try:
            services.reschedule(assignment, form.cleaned_data["opens_at"], form.cleaned_data["closes_at"])
        except services.Refused as error:
            form.add_error(None, str(error))
        else:
            messages.success(request, "The new times are set.")
            return redirect("assignment", pk)
    return render(request, "sittings/assign.html", {"form": form, "exam": assignment.exam, "assignment": assignment})


@teacher_required
@require_POST
def assignment_delete(request, pk):
    assignment = _assignment(request, pk)
    if assignment.sittings.exists():
        messages.error(request, "Students have started this exam, so it can't be taken back.")
        return redirect("assignment", pk)
    exam = assignment.exam
    assignment.delete()
    messages.success(request, f"{exam} is no longer set for {assignment.classroom}.")
    return redirect("teacher_home")


def _roster(assignment):
    """Every student in the class beside their sitting, plus anyone who sat it and has since left."""
    size = assignment.exam.questions.count()
    sittings = {
        sitting.student_id: sitting
        for sitting in assignment.sittings.select_related("student").annotate(
            answered=Count("answers", filter=Q(answers__value__isnull=False)),
            late=Count("answers", filter=Q(answers__late_at__isnull=False)),
        )
    }
    extra = {row.student_id: row.minutes for row in assignment.extra_times.all()}
    students = {student.pk: student for student in assignment.classroom.students.filter(is_active=True)}
    students |= {sitting.student_id: sitting.student for sitting in sittings.values()}
    rows = []
    for student in sorted(students.values(), key=lambda person: (person.full_name.casefold(), person.pk)):
        sitting = sittings.get(student.pk)
        rows.append(
            {
                "student": student,
                "sitting": sitting,
                "extra": extra.get(student.pk, 0),
                "size": size,
                "minutes_left": -(-sitting.remaining_ms // 60_000) if sitting and sitting.is_open else None,
                "quiet": bool(
                    sitting and sitting.is_open and (clock.now() - sitting.last_seen_at).total_seconds() > 90
                ),
            }
        )
    return rows


def _monitor_context(request, pk):
    assignment = _assignment(request, pk)
    services.close_expired(assignment.sittings.all())
    rows = _roster(assignment)
    now = clock.now()
    waiting = sum(row["sitting"].to_mark for row in rows if row["sitting"])
    return {
        "assignment": assignment,
        "exam": assignment.exam,
        "rows": rows,
        "now": now,
        "state": "upcoming" if now < assignment.opens_at else "open" if now < assignment.closes_at else "closed",
        "count": Counter(
            "none" if not row["sitting"] else "open" if row["sitting"].is_open else "done" for row in rows
        ),
        "waiting": waiting,
        "late": sum(row["sitting"].late for row in rows if row["sitting"]),
    }


@teacher_required
@never_cache
def assignment_detail(request, pk):
    context = _monitor_context(request, pk)
    assignment = context["assignment"]
    context["levels"] = Assignment.Release.choices
    context["problem"] = None if assignment.shows_answers else services.release_problem(assignment, "total")
    context["can_edit_exam"] = Exam.objects.editable_by(request.user).filter(pk=assignment.exam_id).exists()
    return render(request, "sittings/assignment.html", context)


@teacher_required
@never_cache
@require_GET
def roster(request, pk):
    """The table on its own, fetched again every few seconds while an exam is running."""
    return render(request, "sittings/_roster.html", _monitor_context(request, pk))


@teacher_required
@require_POST
def add_time(request, pk):
    assignment = _assignment(request, pk)
    form = MinutesForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Minutes have to be between 1 and 300.")
        return redirect("assignment", pk)
    minutes = form.cleaned_data["minutes"]
    if request.POST.get("student") == "all":
        # Everyone who hasn't finished. Opening finished papers again is a choice for one student at a time.
        done = assignment.sittings.exclude(submitted_at=None).values("student")
        students = list(assignment.classroom.students.filter(is_active=True).exclude(pk__in=done))
    else:
        people = User.objects.filter(Q(attends=assignment.classroom) | Q(sittings__assignment=assignment)).distinct()
        chosen = request.POST.get("student", "")
        students = [get_object_or_404(people, pk=chosen if chosen.isdecimal() else 0)]
    given = 0
    for student in students:
        try:
            services.add_time(assignment, student, minutes, request.user)
            given += 1
        except services.Refused as error:
            messages.error(request, str(error))
    if given:
        who = students[0] if len(students) == 1 else f"{given} students"
        messages.success(request, f"Gave {who} {minutes} more minute{'' if minutes == 1 else 's'}.")
    return redirect("assignment", pk)


@teacher_required
@require_POST
def release(request, pk):
    assignment = _assignment(request, pk)
    level = request.POST.get("level")
    if level not in Assignment.Release.values:
        messages.error(request, "Choose what students should see.")
        return redirect("assignment", pk)
    try:
        services.release(assignment, level)
    except services.Refused as error:
        messages.error(request, str(error))
    else:
        messages.success(request, f"{assignment.classroom} can see their results now.")
    return redirect("assignment", pk)


@teacher_required
@require_GET
def results_csv(request, pk):
    assignment = _assignment(request, pk)
    services.close_expired(assignment.sittings.all())
    name = slugify(f"{assignment.exam.title} {assignment.classroom.name}", allow_unicode=False) or "results"
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{name}.csv"'
    response["Cache-Control"] = "no-store, private"
    response.write("\ufeff")  # so that Excel reads names in any script
    export.write_results(response, assignment)
    return response


@teacher_required
@never_cache
def statistics(request, pk):
    assignment = _assignment(request, pk)
    services.close_expired(assignment.sittings.all())
    figures = stats.for_assignment(assignment)
    return render(
        request,
        "sittings/statistics.html",
        {
            "assignment": assignment,
            "exam": assignment.exam,
            "stats": figures,
            "bands": stats.band_shapes(figures.bands),
            "needed": stats.MIN_FOR_DISCRIMINATION,
            "can_edit_exam": Exam.objects.editable_by(request.user).filter(pk=assignment.exam_id).exists(),
        },
    )


# --- Marking ------------------------------------------------------------------------------------


@teacher_required
@never_cache
def marking(request, pk):
    assignment = _assignment(request, pk)
    services.close_expired(assignment.sittings.all())
    counts = Counter(
        Answer.objects.filter(sitting__assignment=assignment, verdict=Verdict.REVIEW, marks=None).values_list(
            "question_id", flat=True
        )
    )
    questions = [
        {"question": question, "number": number, "waiting": counts[question.pk]}
        for number, question in enumerate(assignment.exam.questions.all(), start=1)
        if counts[question.pk]
    ]
    return render(
        request, "sittings/marking.html", {"assignment": assignment, "exam": assignment.exam, "questions": questions}
    )


PER_PAGE = 20


@teacher_required
@never_cache
def mark_question(request, pk, question_pk):
    """Mark one question for the whole class, without names, so that every answer meets the same marker."""
    assignment = _assignment(request, pk)
    question = get_object_or_404(PaperQuestion, pk=question_pk, exam_id=assignment.exam_id)
    groups = services.pending_groups(assignment, question)
    problems = {}
    if request.method == "POST":
        marked = 0
        for group in groups:
            first = group[0]
            if not request.POST.get(f"marks_{first.pk}", "").strip():
                continue
            form = MarkForm(
                {"marks": request.POST[f"marks_{first.pk}"], "feedback": request.POST.get(f"feedback_{first.pk}", "")}
            )
            if not form.is_valid():
                problems[first.pk] = "Marks have to be a number."
                continue
            # Only as many as were on the page: an identical answer that arrived since then waits its turn.
            seen = {int(value) for value in request.POST.get(f"group_{first.pk}", "").split(",") if value.isdecimal()}
            try:
                for answer in group:
                    if answer.pk in seen:
                        services.give_marks(
                            answer, form.cleaned_data["marks"], request.user, form.cleaned_data["feedback"]
                        )
                        marked += 1
            except services.Refused as error:
                problems[first.pk] = str(error)
        if marked:
            messages.success(request, f"Marked {marked} answer{'' if marked == 1 else 's'}.")
        if not problems:
            left = services.pending_groups(assignment, question)
            return redirect("mark_question", pk, question_pk) if left else redirect("marking", pk)
        groups = services.pending_groups(assignment, question)
    number = assignment.exam.questions.filter(position__lt=question.position).count() + 1
    shown = [
        {
            "first": group[0],
            "size": len(group),
            "ids": ",".join(str(answer.pk) for answer in group),
            "problem": problems.get(group[0].pk),
            "typed": request.POST.get(f"marks_{group[0].pk}", ""),
        }
        for group in groups[:PER_PAGE]
    ]
    return render(
        request,
        "sittings/mark_question.html",
        {
            "assignment": assignment,
            "question": question,
            "number": number,
            "groups": shown,
            "left": max(0, len(groups) - PER_PAGE),
        },
        status=422 if problems else 200,
    )


def _script(request, sitting_id):
    queryset = Sitting.objects.filter(assignment__in=Assignment.objects.for_teacher(request.user))
    return get_object_or_404(queryset.select_related("student", "exam", "assignment__classroom"), pk=sitting_id)


@teacher_required
@never_cache
def script(request, sitting_id):
    """One student's paper."""
    services.close_if_expired(_script(request, sitting_id).pk)
    sitting = _script(request, sitting_id)
    answers = {answer.question_id: answer for answer in sitting.answers.select_related("question", "marked_by")}
    items = []
    for number, question in enumerate(sitting.exam.questions.all(), start=1):
        items.append({"number": number, "question": question, "answer": answers.get(question.pk)})
    return render(
        request,
        "sittings/script.html",
        {
            "sitting": sitting,
            "assignment": sitting.assignment,
            "items": items,
            "events": sitting.events.select_related("actor"),
            "extra": services.extra_minutes(sitting.assignment, sitting.student),
        },
    )


@teacher_required
@require_POST
def script_mark(request, sitting_id, answer_pk):
    sitting = _script(request, sitting_id)
    answer = get_object_or_404(sitting.answers, pk=answer_pk)
    try:
        if request.POST.get("action") == "accept_late":
            services.accept_late(answer, request.user)
            messages.success(request, "The late answer now counts.")
        else:
            form = MarkForm(request.POST)
            if not form.is_valid():
                raise services.Refused("Marks have to be a number.")
            services.give_marks(answer, form.cleaned_data["marks"], request.user, form.cleaned_data["feedback"])
            messages.success(request, "Mark saved.")
    except services.Refused as error:
        messages.error(request, str(error))
    return redirect(f"{request.path.rsplit('/answers/', 1)[0]}/#q{answer.question_id}")


@teacher_required
def correct_key(request, exam_pk, question_pk):
    exam = get_object_or_404(Exam.objects.editable_by(request.user), pk=exam_pk)
    question = get_object_or_404(PaperQuestion, pk=question_pk, exam=exam)
    form = KeyForm(request.POST or None, question=question)
    if request.method == "POST" and form.is_valid():
        try:
            changed = services.correct_key(question, form.spec(), form.cleaned_data["voided"], request.user)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            totals = (
                "Nobody's total changed." if not changed else f"{changed} total{'' if changed == 1 else 's'} changed."
            )
            messages.success(request, f"The key is saved and every paper marked again. {totals}")
            return redirect("exam_detail", exam.pk)
    number = exam.questions.filter(position__lt=question.position).count() + 1
    right = (
        set(request.POST.getlist("correct"))
        if request.method == "POST"
        else {option["id"] for option in question.spec.get("options", []) if option["correct"]}
    )
    options = [{**option, "correct": option["id"] in right} for option in question.spec.get("options", [])]
    sat = exam.sittings.exclude(submitted_at=None).count()
    return render(
        request,
        "sittings/correct_key.html",
        {"exam": exam, "question": question, "number": number, "form": form, "options": options, "sat": sat},
    )
