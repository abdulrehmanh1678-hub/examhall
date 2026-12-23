import json
import re
from datetime import timedelta

import pytest
from django.utils import timezone
from playwright.sync_api import expect

from papers.questions import normalise_text
from sittings.models import Sitting

pytestmark = pytest.mark.django_db(transaction=True)

SAVED = "All answers saved"


def begin(visit, world, **options):
    page = visit(world.ann, f"/my-exams/{world.assignment.pk}/", **options)
    page.get_by_role("button", name="Start the exam").click()
    expect(page.locator("#save-status")).to_have_text(SAVED)
    return page, Sitting.objects.get()


def box(page, question):
    return page.locator(f'[name="q{question.pk}"]')


def option(page, question, text):
    return page.locator(f"#q{question.pk} .option", has_text=text)


def seconds_left(page):
    minutes, seconds = page.locator("#timer").inner_text().split(":")
    return int(minutes) * 60 + int(seconds)


def stored(sitting, question):
    answer = sitting.answers.filter(question=question).first()
    return answer and answer.value


def end_in(sitting, seconds):
    Sitting.objects.filter(pk=sitting.pk).update(deadline=timezone.now() + timedelta(seconds=seconds))


def test_sitting_an_exam_from_start_to_result(world, visit):
    page, sitting = begin(visit, world)
    option(page, world.questions["single"], "KEY right").click()
    option(page, world.questions["multi"], "KEY a").click()
    option(page, world.questions["multi"], "KEY b").click()
    box(page, world.questions["numeric"]).fill("12,5")
    box(page, world.questions["short"]).fill("photosynthesis")
    page.get_by_label("Check this again later").last.check()
    expect(page.locator(".dot.is-filled")).to_have_count(4)
    expect(page.locator("#save-status")).to_have_text(SAVED)

    page.get_by_role("button", name="Hand in").click()
    expect(page.locator("#hand-in-text")).to_contain_text("1 question has no answer and 1 is marked to check")
    page.locator("#confirm-hand-in").click()
    expect(page.get_by_role("heading", name="Your exam is handed in")).to_be_visible()
    sitting.refresh_from_db()
    assert (sitting.score, sitting.ended_by) == (6, "student")
    assert page.evaluate("Object.keys(localStorage).length") == 0


def test_a_refresh_keeps_the_answers_and_gives_no_time(world, visit):
    page, sitting = begin(visit, world)
    box(page, world.questions["written"]).fill("Half an essay")
    option(page, world.questions["single"], "wrong one").click()
    page.get_by_label("Check this again later").first.check()
    Sitting.objects.filter(pk=sitting.pk).update(deadline=sitting.deadline - timedelta(minutes=10))
    page.reload()
    expect(box(page, world.questions["written"])).to_have_value("Half an essay")
    expect(option(page, world.questions["single"], "wrong one").locator("input")).to_be_checked()
    expect(page.get_by_label("Check this again later").first).to_be_checked()
    expect(page.locator("#timer")).to_have_text(re.compile(r"^(20:00|19:\d\d)$"))


@pytest.mark.parametrize("shift", ["-86400000", "86400000"])
def test_changing_the_computers_clock_changes_nothing(world, visit, shift):
    page, sitting = begin(visit, world)
    before = seconds_left(page)
    page.evaluate(f"const real = Date.now; Date.now = () => real() + ({shift})")
    page.wait_for_timeout(1500)
    assert 0 < before - seconds_left(page) <= 4
    end_in(sitting, -10)
    box(page, world.questions["short"]).fill("photosynthesis")
    expect(page.get_by_role("heading", name="Time ran out")).to_be_visible(timeout=15_000)
    assert stored(sitting, world.questions["short"]) is None


def test_losing_the_connection_loses_no_answers(world, visit):
    page, sitting = begin(visit, world)
    page.context.set_offline(True)
    box(page, world.questions["short"]).fill("photosynthesis")
    option(page, world.questions["single"], "KEY right").click()
    expect(page.locator("#save-status")).to_contain_text("2 answers are kept on this computer")
    assert stored(sitting, world.questions["short"]) is None
    page.get_by_role("button", name="Hand in").click()
    page.locator("#confirm-hand-in").click()
    expect(page.locator("#hand-in-problem")).to_contain_text("nothing was handed in")
    page.get_by_role("button", name="Keep working").click()

    page.context.set_offline(False)
    expect(page.locator("#save-status")).to_have_text(SAVED, timeout=20_000)
    assert stored(sitting, world.questions["short"]) == "photosynthesis"
    assert stored(sitting, world.questions["single"])


def test_closing_the_page_while_offline_and_coming_back(world, visit):
    page, sitting = begin(visit, world)
    context = page.context
    # Only this address fails, so the page itself can still be opened again.
    context.route("**/save/", lambda route: route.abort())
    box(page, world.questions["written"]).fill("Written with no connection")
    expect(page.locator("#save-status")).to_contain_text("1 answer is kept")
    page.close(run_before_unload=False)
    assert stored(sitting, world.questions["written"]) is None

    context.unroute("**/save/")
    again = visit(path=f"/sitting/{sitting.pk}/", context=context)
    expect(box(again, world.questions["written"])).to_have_value("Written with no connection")
    expect(again.locator("#save-status")).to_have_text(SAVED)
    assert stored(sitting, world.questions["written"]) == "Written with no connection"


