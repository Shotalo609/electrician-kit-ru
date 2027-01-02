#!/usr/bin/env python3
"""Сумма прописью для договоров и смет (рубли, копейки).

Пример:
  rubles_in_words(24000) -> "Двадцать четыре тысячи рублей 00 копеек"
"""
from __future__ import annotations

_UNITS_MALE = ("ноль", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять")
_UNITS_FEMALE = ("ноль", "одна", "две", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять")
_TEENS = (
    "десять", "одиннадцать", "двенадцать", "тринадцать", "четырнадцать",
    "пятнадцать", "шестнадцать", "семнадцать", "восемнадцать", "девятнадцать",
)
_TENS = ("", "", "двадцать", "тридцать", "сорок", "пятьдесят", "шестьдесят", "семьдесят", "восемьдесят", "девяносто")
_HUNDREDS = ("", "сто", "двести", "триста", "четыреста", "пятьсот", "шестьсот", "семьсот", "восемьсот", "девятьсот")

_RUBLES = ("рубль", "рубля", "рублей")
_KOPECKS = ("копейка", "копейки", "копеек")

# (делитель, формы слова, женский род счётной формы)
_SCALES = (
    (1_000_000_000, ("миллиард", "миллиарда", "миллиардов"), False),
    (1_000_000, ("миллион", "миллиона", "миллионов"), False),
    (1_000, ("тысяча", "тысячи", "тысяч"), True),
)


def _plural(count: int, forms: tuple[str, str, str]) -> str:
    """Форма слова для числа: 1 рубль, 2 рубля, 5 рублей."""
    count = abs(count) % 100
    if 11 <= count <= 19:
        return forms[2]
    count %= 10
    if count == 1:
        return forms[0]
    if 2 <= count <= 4:
        return forms[1]
    return forms[2]


def _triple_words(number: int, feminine: bool = False) -> list[str]:
    """Слова для числа 1..999."""
    words: list[str] = []
    hundreds, rest = divmod(number, 100)
    if hundreds:
        words.append(_HUNDREDS[hundreds])
    if 10 <= rest < 20:
        words.append(_TEENS[rest - 10])
    else:
        tens, units = divmod(rest, 10)
        if tens:
            words.append(_TENS[tens])
        if units:
            words.append((_UNITS_FEMALE if feminine else _UNITS_MALE)[units])
    return words


def _to_float(amount: object) -> float | None:
    if amount is None or (isinstance(amount, str) and not amount.strip()):
        return None
    try:
        return float(str(amount).replace(" ", "").replace(",", "."))
    except ValueError:
        return None


def rubles_in_words(amount: object) -> str:
    """Сумма прописью. Если значение не число — возвращает его как текст."""
    value = _to_float(amount)
    if value is None:
        return "" if amount is None else str(amount)

    negative = value < 0
    value = abs(value)
    rubles = int(round(value * 100)) // 100
    kopecks = int(round(value * 100)) % 100

    words: list[str] = []
    remainder = rubles
    for divisor, forms, feminine in _SCALES:
        if remainder >= divisor:
            count, remainder = divmod(remainder, divisor)
            words += _triple_words(count, feminine)
            words.append(_plural(count, forms))
    if remainder:
        words += _triple_words(remainder)
    if not words:
        words.append("ноль")

    text = " ".join(words)
    text = text[0].upper() + text[1:]
    if negative:
        text = "минус " + text

    return f"{text} {_plural(rubles, _RUBLES)} {kopecks:02d} {_plural(kopecks, _KOPECKS)}"


if __name__ == "__main__":
    import sys

    for raw in sys.argv[1:] or ["24000"]:
        print(rubles_in_words(raw))
