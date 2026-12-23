from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from .access import admin_required, teacher_required
from .accounts import create_people, reset_password
from .forms import ClassroomForm, ExistingStudentsForm, NamesForm, SignInForm
from .models import Classroom, User


class SignIn(auth_views.LoginView):
    template_name = "people/login.html"
    authentication_form = SignInForm
    redirect_authenticated_user = True


class ChangePassword(auth_views.PasswordChangeView):
    template_name = "people/password.html"
    success_url = reverse_lazy("home")

    def form_valid(self, form):
        form.user.must_change_password = False
        response = super().form_valid(form)
        messages.success(self.request, "Your new password is set.")
        return response


@login_required
def home(request):
    if request.user.school_id is None:
        return render(request, "people/no_school.html")
    return redirect("student_home" if request.user.is_student else "teacher_home")


def _slips(request, slips, back):
    """The only time these passwords can be read, so the page must not be kept by a browser or proxy."""
    response = render(request, "people/slips.html", {"slips": slips, "back": back})
    response["Cache-Control"] = "no-store, private"
    return response


@teacher_required
def class_list(request):
    classes = (
        Classroom.objects.for_teacher(request.user)
        .annotate(size=Count("students", filter=Q(students__is_active=True), distinct=True))
        .prefetch_related("teachers")
    )
    return render(request, "people/class_list.html", {"classes": classes})


@teacher_required
def class_edit(request, pk=None):
    classroom = (
        get_object_or_404(Classroom.objects.for_teacher(request.user), pk=pk)
        if pk
        else Classroom(school_id=request.user.school_id)
    )
    form = ClassroomForm(request.POST or None, instance=classroom, user=request.user)
    if request.method == "POST" and form.is_valid():
        saved = form.save()
        if not pk and not request.user.is_admin:
            saved.teachers.add(request.user)
        return redirect("class_detail", saved.pk)
    return render(request, "people/class_edit.html", {"form": form, "classroom": classroom})


@teacher_required
@never_cache
def class_detail(request, pk):
    classroom = get_object_or_404(Classroom.objects.for_teacher(request.user), pk=pk)
    names_form, existing_form = NamesForm(), ExistingStudentsForm(classroom=classroom)
    if request.method == "POST":
        if request.POST.get("action") == "existing":
            existing_form = ExistingStudentsForm(request.POST, classroom=classroom)
            if existing_form.is_valid():
                classroom.students.add(*existing_form.cleaned_data["students"])
                return redirect("class_detail", pk)
        else:
            names_form = NamesForm(request.POST)
            if names_form.is_valid():
                users, slips = create_people(classroom.school, names_form.cleaned_data["names"], User.Role.STUDENT)
                classroom.students.add(*users)
                return _slips(request, slips, classroom)
    return render(
        request,
        "people/class_detail.html",
        {
            "classroom": classroom,
            "students": classroom.students.filter(is_active=True),
            "names_form": names_form,
            "existing_form": existing_form,
            "assignments": classroom.assignments.select_related("exam").order_by("-opens_at"),
        },
    )


@teacher_required
@require_POST
def class_remove_student(request, pk, student_pk):
    classroom = get_object_or_404(Classroom.objects.for_teacher(request.user), pk=pk)
    student = get_object_or_404(classroom.students, pk=student_pk)
    classroom.students.remove(student)
    messages.success(request, f"{student} is no longer in {classroom}. Their past exams are kept.")
    return redirect("class_detail", pk)


@teacher_required
@require_POST
def student_reset_password(request, pk, student_pk):
    classroom = get_object_or_404(Classroom.objects.for_teacher(request.user), pk=pk)
    student = get_object_or_404(classroom.students.filter(role=User.Role.STUDENT), pk=student_pk)
    return _slips(request, [reset_password(student)], classroom)


@admin_required
def staff(request):
    form = NamesForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        _, slips = create_people(request.user.school, form.cleaned_data["names"], User.Role.TEACHER)
        return _slips(request, slips, None)
    people = User.objects.filter(school_id=request.user.school_id, role__in=[User.Role.TEACHER, User.Role.ADMIN])
    return render(request, "people/staff.html", {"people": people.prefetch_related("teaches"), "form": form})


@admin_required
@require_POST
def staff_action(request, pk):
    person = get_object_or_404(User, pk=pk, school_id=request.user.school_id, role=User.Role.TEACHER)
    if request.POST.get("action") == "reset":
        return _slips(request, [reset_password(person)], None)
    person.is_active = not person.is_active
    person.save(update_fields=["is_active"])
    messages.success(request, f"{person} can {'sign in again' if person.is_active else 'no longer sign in'}.")
    return redirect("staff")
