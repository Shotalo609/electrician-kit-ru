import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import build_scheme  # noqa: E402
import new_project  # noqa: E402


class BuildSchemeTests(unittest.TestCase):
    def test_single_phase_current(self):
        line = build_scheme.calc_line(
            {"name": "Чайник", "type": "other", "power_w": 2200, "room": "Кухня"},
            default_voltage=230,
            default_phases=1,
            room_area_m2=None,
        )
        self.assertAlmostEqual(line["current_a"], 10.07, places=2)
        self.assertEqual(line["breaker_a"], 16)
        self.assertEqual(line["cable_mm2"], 2.5)

    def test_three_phase_current(self):
        line = build_scheme.calc_line(
            {"name": "Станок", "type": "other", "power_w": 7000, "voltage_v": 400, "phases": 3, "room": "Мастерская"},
            default_voltage=230,
            default_phases=1,
            room_area_m2=None,
        )
        # I = 7000 / (1.732 * 400 * 0.95) = ~10.64 A
        self.assertAlmostEqual(line["current_a"], 10.64, places=1)
        self.assertEqual(line["phases"], 3)
        self.assertEqual(line["breaker_poles"], 3)

    def test_high_power_single_phase_flags_and_upsizes_cable(self):
        line = build_scheme.calc_line(
            {"name": "Варочная панель", "type": "cooktop", "power_w": 7000, "room": "Кухня"},
            default_voltage=230,
            default_phases=1,
            room_area_m2=None,
        )
        self.assertEqual(line["breaker_a"], 40)
        self.assertGreaterEqual(line["cable_mm2"], 10.0)
        self.assertIn("[ПРОВЕРИТЬ]", line["note"])

    def test_breaker_does_not_exceed_cable_limit(self):
        line = build_scheme.calc_line(
            {"name": "Розетки", "type": "kitchen_socket", "power_w": 3500, "room": "Кухня"},
            default_voltage=230,
            default_phases=1,
            room_area_m2=None,
        )
        max_breaker = build_scheme.CABLE_MAX_BREAKER[line["cable_mm2"]]
        self.assertLessEqual(line["breaker_a"], max_breaker)

    def test_voltage_drop_warning_for_long_line(self):
        line = build_scheme.calc_line(
            {"name": "Длинная линия", "type": "socket", "power_w": 3000, "length_m": 60, "room": "Гараж"},
            default_voltage=230,
            default_phases=1,
            room_area_m2=None,
        )
        self.assertGreater(line["voltage_drop_pct"], 5.0)
        self.assertIn("падение напряжения", line["note"])

    def test_ampacity_derating_upsizes_cable(self):
        # Same load but hot ambient and bundled cables should force larger section
        normal = build_scheme.calc_line(
            {"name": "Линия", "type": "socket", "power_w": 3000, "room": "Комната"},
            default_voltage=230, default_phases=1, room_area_m2=None,
            default_install_method="concealed", default_ambient_c=25, default_bundled=1,
        )
        harsh = build_scheme.calc_line(
            {"name": "Линия", "type": "socket", "power_w": 3000, "room": "Комната"},
            default_voltage=230, default_phases=1, room_area_m2=None,
            default_install_method="conduit", default_ambient_c=45, default_bundled=4,
        )
        self.assertGreaterEqual(harsh["cable_mm2"], normal["cable_mm2"])
        self.assertIn("условия", harsh["note"].lower())

    def test_split_overloaded_socket_group(self):
        points = [{"room": "Кухня", "name": "Розетки кухня", "type": "kitchen_socket", "power_w": 5000, "length_m": 10}]
        split = build_scheme.split_overloaded_points(points, 230, 1)
        self.assertGreaterEqual(len(split), 2)
        self.assertTrue(all("группа" in p["name"] for p in split))
        self.assertAlmostEqual(sum(p["power_w"] for p in split), 5000, places=1)

    def test_short_circuit_check_without_source_data(self):
        line = build_scheme.calc_line(
            {"name": "Розетка", "type": "socket", "power_w": 2000, "length_m": 10, "room": "Комната"},
            default_voltage=230, default_phases=1, room_area_m2=None,
            supply_z_ohm=None,
        )
        self.assertIsNone(line["ik_a"])
        self.assertIn("нет данных", line["ik_note"].lower())

    def test_short_circuit_check_with_source_data(self):
        line = build_scheme.calc_line(
            {"name": "Розетка", "type": "socket", "power_w": 2000, "length_m": 10, "room": "Комната"},
            default_voltage=230, default_phases=1, room_area_m2=None,
            supply_z_ohm=0.5,
        )
        self.assertIsNotNone(line["ik_a"])
        self.assertIsNotNone(line["ik_ok"])
        self.assertIn("оценка КЗ", line["ik_note"])

    def test_build_scheme_generates_files(self):
        data = json.loads((ROOT / "examples" / "sample-house.json").read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            voltage = build_scheme.as_int(data.get("voltage_v"), 230) or 230
            phases = build_scheme.normalize_phases(data.get("phases"), voltage)
            obj = data.get("object", {})
            points = build_scheme.split_overloaded_points(data["points"], voltage, phases)
            lines = []
            for i, p in enumerate(points, 1):
                line = build_scheme.calc_line(p, voltage, phases, room_area_m2=None)
                line["line_no"] = f"L{i}"
                lines.append(line)
            panel_plan = build_scheme.plan_panel_groups(lines, voltage, phases)
            materials_rows, summary = build_scheme.collect_materials(lines, build_scheme.as_float(data.get("reserve_pct"), 10.0), panel_plan)
            self.assertGreaterEqual(len(lines), 17)
            self.assertTrue(any(r["type"] == "rcd" for r in materials_rows))
            self.assertTrue(any(r["type"] == "input" for r in materials_rows))
            md = build_scheme.render_scheme_md(data, lines, obj, voltage, phases, 10.0, summary)
            self.assertIn("Падение, %", md)
            self.assertIn("L1", md)
            self.assertIn("Группировка щита", md)

    def test_panel_plan_has_groups_and_input(self):
        data = json.loads((ROOT / "examples" / "sample-house.json").read_text(encoding="utf-8"))
        voltage = build_scheme.as_int(data.get("voltage_v"), 230) or 230
        phases = build_scheme.normalize_phases(data.get("phases"), voltage)
        lines = []
        for i, p in enumerate(data["points"], 1):
            line = build_scheme.calc_line(p, voltage, phases, room_area_m2=None)
            line["line_no"] = f"L{i}"
            lines.append(line)
        plan = build_scheme.plan_panel_groups(lines, voltage, phases)
        self.assertGreater(plan["suggested_input_breaker_a"], 0)
        self.assertGreater(len(plan["groups"]), 0)
        self.assertGreater(plan["demand_current_a"], 0)


class NewProjectTests(unittest.TestCase):
    def test_totals_prefer_items_over_stale_work_totals(self):
        data = json.loads((ROOT / "examples" / "sample-order.json").read_text(encoding="utf-8"))
        totals = new_project.compute_totals(data)
        # items sum: works 20800, materials 13150
        self.assertEqual(totals["work_total"], 20800.0)
        self.assertEqual(totals["materials_total"], 13150.0)
        self.assertEqual(totals["total"], 33950.0)
        self.assertTrue(totals["has_items"])

    def test_new_project_generates_scheme_when_points_present(self):
        data = json.loads((ROOT / "examples" / "sample-order.json").read_text(encoding="utf-8"))
        house = json.loads((ROOT / "examples" / "sample-house.json").read_text(encoding="utf-8"))
        data["points"] = house["points"]
        data["reserve_pct"] = house.get("reserve_pct", 10)
        with tempfile.TemporaryDirectory() as td:
            order_dir = Path(td) / "order"
            order_dir.mkdir()
            lines = new_project.generate_scheme_files(data, order_dir)
            self.assertGreaterEqual(len(lines), 17)
            self.assertTrue((order_dir / "scheme.md").exists())
            self.assertTrue((order_dir / "materials.csv").exists())
            self.assertTrue((order_dir / "panel-spec.md").exists())


class HelperTests(unittest.TestCase):
    def test_safe_name_path_traversal(self):
        self.assertEqual(build_scheme.safe_name("../../etc/passwd", "x"), "passwd")

    def test_safe_name_default_and_cyrillic(self):
        self.assertEqual(build_scheme.safe_name("   ", "заказ"), "заказ")
        self.assertEqual(build_scheme.safe_name("Дом 1 этаж", "x"), "Дом-1-этаж")

    def test_pick_breaker_small_load(self):
        self.assertEqual(build_scheme.pick_breaker(0.9), 6)

    def test_pick_breaker_16a_load(self):
        self.assertEqual(build_scheme.pick_breaker(16.02), 20)

    def test_pick_breaker_max_rating_fallback(self):
        self.assertEqual(build_scheme.pick_breaker(500), build_scheme.BREAKER_RATINGS[-1])

    def test_normalize_phases_aliases(self):
        self.assertEqual(build_scheme.normalize_phases("3ф", 230), 3)
        self.assertEqual(build_scheme.normalize_phases("однофаз", 400), 1)
        self.assertEqual(build_scheme.normalize_phases("", 400), 3)
        self.assertEqual(build_scheme.normalize_phases("", 230), 1)

    def test_voltage_drop_formulas(self):
        one = build_scheme.voltage_drop_pct(20, 10, 2.5, 230, 1)
        self.assertAlmostEqual(one, 2 * 0.0175 * 20 * 10 / 2.5 / 230 * 100, places=6)
        three = build_scheme.voltage_drop_pct(20, 10, 2.5, 400, 3)
        self.assertAlmostEqual(three, 1.732 * 0.0175 * 20 * 10 / 2.5 / 400 * 100, places=6)
        self.assertEqual(build_scheme.voltage_drop_pct(0, 10, 2.5, 230, 1), 0.0)

    def test_estimate_length_explicit_and_estimated(self):
        length, src = build_scheme.estimate_length_m({"length_m": 12, "type": "socket"}, None)
        self.assertEqual((length, src), (12.0, "указана"))
        small, small_src = build_scheme.estimate_length_m({"type": "socket"}, 8)
        big, _ = build_scheme.estimate_length_m({"type": "socket"}, 30)
        self.assertEqual(small_src, "оценка")
        self.assertGreater(big, small)


class RenderTests(unittest.TestCase):
    def _sample_lines(self):
        data = json.loads((ROOT / "examples" / "sample-house.json").read_text(encoding="utf-8"))
        voltage = build_scheme.as_int(data.get("voltage_v"), 230) or 230
        phases = build_scheme.normalize_phases(data.get("phases"), voltage)
        lines = []
        for i, p in enumerate(data["points"], 1):
            line = build_scheme.calc_line(p, voltage, phases, room_area_m2=None)
            line["line_no"] = f"L{i}"
            lines.append(line)
        panel_plan = build_scheme.plan_panel_groups(lines, voltage, phases)
        materials_rows, summary = build_scheme.collect_materials(lines, build_scheme.as_float(data.get("reserve_pct"), 10.0), panel_plan)
        return data, lines, voltage, phases, panel_plan, materials_rows, summary

    def test_panel_svg_contains_lines_and_groups(self):
        data, lines, voltage, phases, panel_plan, materials_rows, summary = self._sample_lines()
        svg = build_scheme.render_panel_svg(lines, panel_plan, data.get("object", {}))
        self.assertTrue(svg.startswith("<svg"))
        self.assertIn("</svg>", svg)
        self.assertIn("L1", svg)
        self.assertIn("УЗО/диф", svg)
        self.assertIn("Однолинейная схема щита", svg)

    def test_report_html_contains_key_sections(self):
        data, lines, voltage, phases, panel_plan, materials_rows, summary = self._sample_lines()
        svg = build_scheme.render_panel_svg(lines, panel_plan, data.get("object", {}))
        html = build_scheme.render_report_html(
            data, lines, data.get("object", {}), voltage, phases,
            10.0, summary, materials_rows, svg,
            estimate={"works": [{"name": "Работа", "qty": 1, "price": 1000, "unit": "шт"}], "materials": []},
        )
        self.assertIn("<!doctype html>", html.lower())
        self.assertIn("Паспорт электропроводки", html)
        self.assertIn("Схема линий", html)
        self.assertIn("Материалы (ориентир)", html)
        self.assertIn("Смета", html)
        self.assertIn("L1", html)

    def test_collect_materials_has_cables_breakers_rcd_and_input(self):
        data, lines, voltage, phases, panel_plan, materials_rows, summary = self._sample_lines()
        types = {r["type"] for r in materials_rows}
        self.assertIn("cable", types)
        self.assertIn("breaker", types)
        self.assertIn("rcd", types)
        self.assertIn("input", types)
        total_m = sum(build_scheme.as_float(r["qty"], 0) for r in materials_rows if r["type"] == "cable")
        self.assertGreater(total_m, 0)
        self.assertIn("panel_plan", summary)

    def test_panel_groups_split_when_many_lines(self):
        # 6 однотипных линий должны разойтись минимум на 2 группы (лимит 4 линии/группа)
        lines = []
        for i in range(6):
            line = build_scheme.calc_line({"room": "Комната", "name": f"Розетка {i+1}", "type": "socket", "power_w": 1000}, 230, 1, None)
            line["line_no"] = f"L{i+1}"
            lines.append(line)
        plan = build_scheme.plan_panel_groups(lines, 230, 1)
        self.assertGreaterEqual(len(plan["groups"]), 2)
        all_lines = [ln for g in plan["groups"] for ln in g["lines"]]
        self.assertEqual(sorted(all_lines), [f"L{i+1}" for i in range(6)])

    def test_no_split_flag_is_respected(self):
        points = [{"room": "Кухня", "name": "Розетки", "type": "kitchen_socket", "power_w": 5000, "no_split": True}]
        split = build_scheme.split_overloaded_points(points, 230, 1)
        self.assertEqual(len(split), 1)

    def test_voltage_drop_uses_phase_from_line(self):
        # 3Ф 400В должен давать меньший процент падения, чем 1Ф 230В при той же мощности/длине/сечении
        one = build_scheme.calc_line({"name": "Нагрузка", "type": "other", "power_w": 5000, "length_m": 30, "cable_mm2": 2.5}, 230, 1, None)
        three = build_scheme.calc_line({"name": "Нагрузка", "type": "other", "power_w": 5000, "voltage_v": 400, "phases": 3, "length_m": 30, "cable_mm2": 2.5}, 400, 3, None)
        self.assertLess(three["voltage_drop_pct"], one["voltage_drop_pct"])


if __name__ == "__main__":
    unittest.main()
