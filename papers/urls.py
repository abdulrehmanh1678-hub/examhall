from django.urls import path

from . import views

urlpatterns = [
    path("banks/", views.bank_list, name="bank_list"),
    path("banks/new/", views.bank_edit, name="bank_new"),
    path("banks/template.csv", views.import_template, name="import_template"),
    path("banks/<int:pk>/", views.bank_detail, name="bank_detail"),
    path("banks/<int:pk>/edit/", views.bank_edit, name="bank_edit"),
    path("banks/<int:pk>/import/", views.bank_import, name="bank_import"),
    path("banks/<int:bank_pk>/questions/new/", views.question_edit, name="question_new"),
    path("banks/<int:bank_pk>/questions/<int:pk>/", views.question_edit, name="question_edit"),
    path("banks/<int:bank_pk>/questions/<int:pk>/delete/", views.question_delete, name="question_delete"),
    path("exams/", views.exam_list, name="exam_list"),
    path("exams/new/", views.exam_edit, name="exam_new"),
    path("exams/<int:pk>/", views.exam_detail, name="exam_detail"),
    path("exams/<int:pk>/edit/", views.exam_edit, name="exam_edit"),
    path("exams/<int:pk>/questions/", views.exam_pick, name="exam_pick"),
    path("exams/<int:pk>/questions/<int:question_pk>/", views.paper_question_action, name="paper_question"),
    path("exams/<int:pk>/preview/", views.exam_preview, name="exam_preview"),
    path("exams/<int:pk>/duplicate/", views.exam_duplicate, name="exam_duplicate"),
    path("exams/<int:pk>/delete/", views.exam_delete, name="exam_delete"),
]
