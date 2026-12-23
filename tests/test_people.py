"""Accounts, first passwords and signing in."""

import re
from io import StringIO

import pytest
from django.core.management import CommandError, call_command
from django.test import Client

from people.accounts import create_people, parse_names, username_for
from people.models import School, User
from sittings.models import Assignment, Sitting

from .conftest import client_for


def sign_in(client, username, password, **more):
    return client.post("/sign-in/", {"username": username, "password": password}, **more)


def test_names_are_read_one_to_a_line():
    assert parse_names("  Amna   Farooq \n\nBilal\nAmna Farooq\n") == ["Amna Farooq", "Bilal"]


@pytest.mark.django_db
def test_usernames_are_readable_and_never_repeat():
    taken = set()
    names = ["Amna Farooq", "Amna Farooq", "José Álvarez Núñez", "عائشہ خان", "محمد علی", "O'Neil"]
    made = [username_for(name, taken) for name in names]
    assert made == ["amna.farooq", "amna.farooq2", "jose.nunez", "student", "student2", "o.neil"]


def test_new_students_choose_their_own_password(world):
    page = client_for(world.tara).post(f"/classes/{world.classroom.pk}/", {"names": "Dua Khan\nEjaz Mir"})
    assert "no-store" in page["Cache-Control"]
    [first, second] = page.context["slips"]
    assert first.password in page.text and first.password != second.password
    dua = User.objects.get(username="dua.khan")
    assert dua.role == "student" and dua.school == world.school
    assert dua in world.classroom.students.all()

    client = Client()
    assert sign_in(client, "dua.khan", first.password).status_code == 302
    assert client.get("/my-exams/")["Location"] == "/password/"
    new = "sunlit-harbour-42"
    client.post("/password/", {"old_password": first.password, "new_password1": new, "new_password2": new})
    assert client.get("/my-exams/").status_code == 200
    assert "Your password" not in client.get("/my-exams/").text


def test_a_new_password_signs_the_old_one_out(world):
    student = client_for(world.ann)
    url = f"/classes/{world.classroom.pk}/students/{world.ann.pk}/password/"
    [slip] = client_for(world.tara).post(url).context["slips"]
    assert student.get("/my-exams/").status_code == 302
    assert sign_in(Client(), "ann", "a-good-password").status_code == 200
    assert sign_in(Client(), "ann", slip.password).status_code == 302


def test_teachers_cannot_reset_staff_passwords_through_a_class(world):
    world.classroom.students.add(world.admin)
    url = f"/classes/{world.classroom.pk}/students/{world.admin.pk}/password/"
    assert client_for(world.tara).post(url).status_code == 404


def test_guessing_is_slowed_down_without_locking_out_a_classmate(world):
    guesser = Client(REMOTE_ADDR="10.0.0.1")
    for _ in range(10):
        assert "correct username" in sign_in(guesser, "ann", "wrong").text
    assert "Too many wrong passwords" in sign_in(guesser, "ann", "a-good-password").text
    assert sign_in(guesser, "ben", "a-good-password").status_code == 302
    assert sign_in(Client(REMOTE_ADDR="10.0.0.2"), "ann", "a-good-password").status_code == 302


def test_made_up_proxy_headers_do_not_reset_the_count(world, settings):
    for number in range(10):
        sign_in(Client(), "ann", "wrong", headers={"x-forwarded-for": f"1.1.1.{number}"})
    assert "Too many" in sign_in(Client(), "ann", "wrong").text
    settings.BEHIND_PROXY = True
    for number in range(10):
        sign_in(Client(), "ben", "wrong", headers={"x-forwarded-for": f"9.9.9.{number}, 5.5.5.5"})
    assert "Too many" in sign_in(Client(), "ben", "wrong", headers={"x-forwarded-for": "5.5.5.5"}).text


def test_signing_in_never_redirects_to_another_site(world):
    data = {"username": "ann", "password": "a-good-password", "next": "https://evil.example/"}
    assert Client().post("/sign-in/", data)["Location"] == "/"


def test_staff_page(world):
    client = client_for(world.admin)
    [slip] = client.post("/staff/", {"names": "New Teacher"}).context["slips"]
    teacher = User.objects.get(username=slip.username)
    assert teacher.role == "teacher"
    client.post(f"/staff/{teacher.pk}/", {"action": "toggle"})
    assert sign_in(Client(), slip.username, slip.password).status_code == 200
    assert client.post(f"/staff/{world.admin.pk}/", {"action": "toggle"}).status_code == 404


def test_a_teachers_new_class_is_theirs(world):
    client = client_for(world.tara)
    client.post("/classes/new/", {"name": "11B"})
    assert "11B" in client.get("/classes/").text
    assert "already has a class" in client.post("/classes/new/", {"name": "11b"}).text


def test_adding_students_who_already_have_accounts(world):
    client = client_for(world.tara)
    url = f"/classes/{world.classroom.pk}/"
    client.post(url, {"action": "existing", "students": [world.outsider.pk]})
    assert world.outsider in world.classroom.students.all()
    client.post(url, {"action": "existing", "students": [world.stranger.pk]})
    assert world.stranger not in world.classroom.students.all()


def test_passwords_are_long_and_easy_to_read_out(world):
    _, slips = create_people(world.school, [f"P {n}" for n in range(50)], "student")
    assert all(re.fullmatch(r"([bcdfghjkmnp-tv-z2-9]{4}-){2}[bcdfghjkmnp-tv-z2-9]{4}", slip.password) for slip in slips)
    assert len({slip.password for slip in slips}) == 50


# --- Commands -----------------------------------------------------------------------------------


@pytest.mark.django_db
def test_create_school():
    out = StringIO()
    call_command("create_school", "Oakwood", admin="Maha Aziz", timezone="Asia/Karachi", stdout=out)
    password = re.search(r"Password: (\S+)", out.getvalue())[1]
    assert sign_in(Client(), "maha.aziz", password).status_code == 302
    with pytest.raises(CommandError, match="already exists"):
        call_command("create_school", "Oakwood", admin="Someone Else")
    with pytest.raises(CommandError, match="not a time zone"):
        call_command("create_school", "Elm", admin="Someone Else", timezone="Mars/Base")
    assert School.objects.count() == 1


@pytest.mark.django_db
def test_the_demo_school_works_and_only_goes_into_an_empty_database():
    call_command("seed_demo", stdout=StringIO())
    aiman = User.objects.get(username="aiman")
    assert "Get ready" in client_for(aiman).get("/my-exams/").text
    omar = client_for(User.objects.get(username="omar"))
    past = Assignment.objects.get(released_at__isnull=False)
    assert "Check the key" in omar.get(f"/set/{past.pk}/statistics/").text
    assert Sitting.objects.filter(to_mark__gt=0).exists()
    with pytest.raises(CommandError, match="already accounts"):
        call_command("seed_demo")


def test_the_closing_command(world):
    from sittings import services

    services.start(world.assignment, world.ann)
    world.clock.forward(hours=1)
    out = StringIO()
    call_command("close_expired_sittings", stdout=out)
    call_command("close_expired_sittings", stdout=out)
    assert out.getvalue() == "Closed 1.\n"
