"""Answers survive retries, reordering, second tabs and the end of time."""

import pytest

from sittings import services

from .conftest import client_for, item, right_value, save_one, wrong_value


@pytest.fixture
def sitting(world):
    return services.start(world.assignment, world.ann)


def value_of(sitting, question):
    return sitting.answers.get(question=question).value


def test_answers_come_back_after_a_reload(world, sitting):
    for q in world.questions.values():
        assert save_one(sitting, q, right_value(q))["status"] == "saved"
    page = client_for(world.ann).get(f"/sitting/{sitting.pk}/")
    shown = {question["id"]: question["value"] for question in page.context["paper"]}
    assert shown == {q.pk: right_value(q) for q in world.questions.values()}
    assert page.text.count(" checked") == 3
    assert "An essay</textarea>" in page.text


def test_the_same_save_twice_is_one_save(world, sitting):
    q = world.questions["short"]
    first = save_one(sitting, q, "x")
    assert save_one(sitting, q, "x") == first == {"status": "saved", "version": 1}


def test_a_slow_old_save_cannot_undo_a_newer_one(world, sitting):
    q = world.questions["short"]
    save_one(sitting, q, "new", seq=2)
    assert save_one(sitting, q, "old", seq=1)["status"] == "stale"
    assert value_of(sitting, q) == "new"


def test_typing_on_after_a_lost_reply_is_not_a_conflict(world, sitting):
    q = world.questions["short"]
    save_one(sitting, q, "ph", seq=1, base=0)  # stored, but suppose the reply never arrived
    assert save_one(sitting, q, "photo", seq=2, base=0)["status"] == "saved"
    assert value_of(sitting, q) == "photo"


def test_two_tabs_do_not_silently_overwrite_each_other(world, sitting):
    q = world.questions["short"]
    save_one(sitting, q, "from one", writer="one")
    clash = save_one(sitting, q, "from two", writer="two", base=0)
    assert clash == {"status": "conflict", "version": 1, "value": "from one"}
    assert value_of(sitting, q) == "from one"
    # Having seen the other version, the second tab may replace it.
    assert save_one(sitting, q, "from two", writer="two", seq=2, base=1)["status"] == "saved"
    assert save_one(sitting, q, "from two", writer="three", base=0)["status"] == "saved"
    assert "two tabs" in " ".join(sitting.events.values_list("text", flat=True))


def test_an_answer_can_be_cleared(world, sitting):
    q = world.questions["single"]
    save_one(sitting, q, right_value(q))
    save_one(sitting, q, None, seq=2)
    assert value_of(sitting, q) is None
    assert services.submit(sitting.pk).answers.get(question=q).verdict == "blank"


def test_one_bad_answer_does_not_sink_the_batch(world, sitting):
    short, single = world.questions["short"], world.questions["single"]
    other = world.bank_questions[0]
    _, results = services.save_answers(
        sitting.pk, [item(single, "made-up"), item(short, "kept"), {**item(short, "x"), "question": other.pk + 999}]
    )
    assert results[single.pk]["status"] == "invalid"
    assert results[short.pk]["status"] == "saved"
    assert results[other.pk + 999] == {"status": "invalid"}


def test_nothing_is_kept_after_handing_in(world, sitting):
    q = world.questions["short"]
    services.submit(sitting.pk)
    assert save_one(sitting, q, "one more thing")["status"] == "closed"
    assert value_of(sitting, q) is None
    assert sitting.answers.get(question=q).late_at is None


def test_a_late_answer_counts_only_if_the_teacher_says_so(world, sitting):
    q = world.questions["short"]
    save_one(sitting, q, "respiration")
    world.clock.forward(minutes=40)
    assert save_one(sitting, q, "photosynthesis", seq=2)["status"] == "late"
    sitting.refresh_from_db()
    assert (sitting.score, sitting.to_mark) == (0, 1)
    assert "1 answer reached the school after time was up" in client_for(world.ann).get(f"/sitting/{sitting.pk}/").text

    teacher = client_for(world.tara)
    assert "Count this answer" in teacher.get(f"/scripts/{sitting.pk}/").text
    answer = sitting.answers.get(question=q)
    teacher.post(f"/scripts/{sitting.pk}/answers/{answer.pk}/", {"action": "accept_late"})
    sitting.refresh_from_db()
    assert (sitting.score, sitting.to_mark) == (1, 0)
    assert value_of(sitting, q) == "photosynthesis"


def test_a_new_answer_after_opening_again_replaces_the_late_one(world, sitting):
    q = world.questions["short"]
    world.clock.forward(minutes=40)
    save_one(sitting, q, "late")
    services.add_time(world.assignment, world.ann, 10, world.tara)
    save_one(sitting, q, "photosynthesis", seq=2)
    answer = sitting.answers.get(question=q)
    assert (answer.value, answer.late_at) == ("photosynthesis", None)


def test_late_answers_stop_once_results_are_out(world, sitting):
    world.clock.forward(hours=3)
    services.close_expired()
    services.release(world.assignment, "full")
    assert save_one(sitting, world.questions["short"], "photosynthesis")["status"] == "closed"


# --- Over HTTP ----------------------------------------------------------------------------------


def post(client, sitting, body):
    return client.post(f"/sitting/{sitting.pk}/save/", body, content_type="application/json")


@pytest.mark.parametrize(
    "body",
    [
        "not json",
        "[]",
        "{}",
        '{"items": 5}',
        '{"items": [5]}',
        '{"items": [{"question": 1}]}',
        '{"items": [{"question": true, "seq": 1, "base": 0, "writer": "a"}]}',
        '{"items": [{"question": 1, "seq": -1, "base": 0, "writer": "a"}]}',
        '{"items": [{"question": 1, "seq": 9007199254740992, "base": 0, "writer": "a"}]}',
        '{"items": [{"question": 1, "seq": 1, "base": 0, "writer": ""}]}',
        '{"items": [{"question": 1, "seq": 1, "base": 0, "writer": "\\u0000"}]}',
        "[" * 100_000,
    ],
)
def test_malformed_saves_get_a_clear_no(world, sitting, body):
    assert post(client_for(world.ann), sitting, body).status_code == 400


def test_an_oversized_save_is_refused(world, sitting):
    assert post(client_for(world.ann), sitting, '{"items": [], "x": "' + "x" * 1_000_001 + '"}').status_code == 413


def test_signed_out_saves_say_so_in_json(client, sitting):
    reply = post(client, sitting, {"items": []})
    assert reply.status_code == 401
    assert reply.json() == {"error": "signed_out"}


def test_saves_need_the_csrf_token(world, sitting):
    from django.test import Client

    client = Client(enforce_csrf_checks=True)
    client.force_login(world.ann)
    assert post(client, sitting, {"items": []}).status_code == 403


def test_replies_never_say_whether_an_answer_is_right(world, sitting):
    q = world.questions["single"]
    client = client_for(world.ann)
    good = post(client, sitting, {"items": [item(q, right_value(q), seq=1)]})
    bad = post(client, sitting, {"items": [item(q, wrong_value(q), seq=2)]})
    assert good.json()["results"] == {str(q.pk): {"status": "saved", "version": 1}}
    assert bad.json()["results"] == {str(q.pk): {"status": "saved", "version": 2}}


def test_handing_in_shows_no_marks(world, sitting):
    client = client_for(world.ann)
    reply = client.post(f"/sitting/{sitting.pk}/submit/", {}, content_type="application/json")
    assert reply.json() == {"open": False, "remainingMs": 0}
    page = client.get(f"/sitting/{sitting.pk}/")
    assert "Your exam is handed in" in page.text
    assert "score" not in page.text
