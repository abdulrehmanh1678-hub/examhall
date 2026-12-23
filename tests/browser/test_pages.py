"""Teacher pages in a browser, and every page on a phone."""

import pytest
from playwright.sync_api import expect

from sittings import services
from sittings.models import Sitting

from ..conftest import item, right_value

pytestmark = pytest.mark.django_db(transaction=True)


def test_writing_a_question_shows_only_what_its_kind_needs(world, visit):
    page = visit(world.tara, f"/banks/{world.bank.pk}/questions/new/")
    expect(page.get_by_label("Option A", exact=True)).to_be_visible()
    page.get_by_label("Number", exact=True).check()
    expect(page.get_by_label("Option A", exact=True)).to_be_hidden()
    page.get_by_label("Question", exact=True).fill("How many legs does a spider have?")
    page.get_by_label("Right answer").fill("8")
    page.get_by_role("button", name="Save question").click()
    expect(page.get_by_text("How many legs does a spider have?")).to_be_visible()


def test_the_class_list_updates_by_itself(world, visit):
    page = visit(world.tara, f"/set/{world.assignment.pk}/")
    expect(page.locator("#roster")).to_contain_text("0 sitting now")
    services.start(world.assignment, world.ann)
    expect(page.locator("#roster")).to_contain_text("1 sitting now", timeout=12_000)


def test_nothing_is_cut_off_on_a_phone(world, visit):
    from datetime import timedelta

    sitting = services.start(world.assignment, world.ann)
    services.save_answers(sitting.pk, [item(question, right_value(question)) for question in world.questions.values()])
    student = visit(world.ann, f"/sitting/{sitting.pk}/", viewport={"width": 360, "height": 740})
    narrow = {"viewport": {"width": 360, "height": 740}}
    pages = [(student, [f"/sitting/{sitting.pk}/", "/my-exams/", "/password/"])]
    teacher = visit(world.admin, "/teaching/", **narrow)
    exam, given, bank = world.exam.pk, world.assignment.pk, world.bank.pk
    pages.append(
        (
            teacher,
            [
                "/teaching/", "/exams/", "/exams/new/", f"/exams/{exam}/", f"/exams/{exam}/preview/", "/banks/",
                f"/banks/{bank}/", f"/banks/{bank}/questions/new/", "/classes/", f"/classes/{world.classroom.pk}/",
                "/staff/", f"/set/{given}/", f"/scripts/{sitting.pk}/",
            ],
        )
    )  # fmt: skip
    wide = []
    for page, paths in pages:
        for path in paths:
            page.goto(path)
            if page.evaluate("document.documentElement.scrollWidth > window.innerWidth"):
                wide.append(path)
    services.submit(sitting.pk)
    Sitting.objects.filter(pk=sitting.pk).update(submitted_at=sitting.started_at + timedelta(minutes=1))
    for path in [f"/set/{given}/marking/", f"/set/{given}/marking/{world.questions['written'].pk}/",
                 f"/set/{given}/statistics/", f"/scripts/{sitting.pk}/"]:  # fmt: skip
        teacher.goto(path)
        if teacher.evaluate("document.documentElement.scrollWidth > window.innerWidth"):
            wide.append(path)
    assert not wide
