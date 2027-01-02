#!/usr/bin/env python3
"""Тесты расчёта линий и генерации схемы (scripts/build_scheme.py)."""
from __future__ import annotations

import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_scheme  # noqa: E402


class TestPickBreaker(unittest.TestCase):
    def test_small_current_gets_small_rating(self):
        self.assertEqual(build_scheme.pick_breaker(0.9), 6)

    def test_16a_load_gets_20a_breaker(self):
        # 16.02 * 1.1 = 17.6 -> ближайший стандартный 20
        self.assertEqual(build_scheme.pick_breaker(16.02), 20)

    def test_huge_current_falls_back_to_max_rating(self):
        self.assertEqual(build_scheme.pick_breaker(200), build_scheme.BREAKER_RATINGS[-1])


class TestPickCable(unittest.TestCase):
    def test_10a_breaker_fits_1_5(self):
        self.assertEqual(build_scheme.pick_cable(10, 5.0), 1.5)

    def test_32a_breaker_requires_4(self):
        self.assertEqual(build_scheme.pick_cable(32, 28.0), 4.0)

    def test_unknown_breaker_falls_back_to_max_section(self):
        self.assertEqual(build_scheme.pick_cable(100, 90.0), build_scheme.CABLE_SECTIONS[-1])


class TestEstimateLength(unittest.TestCase):
    def test_explicit_length_is_used(self):
        length, src = build_scheme.estimate_length_m({"length_m": 12, "type": "socket"}, None)
        self.assertEqual((length, src), (12.0, "указана"))

    def test_estimated_length_grows_with_area(self):
        small, _ = build_scheme.estimate_length_m({"type": "socket"}, 8)
        big, _ = build_scheme.estimate_length_m({"type": "socket"}, 30)
        self.assertGreater(big, small)

    def test_estimated_length_marks_source(self):
        _, src = build_scheme.estimate_length_m({"type": "lighting"}, None)
        self.assertEqual(src, "оценка")


class TestCalcLine(unittest.TestCase):
    def test_lighting_typical_solution(self):
        line = build_scheme.calc_line({"type": "lighting", "power_w": 200, "room": "Кухня", "name": "Свет"}, 230)
        self.assertEqual(line["breaker_a"], 10)
        self.assertEqual(line["cable_mm2"], 1.5)
        self.assertEqual(line["breaker_curve"], "C")
        self.assertEqual(line["rcd_type"], "A")

    def test_socket_16a_typical(self):
        line = build_scheme.calc_line({"type": "socket", "power_w": 2500, "length_m": 15}, 230)
        self.assertEqual(line["breaker_a"], 16)
        self.assertEqual(line["cable_mm2"], 2.5)

    def test_socket_overload_raises_breaker_and_section(self):
        line = build_scheme.calc_line({"type": "socket", "power_w": 3500, "length_m": 12}, 230)
        self.assertEqual(line["breaker_a"], 20)
        self.assertEqual(line["cable_mm2"], 2.5)
        self.assertIn("номинал автомата увеличен", line["note"])
        self.assertLessEqual(
            build_scheme.CABLE_MAX_BREAKER[line["cable_mm2"]], 25
        )

    def test_breaker_always_protects_section(self):
        for point_type in build_scheme.DEFAULT_BY_TYPE:
            line = build_scheme.calc_line({"type": point_type, "power_w": 0}, 230)
            max_breaker = build_scheme.CABLE_MAX_BREAKER[line["cable_mm2"]]
            self.assertGreaterEqual(
                max_breaker, line["breaker_a"],
                f"{point_type}: кабель {line['cable_mm2']} не защищён автоматом {line['breaker_a']}",
            )

    def test_missing_power_is_marked_for_review(self):
        line = build_scheme.calc_line({"type": "other"}, 230)
        self.assertIn("[ПРОВЕРИТЬ]", line["note"])
        self.assertEqual(line["power_w"], 0.0)

    def test_long_line_marked_for_voltage_drop(self):
        line = build_scheme.calc_line({"type": "socket", "power_w": 4000, "length_m": 60}, 230)
        self.assertIn("падение напряжения", line["note"])
        self.assertGreater(line["voltage_drop_pct"], build_scheme.MAX_VOLTAGE_DROP_PCT)

    def test_bathroom_has_rcd_note(self):
        line = build_scheme.calc_line({"type": "bathroom", "power_w": 2200, "length_m": 9}, 230)
        self.assertIn("влажная зона", line["note"])
        self.assertTrue(line["rcd"])

    def test_cooktop_high_power_marked_for_review(self):
        line = build_scheme.calc_line({"type": "cooktop", "power_w": 7000, "length_m": 8}, 230)
        self.assertIn("[ПРОВЕРИТЬ]", line["note"])
        self.assertIn("3Ф", line["note"])

    def test_custom_cos_phi_is_used(self):
        line = build_scheme.calc_line({"type": "ac", "power_w": 1000, "cos_phi": 0.8}, 230)
        self.assertAlmostEqual(line["current_a"], round(1000 / (230 * 0.8), 2))

    def test_voltage_override_per_point(self):
        line = build_scheme.calc_line({"type": "lighting", "power_w": 100, "voltage_v": 400}, 230)
        self.assertEqual(line["voltage_v"], 400)


