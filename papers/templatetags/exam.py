from decimal import Decimal

from django import template

register = template.Library()


@register.filter
def num(value):
    """5.00 → 5, 2.50 → 2.5"""
    if value is None:
        return "–"
    text = f"{Decimal(value):f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


@register.filter
def count(value, noun):
    """3|count:"question" → 3 questions. For other plurals, give both: "class,classes"."""
    one, _, many = noun.partition(",")
    return f"{value} {one if value == 1 else many or one + 's'}"


@register.filter
def times(value, factor):
    return float(value) * float(factor)


@register.filter
def letter(index):
    return "ABCDEFGH"[int(index)]
