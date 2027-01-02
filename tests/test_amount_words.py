#!/usr/bin/env python3
"""Тесты суммы прописью (scripts/amount_words.py)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from amount_words import rubles_in_words  # noqa: E402


class TestRublesInWords(unittest.TestCase):
    def test_zero(self):
        self.assertEqual(rubles_in_words(0), "Ноль рублей 00 копеек")

    def test_rubles_plural_forms(self):
        self.assertEqual(rubles_in_words(1), "Один рубль 00 копеек")
        self.assertEqual(rubles_in_words(2), "Два рубля 00 копеек")
        self.assertEqual(rubles_in_words(5), "Пять рублей 00 копеек")
        self.assertEqual(rubles_in_words(11), "Одиннадцать рублей 00 копеек")
        self.assertEqual(rubles_in_words(21), "Двадцать один рубль 00 копеек")

    def test_thousands_feminine_and_plural_forms(self):
        self.assertEqual(rubles_in_words(1000), "Одна тысяча рублей 00 копеек")
        self.assertEqual(rubles_in_words(2000), "Две тысячи рублей 00 копеек")
        self.assertEqual(rubles_in_words(5000), "Пять тысяч рублей 00 копеек")
        self.assertEqual(rubles_in_words(24000), "Двадцать четыре тысячи рублей 00 копеек")
        self.assertEqual(rubles_in_words(42000), "Сорок две тысячи рублей 00 копеек")

    def test_millions(self):
        self.assertEqual(rubles_in_words(1_000_000), "Один миллион рублей 00 копеек")
        self.assertEqual(rubles_in_words(2_500_000), "Два миллиона пятьсот тысяч рублей 00 копеек")

    def test_kopecks_and_sex(self):
        self.assertEqual(rubles_in_words(1.01), "Один рубль 01 копейка")
        self.assertEqual(rubles_in_words(2.02), "Два рубля 02 копейки")
        self.assertEqual(rubles_in_words(5.05), "Пять рублей 05 копеек")

    def test_string_and_comma_input(self):
        self.assertEqual(rubles_in_words("24 000"), "Двадцать четыре тысячи рублей 00 копеек")
        self.assertEqual(rubles_in_words("100,50"), "Сто рублей 50 копеек")

    def test_non_numeric_returns_text(self):
        self.assertEqual(rubles_in_words("[НЕ УКАЗАНО]"), "[НЕ УКАЗАНО]")
        self.assertEqual(rubles_in_words(None), "")

    def test_rounding_100_kopecks_rolls_to_next_ruble(self):
        self.assertEqual(rubles_in_words(1.999), "Два рубля 00 копеек")


if __name__ == "__main__":
    unittest.main()