class TestVoltageDrop(unittest.TestCase):
    def test_single_phase_formula(self):
        pct = build_scheme.voltage_drop_pct(10, 20, 2.5, 230)
        expected = round(2 * 10 * 20 * build_scheme.RESISTIVITY_COPPER / 2.5 / 230 * 100, 2)
        self.assertEqual(pct, expected)

    def test_three_phase_formula_uses_sqrt3(self):
        pct = build_scheme.voltage_drop_pct(10, 20, 2.5, 400, phases=3)
        expected = round(math.sqrt(3) * 10 * 20 * build_scheme.RESISTIVITY_COPPER / 2.5 / 400 * 100, 2)
        self.assertEqual(pct, expected)

    def test_zero_load_gives_zero_drop(self):
        self.assertEqual(build_scheme.voltage_drop_pct(0, 20, 2.5, 230), 0.0)


class TestThreePhase(unittest.TestCase):
    def test_current_uses_sqrt3_and_line_voltage(self):
        line = build_scheme.calc_line({"type": "cooktop", "power_w": 12000, "length_m": 8}, 400, phases=3)
        self.assertAlmostEqual(line["current_a"], round(12000 / (math.sqrt(3) * 400 * 1.0), 2))
        self.assertEqual(line["phases"], 3)

    def test_high_power_cooktop_on_three_phase_not_flagged_as_1f_problem(self):
        line = build_scheme.calc_line({"type": "cooktop", "power_w": 12000, "length_m": 8}, 400, phases=3)
        self.assertNotIn("3Ф подключения", line["note"])

    def test_socket_overload_flagged_only_on_single_phase(self):
        line = build_scheme.calc_line({"type": "socket", "power_w": 3500, "length_m": 5}, 400, phases=3)
        self.assertNotIn("ток > 32А", line["note"])


class TestEndToEnd(unittest.TestCase):
    def _run_cli(self, input_path: Path) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out = Path(tmp.name) / "out"
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "build_scheme.py"), "--input", str(input_path), "--out", str(out)],
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        dirs = [p for p in out.iterdir() if p.is_dir()]
        self.assertEqual(len(dirs), 1)
        return dirs[0]

    def test_sample_house_produces_scheme_set(self):
        order_dir = self._run_cli(ROOT / "examples" / "sample-house.json")
        for name in ("scheme.md", "scheme.csv", "panel-spec.md", "materials.csv", "input.json"):
            self.assertTrue((order_dir / name).is_file(), name)
        scheme = (order_dir / "scheme.md").read_text(encoding="utf-8")
        self.assertIn("| Падение, % |", scheme)
        self.assertIn("| L17 |", scheme)
        csv_text = (order_dir / "scheme.csv").read_text(encoding="utf-8")
        self.assertIn("voltage_drop_pct", csv_text)

    def test_three_phase_input_in_cli(self):
        import json
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        tmp_path = Path(tmp.name)
        data = {
            "order_id": "3f-test",
            "slug": "3f",
            "phases": 3,
            "object": {"region": "Тест", "city": "Тест"},
            "points": [{"room": "Кухня", "name": "Варочная 3Ф", "type": "cooktop", "power_w": 12000, "length_m": 8}],
        }
        src = tmp_path / "in.json"
        src.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        order_dir = self._run_cli(src)
        scheme = (order_dir / "scheme.md").read_text(encoding="utf-8")
        self.assertIn("Напряжение: 400 В, фаз: 3", scheme)


class TestSafeName(unittest.TestCase):
    def test_path_traversal_is_neutralized(self):
        self.assertEqual(build_scheme.safe_name("../../etc/passwd", "x"), "passwd")

    def test_empty_value_falls_back_to_default(self):
        self.assertEqual(build_scheme.safe_name("   ", "заказ"), "заказ")

    def test_cyrillic_and_digits_are_kept(self):
        self.assertEqual(build_scheme.safe_name("Дом 1 этаж", "x"), "Дом-1-этаж")


if __name__ == "__main__":
    unittest.main()
