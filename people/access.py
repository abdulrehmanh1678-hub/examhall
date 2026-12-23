"""Who may open which kind of page. Whose records they may open is decided where records are looked up."""

from functools import wraps

from django.contrib.auth.decorators import login_required
from django.http import Http404


def _only(test):
    def decorate(view):
        @wraps(view)
        @login_required
        def wrapped(request, *args, **kwargs):
            # 404 and not 403: a student who guesses a staff address learns nothing from the answer.
            if request.user.school_id is None or not test(request.user):
                raise Http404
            return view(request, *args, **kwargs)

        return wrapped

    return decorate


teacher_required = _only(lambda user: user.is_teaching)
admin_required = _only(lambda user: user.is_admin)
student_required = _only(lambda user: user.is_student)
