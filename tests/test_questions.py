"""Keys, what students may see, and marking."""

import json
import random
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.core.exceptions import ValidationError

from papers.questions import clean_spec, clean_value, mark, normalise_text, parse_number, student_view

from .conftest import options


def question(kind, spec, marks="2", **more):
    return SimpleNamespace(
        pk=1, kind=kind, text="Q", marks=Decimal(marks), spec=clean_spec(kind, spec), voided=False, **more
    )


def ids(q, *texts):
    return [option["id"] for option in q.spec["options"] if option["text"] in texts]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("12", "12"),
        (" 12.50 ", "12.50"),
        ("+3", "3"),
        ("-4.5", "-4.5"),
        ("−4.5", "-4.5"),
        (".5", "0.5"),
        ("7.", "7"),
        ("1,234", "1234"),
        ("1,234,567.8", "1234567.8"),
        ("3,14", "3.14"),
        ("1 000", "1000"),
        ("3/4", "0.75"),
        ("-1/4", "-0.25"),
        ("6.02e23", "6.02E+23"),
        ("6.02 x 10^23", "6.02E+23"),
        ("6.02×10^-3", "0.00602"),
        ("١٢", "12"),
        ("１２", "12"),
    ],
)
def test_numbers_are_read_the_way_people_write_them(text, expected):
    assert parse_number(text) == Decimal(expected)


@pytest.mark.parametrize(
    "text",
    ["", "abc", "about 9", "1/0", "1/2/3", "1,2,3", "12,34,56", "nan", "Infinity", "1e9999", "--4", "0x1f", "5 or 6"],
)
def test_unclear_numbers_are_not_guessed_at(text):
    assert parse_number(text) is None


def test_the_unit_may_be_written_after_the_number():
    assert parse_number("75 km/h", "km/h") == 75
    assert parse_number("3 M/S²", "m/s²") == 3
    assert parse_number("75 miles", "km/h") is None


@pytest.mark.parametrize("text", ["Photosynthesis", "  photosynthesis. ", "PHOTOSYNTHESIS", "photo\u0301synthesis"])
def test_short_answers_ignore_what_is_not_knowledge(text):
    assert normalise_text(text) == "photosynthesis"


def test_other_scripts_survive_normalising():
    assert normalise_text("  لاہور۔ ") == "لاہور"
    assert normalise_text("Straße") == "strasse"


def test_single():
    q = question("single", options("a", "b", "c", right=[1]))
    assert mark(q, ids(q, "b")[0]).marks == 2
    assert mark(q, ids(q, "a")[0]) == mark(q, ids(q, "c")[0])
    assert mark(q, ids(q, "a")[0]).marks == 0
    assert mark(q, None).verdict == "blank"


def test_negative_marking_touches_wrong_options_but_never_blanks():
    q = question("single", options("a", "b"))
    assert mark(q, ids(q, "b")[0], penalty_percent=25).marks == Decimal("-0.5")
    assert mark(q, None, penalty_percent=25).marks == 0
    assert mark(q, ids(q, "a")[0], penalty_percent=25).marks == 2
    n = question("numeric", {"answer": "5"})
    assert mark(n, "6", penalty_percent=25).marks == 0


@pytest.mark.parametrize(
    ("chosen", "marks", "verdict"),
    [("ab", 3, "right"), ("a", "1.5", "part"), ("abc", "1.5", "part"), ("ac", 0, "wrong"), ("cd", 0, "wrong")],
)
def test_several_right_options_with_part_marks(chosen, marks, verdict):
    q = question("multi", options("a", "b", "c", "d", right=[0, 1], partial=True), marks="3")
    result = mark(q, ids(q, *chosen))
    assert (result.marks, result.verdict) == (Decimal(marks), verdict)


def test_ticking_everything_earns_nothing_extra():
    q = question("multi", options("a", "b", "c", "d", right=[0, 1], partial=True))
    assert mark(q, ids(q, *"abcd")).marks == 0


def test_several_right_options_all_or_nothing():
    q = question("multi", options("a", "b", "c", right=[0, 1]))
    assert mark(q, ids(q, "a")).marks == 0
    assert mark(q, ids(q, "a", "b")).marks == 2


def test_numeric_tolerance_includes_its_edges():
    q = question("numeric", {"answer": "9.8", "tolerance": "0.1", "unit": "m/s"})
    for value, verdict in [("9.7", "right"), ("9.9 m/s", "right"), ("9.91", "wrong"), ("9,8", "right")]:
        assert mark(q, value).verdict == verdict, value


