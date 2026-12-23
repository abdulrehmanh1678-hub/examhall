from django.urls import path

from . import student_views, teacher_views

urlpatterns = [
    path("my-exams/", student_views.student_home, name="student_home"),
    path("my-exams/<int:pk>/", student_views.ready, name="ready"),
    path("sitting/<uuid:sitting_id>/", student_views.sitting, name="sitting"),
    path("sitting/<uuid:sitting_id>/save/", student_views.save, name="save"),
    path("sitting/<uuid:sitting_id>/time/", student_views.time_left, name="time_left"),
    path("sitting/<uuid:sitting_id>/submit/", student_views.submit, name="submit"),
    path("teaching/", teacher_views.teacher_home, name="teacher_home"),
    path("exams/<int:exam_pk>/set/", teacher_views.assign, name="assign"),
    path("exams/<int:exam_pk>/questions/<int:question_pk>/key/", teacher_views.correct_key, name="correct_key"),
    path("set/<int:pk>/", teacher_views.assignment_detail, name="assignment"),
    path("set/<int:pk>/edit/", teacher_views.assignment_edit, name="assignment_edit"),
    path("set/<int:pk>/delete/", teacher_views.assignment_delete, name="assignment_delete"),
    path("set/<int:pk>/roster/", teacher_views.roster, name="roster"),
    path("set/<int:pk>/time/", teacher_views.add_time, name="add_time"),
    path("set/<int:pk>/release/", teacher_views.release, name="release"),
    path("set/<int:pk>/results.csv", teacher_views.results_csv, name="results_csv"),
    path("set/<int:pk>/statistics/", teacher_views.statistics, name="statistics"),
    path("set/<int:pk>/marking/", teacher_views.marking, name="marking"),
    path("set/<int:pk>/marking/<int:question_pk>/", teacher_views.mark_question, name="mark_question"),
    path("scripts/<uuid:sitting_id>/", teacher_views.script, name="script"),
    path("scripts/<uuid:sitting_id>/answers/<int:answer_pk>/", teacher_views.script_mark, name="script_mark"),
]
