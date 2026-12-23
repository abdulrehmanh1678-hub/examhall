from django.contrib.auth.views import LogoutView
from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("sign-in/", views.SignIn.as_view(), name="login"),
    path("sign-out/", LogoutView.as_view(), name="logout"),
    path("password/", views.ChangePassword.as_view(), name="password_change"),
    path("classes/", views.class_list, name="class_list"),
    path("classes/new/", views.class_edit, name="class_new"),
    path("classes/<int:pk>/", views.class_detail, name="class_detail"),
    path("classes/<int:pk>/edit/", views.class_edit, name="class_edit"),
    path("classes/<int:pk>/students/<int:student_pk>/remove/", views.class_remove_student, name="class_remove_student"),
    path(
        "classes/<int:pk>/students/<int:student_pk>/password/",
        views.student_reset_password,
        name="student_reset_password",
    ),
    path("staff/", views.staff, name="staff"),
    path("staff/<int:pk>/", views.staff_action, name="staff_action"),
]
