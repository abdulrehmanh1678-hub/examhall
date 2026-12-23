import csv

from django.contrib import messages
from django.db import transaction
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from people.access import teacher_required

from . import services
from .forms import BankForm, ExamForm, ImportForm, MarksForm, QuestionForm
from .models import Exam, PaperQuestion, Question, QuestionBank
from .questions import student_view


@teacher_required
def bank_list(request):
    banks = QuestionBank.objects.visible_to(request.user).select_related("owner").annotate(size=Count("questions"))
    return render(request, "papers/bank_list.html", {"banks": banks})


@teacher_required
def bank_edit(request, pk=None):
    if pk:
        bank = get_object_or_404(QuestionBank.objects.editable_by(request.user), pk=pk)
    else:
        bank = QuestionBank(school_id=request.user.school_id, owner=request.user)
    form = BankForm(request.POST or None, instance=bank)
    if request.method == "POST" and form.is_valid():
        return redirect("bank_detail", form.save().pk)
    return render(request, "papers/bank_edit.html", {"form": form, "bank": bank})


@teacher_required
def bank_detail(request, pk):
    bank = get_object_or_404(QuestionBank.objects.visible_to(request.user), pk=pk)
    questions = bank.questions.all()
    search = request.GET.get("q", "").strip()
    if search:
        questions = questions.filter(Q(text__icontains=search) | Q(topic__icontains=search))
    return render(
        request,
        "papers/bank_detail.html",
        {
            "bank": bank,
            "questions": questions,
            "search": search,
            "can_edit": QuestionBank.objects.editable_by(request.user).filter(pk=bank.pk).exists(),
            "import_form": ImportForm(),
        },
    )


@teacher_required
def question_edit(request, bank_pk, pk=None):
    bank = get_object_or_404(QuestionBank.objects.editable_by(request.user), pk=bank_pk)
    question = get_object_or_404(bank.questions, pk=pk) if pk else Question(bank=bank)
    form = QuestionForm(request.POST or None, instance=question)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Question saved.")
        if "another" in request.POST:
            return redirect("question_new", bank.pk)
        return redirect("bank_detail", bank.pk)
    return render(request, "papers/question_edit.html", {"form": form, "bank": bank, "question": question})


@teacher_required
@require_POST
def question_delete(request, bank_pk, pk):
    bank = get_object_or_404(QuestionBank.objects.editable_by(request.user), pk=bank_pk)
    get_object_or_404(bank.questions, pk=pk).delete()
    messages.success(request, "Question deleted from the bank. Exams that already use it keep their copy.")
    return redirect("bank_detail", bank.pk)


@teacher_required
@require_POST
def bank_import(request, pk):
    bank = get_object_or_404(QuestionBank.objects.editable_by(request.user), pk=pk)
    form = ImportForm(request.POST, request.FILES)
    if form.is_valid():
        questions, problems = services.read_questions(form.cleaned_data["file"].read(), bank)
    else:
        questions, problems = [], [error for errors in form.errors.values() for error in errors]
    if problems:
        return render(request, "papers/import_problems.html", {"bank": bank, "problems": problems}, status=422)
    with transaction.atomic():
        Question.objects.bulk_create(questions)
    messages.success(request, f"Added {len(questions)} question{'' if len(questions) == 1 else 's'}.")
    return redirect("bank_detail", bank.pk)


@teacher_required
def import_template(request):
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="questions-template.csv"'
    response.write("\ufeff")
    rows = csv.DictWriter(response, services.COLUMNS, restval="")
    rows.writeheader()
    rows.writerow({
        "kind": "single", "question": "Which gas do plants take in for photosynthesis?", "marks": 1,
        "option_a": "Oxygen", "option_b": "Carbon dioxide", "option_c": "Nitrogen", "option_d": "Hydrogen",
        "correct": "B", "topic": "Plants",
    })  # fmt: skip
    rows.writerow({
        "kind": "multi", "question": "Which of these are prime numbers?", "marks": 2,
        "option_a": "2", "option_b": "9", "option_c": "11", "option_d": "15", "correct": "A,C", "topic": "Number",
    })  # fmt: skip
    rows.writerow({
        "kind": "numeric", "question": "A car covers 150 km in 2 hours. What is its average speed?", "marks": 2,
        "correct": "75", "tolerance": "0", "unit": "km/h", "topic": "Motion",
    })  # fmt: skip
    rows.writerow({
        "kind": "short", "question": "What is the capital of Turkey?", "marks": 1, "correct": "Ankara",
        "topic": "Cities",
    })  # fmt: skip
    rows.writerow({
        "kind": "written", "question": "Explain why the sky looks blue.", "marks": 4,
        "correct": "Scattering named (2). Shorter wavelengths scatter more (2).", "topic": "Light",
    })  # fmt: skip
    return response


