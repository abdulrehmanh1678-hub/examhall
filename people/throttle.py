"""Slow down password guessing.

A whole class often shares one address, so attempts are counted for the pair of username and address.
Counting the address alone would lock out a computer lab, and counting the username alone would let
one student lock another out just before an exam.
"""

import hashlib

from django.conf import settings
from django.core.cache import cache

LIMIT = 10
WINDOW = 5 * 60


def client_address(request):
    if settings.BEHIND_PROXY:
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded:
            # The proxy adds the address it saw at the end; anything before that is the visitor's claim.
            return forwarded.split(",")[-1].strip()
    return request.META.get("REMOTE_ADDR", "")


def _key(request, username):
    pair = f"{username.strip().lower()}\n{client_address(request)}"
    return "signin:" + hashlib.sha256(pair.encode()).hexdigest()


def is_blocked(request, username):
    return cache.get(_key(request, username), 0) >= LIMIT


def record_failure(request, username):
    key = _key(request, username)
    if not cache.add(key, 1, WINDOW):
        try:
            cache.incr(key)
        except ValueError:  # it expired between the two calls
            cache.set(key, 1, WINDOW)


def clear(request, username):
    cache.delete(_key(request, username))
