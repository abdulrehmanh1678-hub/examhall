"""The five kinds of question: what the teacher's key holds, what a student may see, and how marks are given.

A question keeps its key in a JSON field called ``spec``:

    single   {"options": [{"id", "text", "correct"}]}
    multi    {"options": [{"id", "text", "correct"}], "partial": bool}
    numeric  {"answer": "9.81", "tolerance": "0.05", "unit": "m/s²"}
    short    {"accepted": ["mitochondria", ...], "case_sensitive": bool}
    written  {"guide": "what earns the marks"}

Students only ever receive the output of :func:`student_view`, which copies named fields across one
by one. A new field in ``spec`` therefore stays hidden until somebody adds it there on purpose.
"""

import re
import secrets
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import models

ZERO = Decimal("0")
CENT = Decimal("0.01")

MIN_OPTIONS, MAX_OPTIONS = 2, 8
MAX_SHORT, MAX_NUMERIC, MAX_WRITTEN = 300, 60, 20_000


class Kind(models.TextChoices):
    SINGLE = "single", "One right option"
    MULTI = "multi", "Several right options"
    NUMERIC = "numeric", "Number"
    SHORT = "short", "Short answer"
    WRITTEN = "written", "Written answer"


CHOICE_KINDS = {Kind.SINGLE, Kind.MULTI}


class Verdict(models.TextChoices):
    BLANK = "blank", "No answer"
    RIGHT = "right", "Correct"
    PART = "part", "Partly correct"
    WRONG = "wrong", "Incorrect"
    REVIEW = "review", "To be marked"


@dataclass(frozen=True)
class Result:
    verdict: str
    marks: Decimal | None  # None until a teacher has marked it


# --- Keys ---------------------------------------------------------------------------------------


def new_option_id(used=()):
    """Random, so neither the id nor its order says which option was typed first or marked correct."""
    while True:
        option_id = secrets.token_hex(4)
        if option_id not in used:
            return option_id


def _text(value, limit, what):
    value = str(value or "").strip()
    if len(value) > limit:
        raise ValidationError(f"{what} can be at most {limit} characters.")
    return value


def _decimal(value, what):
    number = parse_number(str(value or ""))
    if number is None:
        raise ValidationError(f"{what} has to be a number.")
    return number


def clean_spec(kind, spec):
    """Check a key and return it in its stored form. Raises ValidationError with a message to show."""
    if kind in CHOICE_KINDS:
        options, used = [], set()
        for option in spec.get("options", []):
            text = _text(option.get("text"), 500, "An option")
            if not text:
                if option.get("correct"):
                    raise ValidationError("An empty option is marked as correct.")
                continue
            option_id = option.get("id") or ""
            if not re.fullmatch(r"[0-9a-f]{8}", option_id) or option_id in used:
                option_id = new_option_id(used)
            used.add(option_id)
            options.append({"id": option_id, "text": text, "correct": bool(option.get("correct"))})
        if len(options) < MIN_OPTIONS:
            raise ValidationError(f"Give at least {MIN_OPTIONS} options.")
        if len(options) > MAX_OPTIONS:
            raise ValidationError(f"Give at most {MAX_OPTIONS} options.")
        texts = [option["text"] for option in options]
        if len(set(texts)) != len(texts):
            raise ValidationError("Two options are the same.")
        right = sum(option["correct"] for option in options)
        if kind == Kind.SINGLE and right != 1:
            raise ValidationError("Mark exactly one option as correct.")
        if kind == Kind.MULTI and right < 1:
            raise ValidationError("Mark at least one option as correct.")
        cleaned = {"options": options}
        if kind == Kind.MULTI:
            cleaned["partial"] = bool(spec.get("partial"))
        return cleaned

    if kind == Kind.NUMERIC:
        answer = _decimal(spec.get("answer"), "The answer")
        tolerance = _decimal(spec.get("tolerance") or "0", "The tolerance")
        if tolerance < 0:
            raise ValidationError("The tolerance can't be negative.")
        return {
            "answer": str(answer),
            "tolerance": str(tolerance),
            "unit": _text(spec.get("unit"), 20, "The unit"),
        }

    if kind == Kind.SHORT:
        accepted = []
        for item in spec.get("accepted", []):
            text = _text(item, MAX_SHORT, "An accepted answer")
            if text and text not in accepted:
                accepted.append(text)
        if not accepted:
            raise ValidationError("Give at least one accepted answer.")
        return {"accepted": accepted, "case_sensitive": bool(spec.get("case_sensitive"))}

    if kind == Kind.WRITTEN:
        return {"guide": _text(spec.get("guide"), 4000, "The marking guide")}

    raise ValidationError("Unknown kind of question.")


# --- What a student receives --------------------------------------------------------------------


def student_view(question, rng=None):
    """Everything a student may know about a question before results are out, and nothing else."""
    view = {
        "id": question.pk,
        "kind": question.kind,
        "text": question.text,
        "marks": question.marks,
    }
    if question.kind in CHOICE_KINDS:
        options = [{"id": option["id"], "text": option["text"]} for option in question.spec["options"]]
        if rng is not None:
            rng.shuffle(options)
        view["options"] = options
    if question.kind == Kind.NUMERIC:
        view["unit"] = question.spec["unit"]
    return view


# --- What a student sends -----------------------------------------------------------------------


