"""What the marks say about the class and about the questions."""

from dataclasses import dataclass, field
from math import sqrt
from statistics import mean, median, pstdev

from papers.questions import CHOICE_KINDS, Kind

from .models import Answer

# Below this many students the discrimination figure is mostly noise.
MIN_FOR_DISCRIMINATION = 10


def correlation(xs, ys):
    """Pearson's r, or None when either side never varies."""
    if len(xs) < 2:
        return None
    spread = pstdev(xs) * pstdev(ys)
    if spread < 1e-9:
        return None
    mean_x, mean_y = mean(xs), mean(ys)
    return mean((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True)) / spread


@dataclass
class QuestionStats:
    question: object
    number: int
    answered: int
    blank: int
    facility: float | None
    discrimination: float | None
    papers: int = 0
    favourite: str = ""  # a wrong option that most of the strongest students chose
    options: list = field(default_factory=list)

    @property
    def key_looks_wrong(self):
        if self.question.voided:
            return False
        # Chance alone gives a small class figures below zero, so ask for more than twice the usual wobble.
        return bool(self.favourite) or (
            self.discrimination is not None and self.discrimination < -2 / sqrt(self.papers)
        )

    @property
    def percent(self):
        return None if self.facility is None else round(self.facility * 100)

    @property
    def note(self):
        """The one thing a teacher should look at, if there is one."""
        if self.question.voided:
            return "Left out: everyone gets full marks."
        if self.favourite:
            return f"Most of the strongest students chose “{self.favourite}”, which the key calls wrong. Check the key."
        if self.key_looks_wrong:
            return "Students who did well overall did worse here. Check the key."
        if self.facility is None:
            return ""
        if self.facility < 0.3:
            return "Few students got this. Worth teaching again."
        if self.discrimination is not None and self.discrimination < 0.1 and self.facility < 0.9:
            return "It didn't tell strong and weak students apart. Is the wording clear?"
        return ""


@dataclass
class ClassStats:
    sat: int
    mean: float | None
    median: float | None
    highest: float | None
    lowest: float | None
    bands: list
    questions: list


def band_shapes(bands, height=110, base=140):
    """Where to draw the histogram's bars. Worked out here because the pages allow no inline styles."""
    tallest = max([*bands, 1])
    shapes = []
    for index, size in enumerate(bands):
        bar = round(height * size / tallest)
        shapes.append(
            {
                "count": size,
                "label": f"{index * 10}–{index * 10 + (9 if index < 9 else 10)}%",
                "x": index * 64 + 4,
                "middle": index * 64 + 32,
                "y": base - bar,
                "height": bar,
                "label_y": base - bar - 6,
            }
        )
    return shapes


def strongest_favourite(question, chosen, rest):
    """The wrong option that more than half of the top third agree on, if there is one.

    ``chosen`` and ``rest`` map a sitting to its answer and to its marks on every other question.
    """
    ranked = sorted(rest, key=lambda pk: -rest[pk])
    top = [chosen.get(pk) for pk in ranked[: max(4, len(ranked) // 3)]]
    for option in question.spec["options"]:
        if not option["correct"] and top.count(option["id"]) * 2 > len(top):
            return option["text"]
    return ""


def for_assignment(assignment):
    sittings = list(assignment.sittings.exclude(submitted_at=None))
    percents = [float(sitting.percent) for sitting in sittings if sitting.percent is not None and not sitting.to_mark]
    bands = [0] * 10
    for percent in percents:
        bands[min(9, int(percent // 10))] += 1

    marks = {}
    values = {}
    for answer in Answer.objects.filter(sitting__in=sittings):
        marks.setdefault(answer.question_id, {})[answer.sitting_id] = answer.marks
        values.setdefault(answer.question_id, {})[answer.sitting_id] = answer.value

    complete = [sitting for sitting in sittings if not sitting.to_mark]
    totals = {
        sitting.pk: float(sum(by_sitting.get(sitting.pk) or 0 for by_sitting in marks.values())) for sitting in complete
    }

    questions = []
    for number, question in enumerate(assignment.exam.questions.all(), start=1):
        chosen = values.get(question.pk, {})
        given = list(chosen.values())
        scores = {pk: float(value) for pk, value in marks.get(question.pk, {}).items() if value is not None}
        both = [pk for pk in totals if pk in scores]
        discrimination, favourite = None, ""
        if len(both) >= MIN_FOR_DISCRIMINATION and not question.voided:
            # Take the question out of the total first, or every question would agree with itself.
            rest = {pk: totals[pk] - scores[pk] for pk in both}
            discrimination = correlation([scores[pk] for pk in both], list(rest.values()))
            if question.kind == Kind.SINGLE:
                favourite = strongest_favourite(question, chosen, rest)
        options = []
        if question.kind in CHOICE_KINDS:
            for option in question.spec["options"]:
                count = sum(
                    option["id"] == value or (isinstance(value, list) and option["id"] in value) for value in given
                )
                options.append({**option, "count": count, "percent": round(100 * count / len(given)) if given else 0})
        blank = sum(value in (None, "", []) for value in given)
        questions.append(
            QuestionStats(
                question=question,
                number=number,
                answered=len(given) - blank,
                blank=blank,
                facility=max(0.0, mean(scores.values()) / float(question.marks)) if scores else None,
                discrimination=discrimination,
                papers=len(both),
                favourite=favourite,
                options=options,
            )
        )
    return ClassStats(
        sat=len(sittings),
        mean=mean(percents) if percents else None,
        median=median(percents) if percents else None,
        highest=max(percents, default=None),
        lowest=min(percents, default=None),
        bands=bands,
        questions=questions,
    )