def test_the_page_finishes_by_itself_when_time_runs_out(world, visit):
    page, sitting = begin(visit, world)
    end_in(sitting, 4)
    page.reload()
    box(page, world.questions["short"]).fill("photosynthesis")
    expect(page.get_by_role("dialog", name="Time is up")).to_be_visible(timeout=8_000)
    expect(page.get_by_role("heading", name="Time ran out")).to_be_visible(timeout=15_000)
    sitting.refresh_from_db()
    assert (sitting.ended_by, sitting.score) == ("clock", 1)


def test_answers_held_up_until_after_the_end_are_kept_for_the_teacher(world, visit):
    page, sitting = begin(visit, world)
    end_in(sitting, 4)
    page.reload()
    expect(page.locator("#save-status")).to_have_text(SAVED)
    page.context.set_offline(True)
    box(page, world.questions["short"]).fill("photosynthesis")
    expect(page.locator("#time-up-text")).to_contain_text("1 answer hasn't reached the school", timeout=10_000)
    page.wait_for_timeout(6000)  # past the few seconds of grace
    page.context.set_offline(False)
    expect(page.get_by_text("reached the school after time was up")).to_be_visible(timeout=25_000)
    answer = sitting.answers.get(question=world.questions["short"])
    assert (answer.value, answer.late_value) == (None, "photosynthesis")

    teacher = visit(world.tara, f"/scripts/{sitting.pk}/")
    teacher.get_by_role("button", name="Count this answer").click()
    expect(teacher.locator(".score")).to_contain_text("1 / 10")


def test_more_time_reaches_a_student_whose_time_just_ran_out(world, visit):
    from sittings import services

    page, sitting = begin(visit, world)
    end_in(sitting, 2)
    page.reload()
    expect(page.get_by_role("dialog", name="Time is up")).to_be_visible(timeout=8_000)
    services.add_time(world.assignment, world.ann, 5, world.tara)
    expect(page.get_by_role("dialog", name="Time is up")).to_be_hidden(timeout=8_000)
    box(page, world.questions["short"]).fill("photosynthesis")
    expect(page.locator("#save-status")).to_have_text(SAVED)
    assert stored(sitting, world.questions["short"]) == "photosynthesis"


def test_two_tabs(world, visit):
    page, sitting = begin(visit, world)
    second = visit(path=f"/sitting/{sitting.pk}/", context=page.context)
    question = world.questions["short"]
    box(page, question).fill("first tab")
    expect(page.locator("#save-status")).to_have_text(SAVED)
    page.wait_for_timeout(1000)
    box(second, question).fill("second tab")
    note = second.locator(f"#conflict-{question.pk}")
    expect(note).to_be_visible()
    expect(box(second, question)).to_have_value("first tab")
    note.get_by_role("button").click()
    expect(box(second, question)).to_have_value("second tab")
    second.wait_for_timeout(1000)
    assert stored(sitting, question) == "second tab"


def test_signing_in_again_elsewhere_saves_what_was_waiting(world, visit):
    page, sitting = begin(visit, world)
    page.context.clear_cookies()
    box(page, world.questions["short"]).fill("photosynthesis")
    expect(page.locator("#save-status")).to_contain_text("signed out")
    visit(world.ann, "/my-exams/", context=page.context)
    expect(page.locator("#save-status")).to_have_text(SAVED, timeout=20_000)
    assert stored(sitting, world.questions["short"]) == "photosynthesis"


def test_nothing_the_browser_receives_gives_the_answers_away(world, visit):
    for question in world.questions.values():
        question.explanation = "LEAK"
        if question.kind == "numeric":
            question.spec.update(answer="81234.5")
        if question.kind == "short":
            question.spec["accepted"] = ["LEAK"]
        if question.kind == "written":
            question.spec["guide"] = "LEAK"
        question.save()
    page = visit(world.ann, f"/my-exams/{world.assignment.pk}/")
    received = []

    def keep(response):
        if response.status == 200 and "/static/" not in response.url:
            received.append(response)

    page.on("response", keep)
    page.get_by_role("button", name="Start the exam").click()
    for text in ("wrong one", "KEY right"):
        option(page, world.questions["single"], text).click()
        page.wait_for_timeout(300)
    box(page, world.questions["short"]).fill("guess")
    expect(page.locator("#save-status")).to_have_text(SAVED)
    page.wait_for_timeout(1000)
    sent = "\n".join(response.text() for response in received)
    assert len(received) >= 3
    assert "KEY right" in sent, "the options themselves are there"
    for secret in ("LEAK", "81234.5", '"correct"', "is_correct", "verdict"):
        assert secret not in sent
    statuses = {json.dumps(r.json()["results"]) for r in received if r.url.endswith("/save/")}
    assert all("right" not in normalise_text(status) for status in statuses)


def test_the_whole_exam_works_from_the_keyboard(world, visit):
    page, sitting = begin(visit, world)
    page.locator(f"#q{world.questions['single'].pk} input[type=radio]").first.focus()
    page.keyboard.press("Space")
    page.keyboard.press("ArrowDown")
    expect(page.locator("#save-status")).to_have_text(SAVED)
    page.locator("#open-hand-in").focus()
    page.keyboard.press("Enter")
    # A second Enter by mistake goes back to the paper.
    expect(page.get_by_role("button", name="Keep working")).to_be_focused()
    page.keyboard.press("Shift+Tab")
    expect(page.locator("#confirm-hand-in")).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", name="Your exam is handed in")).to_be_visible()
    assert stored(sitting, world.questions["single"])