def clean_value(question, value):
    """Check an answer from the browser. ``None`` means the student cleared it."""
    kind = question.kind
    if value is None:
        return None
    if kind == Kind.MULTI:
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise ValidationError("Expected a list of options.")
        known = [option["id"] for option in question.spec["options"]]
        if any(item not in known for item in value):
            raise ValidationError("Unknown option.")
        return [option_id for option_id in known if option_id in value] or None
    if not isinstance(value, str):
        raise ValidationError("Expected text.")
    if kind == Kind.SINGLE:
        if value not in [option["id"] for option in question.spec["options"]]:
            raise ValidationError("Unknown option.")
        return value
    limit = {Kind.NUMERIC: MAX_NUMERIC, Kind.SHORT: MAX_SHORT, Kind.WRITTEN: MAX_WRITTEN}[kind]
    if len(value) > limit:
        raise ValidationError(f"At most {limit} characters.")
    # PostgreSQL can't store a null character in JSON.
    value = value.replace("\x00", "")
    return value if value.strip() else None


# --- Marking ------------------------------------------------------------------------------------

_NUMBER = re.compile(
    r"""(?P<sign>[+-]?)
        (?P<body>\d{1,3}(?:,\d{3})+(?:\.\d+)?   # 1,234.5
               | \d+,\d+                        # 3,14
               | \d+(?:\.\d*)?                  # 12  12.5  12.
               | \.\d+)                         # .5
        (?:(?:e|[x×*]10(?:\^|\*\*))(?P<exponent>[+-]?\d{1,3}))?""",
    re.VERBOSE | re.IGNORECASE,
)
_GROUPED = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?")


def parse_number(text, unit=""):
    """Read a number the way a person writes it, or return None if it can't be read for certain."""
    text = unicodedata.normalize("NFKC", text).strip()
    unit = unicodedata.normalize("NFKC", unit).strip()
    if unit and text.lower().endswith(unit.lower()):
        text = text[: -len(unit)]
    text = re.sub(r"\s+", "", text).replace("−", "-").replace("–", "-").replace("٫", ".")
    top, slash, bottom = text.partition("/")
    if slash:
        if "/" in bottom:
            return None
        above, below = parse_number(top), parse_number(bottom)
        if above is None or not below:
            return None
        return above / below
    match = _NUMBER.fullmatch(text)
    if not match:
        return None
    body = match["body"]
    body = body.replace(",", "") if _GROUPED.fullmatch(body) else body.replace(",", ".")
    try:
        return Decimal(f"{match['sign']}{body}E{match['exponent'] or 0}")
    except InvalidOperation:
        return None


def normalise_text(text, case_sensitive=False):
    """Ignore what isn't knowledge: spacing, accents, a full stop at the end and, usually, capitals."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(
        char
        for char in text
        if not (unicodedata.combining(char) and unicodedata.name(char, "").startswith("COMBINING"))
    )
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"\s+", " ", text).strip().strip(".,;:!?۔ ")
    return text if case_sensitive else text.casefold()


def _money(value):
    return value.quantize(CENT)


def mark(question, value, penalty_percent=0):
    """Mark one answer. The same answer to the same key always gets the same result."""
    full = question.marks
    if getattr(question, "voided", False):
        return Result(Verdict.RIGHT, _money(full))
    if value in (None, "", []):
        return Result(Verdict.BLANK, _money(ZERO))

    kind, spec = question.kind, question.spec
    if kind in CHOICE_KINDS:
        right = {option["id"] for option in spec["options"] if option["correct"]}
        chosen = {value} if kind == Kind.SINGLE else set(value)
        if chosen == right:
            return Result(Verdict.RIGHT, _money(full))
        if kind == Kind.MULTI and spec["partial"]:
            net = len(chosen & right) - len(chosen - right)
            if net > 0:
                return Result(Verdict.PART, _money(full * net / len(right)))
        return Result(Verdict.WRONG, _money(-full * Decimal(penalty_percent) / 100))

    if kind == Kind.NUMERIC:
        number = parse_number(value, spec["unit"])
        if number is None:
            # "about 9.8" may deserve the mark. A person decides, not a pattern.
            return Result(Verdict.REVIEW, None)
        close = abs(number - Decimal(spec["answer"])) <= Decimal(spec["tolerance"])
        return Result(Verdict.RIGHT, _money(full)) if close else Result(Verdict.WRONG, _money(ZERO))

    if kind == Kind.SHORT:
        sensitive = spec["case_sensitive"]
        given = normalise_text(value, sensitive)
        if given in {normalise_text(item, sensitive) for item in spec["accepted"]}:
            return Result(Verdict.RIGHT, _money(full))
        return Result(Verdict.REVIEW, None)

    return Result(Verdict.REVIEW, None)


# --- Words for people ---------------------------------------------------------------------------


def describe_value(question, value):
    """A student's answer as text."""
    if value in (None, "", []):
        return ""
    if question.kind in CHOICE_KINDS:
        chosen = {value} if isinstance(value, str) else set(value)
        return "; ".join(option["text"] for option in question.spec["options"] if option["id"] in chosen)
    return str(value)


def describe_key(question):
    """The right answer as text. For teachers, and for students once results are out."""
    spec = question.spec
    if question.kind in CHOICE_KINDS:
        return "; ".join(option["text"] for option in spec["options"] if option["correct"])
    if question.kind == Kind.NUMERIC:
        text = spec["answer"]
        if Decimal(spec["tolerance"]):
            text += f" ± {spec['tolerance']}"
        return f"{text} {spec['unit']}".strip()
    if question.kind == Kind.SHORT:
        return " / ".join(spec["accepted"])
    return spec["guide"]
