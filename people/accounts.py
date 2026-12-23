"""Making accounts for people who don't sign up themselves, and handing over their first password."""

import re
import secrets
import unicodedata
from dataclasses import dataclass

from django.db import transaction

from .models import User

# No 0/O, 1/l/I or vowels: easy to read off a printed slip, and it can't spell anything.
ALPHABET = "bcdfghjkmnpqrstvwxz23456789"


@dataclass
class Slip:
    """A new sign-in, shown once. Only its hash is stored."""

    full_name: str
    username: str
    password: str


def temporary_password():
    return "-".join("".join(secrets.choice(ALPHABET) for _ in range(4)) for _ in range(3))


def username_for(full_name, taken):
    plain = unicodedata.normalize("NFKD", full_name).encode("ascii", "ignore").decode().lower()
    words = re.findall(r"[a-z0-9]+", plain)
    # A name in another script has no ASCII letters to build on.
    base = ".".join([words[0], words[-1]] if len(words) > 1 else words) or "student"
    base = base[:60]
    candidate, number = base, 2
    while candidate in taken or User.objects.filter(username__iexact=candidate).exists():
        candidate, number = f"{base}{number}", number + 1
    taken.add(candidate)
    return candidate


def parse_names(text):
    """One name to a line, blank lines and repeats dropped."""
    names = []
    for line in text.splitlines():
        name = " ".join(line.split())
        if name and name not in names:
            names.append(name)
    return names


@transaction.atomic
def create_people(school, names, role):
    slips, users, taken = [], [], set()
    for name in names:
        password = temporary_password()
        user = User(
            username=username_for(name, taken),
            full_name=name,
            role=role,
            school=school,
            must_change_password=True,
        )
        user.set_password(password)
        user.save()
        users.append(user)
        slips.append(Slip(name, user.username, password))
    return users, slips


def reset_password(user):
    password = temporary_password()
    user.set_password(password)
    user.must_change_password = True
    user.save(update_fields=["password", "must_change_password"])
    return Slip(user.full_name, user.username, password)
