import json
from functools import wraps

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from papers.questions import describe_key
from people.access import student_required

from . import clock, services
from .forms import parse_save
from .models import Assignment, Sitting

MAX_BODY = 1_000_000


@student_required
@never_cache
def student_home(request):
    services.close_expired(request.user.sittings.all())
    now = clock.now()
    sittings = {
        sitting.exam_id: sitting for sitting in request.user.sittings.select_related("exam", "assignment__classroom")
    }
    open_now, upcoming, missed = [], [], []
    assignments = Assignment.objects.for_student(request.user).select_related("exam", "classroom")
    for assignment in assignments:
        if assignment.exam_id in sittings:
            continue
        assignment.ends = services.start_window_end(assignment, request.user)
        if now < assignment.opens_at:
            upcoming.append(assignment)
        elif now < assignment.ends:
            open_now.append(assignment)
        else:
            missed.append(assignment)
    done = [sitting for sitting in sittings.values() if not sitting.is_open]
    done.sort(key=lambda sitting: sitting.submitted_at, reverse=True)
    return render(
        request,
        "sittings/student_home.html",
        {
            "running": [sitting for sitting in sittings.values() if sitting.is_open],
            "open_now": open_now,
            "upcoming": upcoming,
            "missed": missed,
            "done": done,
        },
    )


@student_required
@never_cache
def ready(request, pk):
    """The page before an exam: what the rules are and how long there is. Nothing has started yet."""
    assignment = get_object_or_404(
        Assignment.objects.for_student(request.user).select_related("exam", "classroom"), pk=pk
    )
    if request.method == "POST":
        try:
            sitting = services.start(assignment, request.user)
        except services.Refused as error:
            messages.error(request, str(error))
            return redirect("ready", pk)
        return redirect("sitting", sitting.pk)
    sitting = request.user.sittings.filter(exam_id=assignment.exam_id).first()
    if sitting:
        return redirect("sitting", sitting.pk)
    now = clock.now()
    extra = services.extra_minutes(assignment, request.user)
    ends = services.start_window_end(assignment, request.user)
    minutes = services.deadline_for(assignment, max(now, assignment.opens_at), extra) - max(now, assignment.opens_at)
    return render(
        request,
        "sittings/ready.html",
        {
            "assignment": assignment,
            "exam": assignment.exam,
            "extra": extra,
            "minutes": max(0, int(minutes.total_seconds() // 60)),
            "full_minutes": assignment.exam.duration_minutes + extra,
            "ends": ends,
            "is_open": assignment.opens_at <= now < ends,
            "is_early": now < assignment.opens_at,
            "size": assignment.exam.questions.count(),
        },
    )


def _own(request, sitting_id):
    return get_object_or_404(Sitting.objects.select_related("exam", "assignment"), pk=sitting_id, student=request.user)


@student_required
@never_cache
def sitting(request, sitting_id):
    services.close_if_expired(_own(request, sitting_id).pk)
    sitting = _own(request, sitting_id)
    if not sitting.is_open:
        return _finished(request, sitting)
    answers = {answer.question_id: answer for answer in sitting.answers.all()}
    paper = services.paper_for(sitting)
    for question in paper:
        answer = answers.get(question["id"])
        question["value"] = answer.value if answer else None
        question["version"] = answer.version if answer else 0
    response = render(
        request,
        "sittings/sitting.html",
        {
            "sitting": sitting,
            "exam": sitting.exam,
            "paper": paper,
            "page_data": {
                "sitting": str(sitting.pk),
                "remainingMs": sitting.remaining_ms,
                "versions": {question["id"]: question["version"] for question in paper},
            },
        },
    )
    # Answers must not come back out of a shared computer's cache after signing out.
    response["Cache-Control"] = "no-store, private"
    return response


def _finished(request, sitting):
    context = {"sitting": sitting, "exam": sitting.exam, "assignment": sitting.assignment}
    if sitting.assignment.shows_answers and not sitting.to_mark:
        answers = {answer.question_id: answer for answer in sitting.answers.select_related("question")}
        paper = services.paper_for(sitting)
        for item in paper:
            answer = answers[item["id"]]
            item["answer"] = answer
            item["key"] = describe_key(answer.question) if answer.question.kind != "written" else ""
            item["explanation"] = answer.question.explanation
        context["paper"] = paper
    response = render(request, "sittings/finished.html", context)
    response["Cache-Control"] = "no-store, private"
    return response


# --- Calls made by the exam page ----------------------------------------------------------------


def _json_view(view):
    """Answer in JSON even when signed out, so the page can keep the answers and say what's wrong."""

    @wraps(view)
    def wrapped(request, sitting_id):
        user = request.user
        if not user.is_authenticated:
            return JsonResponse({"error": "signed_out"}, status=401)
        try:
            sitting = get_object_or_404(Sitting, pk=sitting_id, student=user)
        except Http404:
            return JsonResponse({"error": "not_found"}, status=404)
        response = view(request, sitting)
        response["Cache-Control"] = "no-store"
        return response

    return wrapped


def _clock_json(sitting, **more):
    return JsonResponse({"open": sitting.is_open, "remainingMs": sitting.remaining_ms, **more})


@require_POST
@_json_view
def save(request, sitting):
    if int(request.META.get("CONTENT_LENGTH") or 0) > MAX_BODY:
        return JsonResponse({"error": "too_large"}, status=413)
    try:
        items = parse_save(json.loads(request.body))
    except (ValueError, ValidationError, RecursionError):
        return JsonResponse({"error": "invalid"}, status=400)
    sitting, results = services.save_answers(sitting.pk, items)
    return _clock_json(sitting, results=results)


@require_GET
@_json_view
def time_left(request, sitting):
    sitting = services.close_if_expired(sitting.pk)
    if sitting.is_open:
        Sitting.objects.filter(pk=sitting.pk).update(last_seen_at=clock.now())
    return _clock_json(sitting)


@require_POST
@_json_view
def submit(request, sitting):
    return _clock_json(services.submit(sitting.pk))
