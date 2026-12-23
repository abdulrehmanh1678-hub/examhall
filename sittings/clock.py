"""The only place that says what time it is during an exam. Nothing a browser sends is ever used."""

from django.utils import timezone


def now():
    return timezone.now()