# --- Exams --------------------------------------------------------------------------------------


@teacher_required
def exam_list(request):
    exams = Exam.objects.editable_by(request.user).select_related("owner").annotate(size=Count("questions"))
    return render(request, "papers/exam_list.html", {"exams": exams})


@teacher_required
def exam_edit(request, pk=None):
    if pk:
        exam = get_object_or_404(Exam.objects.editable_by(request.user), pk=pk)
    else:
        exam = Exam(school_id=request.user.school_id, owner=request.user)
    form = ExamForm(request.POST or None, instance=exam)
    if request.method == "POST" and form.is_valid():
        try:
            return redirect("exam_detail", services.save_exam(form).pk)
        except services.PaperLocked as error:
            form.add_error(None, str(error))
    return render(request, "papers/exam_edit.html", {"form": form, "exam": exam})


@teacher_required
def exam_detail(request, pk):
    exam = get_object_or_404(Exam.objects.editable_by(request.user), pk=pk)
    return render(
        request,
        "papers/exam_detail.html",
        {
            "exam": exam,
            "questions": exam.questions.all(),
            "locked": exam.is_locked,
            "assignments": exam.assignments.select_related("classroom").order_by("opens_at"),
        },
    )


@teacher_required
def exam_pick(request, pk):
    """Choose questions from the banks this teacher may use."""
    exam = get_object_or_404(Exam.objects.editable_by(request.user), pk=pk)
    banks = QuestionBank.objects.visible_to(request.user)
    if request.method == "POST":
        ids = [value for value in request.POST.getlist("question") if value.isdecimal()]
        chosen = Question.objects.filter(bank__in=banks, pk__in=ids)
        try:
            added = services.add_questions(exam, chosen)
        except services.PaperLocked as error:
            messages.error(request, str(error))
        else:
            messages.success(request, f"Added {len(added)} question{'' if len(added) == 1 else 's'}.")
        return redirect("exam_detail", exam.pk)
    used = set(exam.questions.values_list("source_id", flat=True))
    return render(
        request,
        "papers/exam_pick.html",
        {"exam": exam, "banks": banks.prefetch_related("questions"), "used": used},
    )


@teacher_required
@require_POST
def paper_question_action(request, pk, question_pk):
    exam = get_object_or_404(Exam.objects.editable_by(request.user), pk=pk)
    question = get_object_or_404(PaperQuestion, exam=exam, pk=question_pk)
    action = request.POST.get("action")
    try:
        if action in {"up", "down"}:
            services.move_question(question, -1 if action == "up" else 1)
        elif action == "remove":
            services.remove_question(question)
        elif action == "marks":
            form = MarksForm(request.POST)
            if form.is_valid():
                services.set_marks_available(question, form.cleaned_data["marks"])
            else:
                messages.error(request, "Marks have to be between 0.25 and 100.")
    except services.PaperLocked as error:
        messages.error(request, str(error))
    return redirect("exam_detail", exam.pk)


@teacher_required
@require_POST
def exam_duplicate(request, pk):
    exam = get_object_or_404(Exam.objects.editable_by(request.user), pk=pk)
    copy = services.duplicate_exam(exam, request.user)
    messages.success(request, "This is a new copy. Changing it doesn't touch the first one.")
    return redirect("exam_detail", copy.pk)


@teacher_required
@require_POST
def exam_delete(request, pk):
    exam = get_object_or_404(Exam.objects.editable_by(request.user), pk=pk)
    with transaction.atomic():
        locked = Exam.objects.select_for_update().get(pk=exam.pk)
        if locked.is_locked:
            messages.error(request, "Students have sat this exam, so it can't be deleted.")
            return redirect("exam_detail", exam.pk)
        if locked.assignments.exists():
            messages.error(request, "This exam is set for a class. Take it back from the class first.")
            return redirect("exam_detail", exam.pk)
        locked.delete()
    messages.success(request, f"Deleted {exam}.")
    return redirect("exam_list")


@teacher_required
def exam_preview(request, pk):
    exam = get_object_or_404(Exam.objects.editable_by(request.user), pk=pk)
    questions = [
        {**student_view(question), "number": number} for number, question in enumerate(exam.questions.all(), start=1)
    ]
    return render(request, "papers/exam_preview.html", {"exam": exam, "questions": questions})
