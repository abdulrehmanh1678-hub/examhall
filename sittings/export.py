import csv

from django.utils import timezone

from .models import Answer


def safe_cell(text):
    """Stop a spreadsheet from running a name or title that starts like a formula."""
    text = str(text)
    return "'" + text if text[:1] in {"=", "+", "-", "@", "\t", "\r"} else text


def write_results(file, assignment):
    """One row for every student in the class, and for anyone who sat it and has since left."""
    questions = list(assignment.exam.questions.all())
    writer = csv.writer(file)
    writer.writerow(
        ["Name", "Username", "Status", "Started", "Finished", "Mark", "Out of", "Percent"]
        + [f"Q{number} ({question.marks.normalize():f})" for number, question in enumerate(questions, start=1)]
    )
    sittings = {sitting.student_id: sitting for sitting in assignment.sittings.select_related("student")}
    marks = {}
    for answer in Answer.objects.filter(sitting__assignment=assignment):
        marks[answer.sitting_id, answer.question_id] = answer.marks
    students = {student.pk: student for student in assignment.classroom.students.filter(is_active=True)}
    students |= {sitting.student_id: sitting.student for sitting in sittings.values()}
    for student in sorted(students.values(), key=lambda person: (person.full_name.casefold(), person.pk)):
        row = [safe_cell(student.full_name), safe_cell(student.username)]
        sitting = sittings.get(student.pk)
        if sitting is None:
            writer.writerow([*row, "Did not sit"])
            continue
        started = f"{timezone.localtime(sitting.started_at):%Y-%m-%d %H:%M}"
        if sitting.is_open:
            writer.writerow([*row, "Sitting now", started])
            continue
        writer.writerow(
            [
                *row,
                f"{sitting.to_mark} to mark" if sitting.to_mark else sitting.get_ended_by_display(),
                started,
                f"{timezone.localtime(sitting.submitted_at):%Y-%m-%d %H:%M}",
                sitting.score,
                sitting.max_score,
                f"{sitting.percent:.1f}" if sitting.percent is not None else "",
                *["" if marks.get((sitting.pk, q.pk)) is None else marks[sitting.pk, q.pk] for q in questions],
            ]
        )