def test_a_number_that_cannot_be_read_goes_to_a_person():
    q = question("numeric", {"answer": "9.8"})
    result = mark(q, "roughly 9.8")
    assert (result.verdict, result.marks) == ("review", None)


def test_unmatched_short_answers_and_all_written_ones_go_to_a_person():
    short = question("short", {"accepted": ["mitochondria", "mitochondrion"]})
    assert mark(short, "Mitochondrion").marks == 2
    assert mark(short, "mitocondria").verdict == "review"
    written = question("written", {"guide": ""})
    assert mark(written, "anything").verdict == "review"
    assert mark(written, None).marks == 0


def test_capitals_can_matter():
    q = question("short", {"accepted": ["Na"], "case_sensitive": True})
    assert mark(q, "Na").verdict == "right"
    assert mark(q, "NA").verdict == "review"


def test_a_question_left_out_gives_everyone_full_marks():
    q = question("single", options("a", "b"))
    q.voided = True
    assert mark(q, None).marks == mark(q, ids(q, "b")[0]).marks == 2


@pytest.mark.parametrize(
    ("kind", "spec", "message"),
    [
        ("single", options("a"), "at least 2"),
        ("single", options("a", "a"), "the same"),
        ("single", options("a", "b", right=[]), "exactly one"),
        ("single", options("a", "b", right=[0, 1]), "exactly one"),
        ("multi", options("a", "b", right=[]), "at least one"),
        ("single", options("a", "b", "", right=[2]), "empty option"),
        ("single", options(*"abcdefghi"), "at most 8"),
        ("numeric", {"answer": "ten"}, "has to be a number"),
        ("numeric", {"answer": "10", "tolerance": "-1"}, "negative"),
        ("short", {"accepted": ["", " "]}, "at least one"),
        ("essay", {}, "Unknown kind"),
    ],
)
def test_broken_keys_are_refused(kind, spec, message):
    with pytest.raises(ValidationError, match=message):
        clean_spec(kind, spec)


def test_option_ids_say_nothing_about_order_or_correctness():
    first = clean_spec("single", options("a", "b", "c"))["options"]
    again = clean_spec("single", options("a", "b", "c"))["options"]
    assert {o["id"] for o in first}.isdisjoint(o["id"] for o in again)
    assert clean_spec("single", {"options": first})["options"] == first


KEYS = {
    "single": options("SECRETLY this", "b"),
    "multi": options("a", "b", right=[1], partial=True),
    "numeric": {"answer": "777.25", "tolerance": "0.125", "unit": "cm"},
    "short": {"accepted": ["SECRET word"]},
    "written": {"guide": "SECRET guide"},
}


@pytest.mark.parametrize("kind", KEYS)
def test_students_are_sent_only_named_fields(kind):
    q = question(kind, KEYS[kind], explanation="SECRET because", topic="SECRET topic")
    q.spec["added_later"] = "SECRET"
    view = student_view(q, random.Random(1))
    allowed = {"id", "kind", "text", "marks", "options", "unit"}
    assert set(view) <= allowed
    assert all(set(option) == {"id", "text"} for option in view.get("options", []))
    sent = json.dumps(view, default=str)
    for secret in ["SECRET ", "777.25", "0.125", "correct", "partial", "tolerance", "added_later"]:
        assert secret not in sent


@pytest.mark.parametrize(
    ("kind", "value"),
    [
        ("single", "nope"),
        ("single", ["a"]),
        ("single", 5),
        ("multi", "nope"),
        ("multi", ["nope"]),
        ("multi", [1]),
        ("numeric", "1" * 61),
        ("short", {"a": 1}),
        ("written", "x" * 20_001),
    ],
)
def test_impossible_answers_are_refused(kind, value):
    with pytest.raises(ValidationError):
        clean_value(question(kind, KEYS[kind]), value)


def test_answers_are_tidied_but_not_rewritten():
    multi = question("multi", options("a", "b", "c", right=[0]))
    a, _, c = (option["id"] for option in multi.spec["options"])
    assert clean_value(multi, [c, a, a]) == [a, c]
    assert clean_value(multi, []) is None
    written = question("written", {})
    assert clean_value(written, "  two\n lines ") == "  two\n lines "
    assert clean_value(written, "   ") is None
    assert clean_value(written, "a\x00b") == "ab"
