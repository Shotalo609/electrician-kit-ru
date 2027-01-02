#!/usr/bin/env python3
"""Тесты генерации комплекта документов (scripts/new_project.py)."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import new_project  # noqa: E402


class TestHelpers(unittest.TestCase):
    def test_safe_name_blocks_path_traversal(self):
        self.assertEqual(new_project.safe_name("../../windows/system32", "x"), "system32")

    def test_safe_name_default(self):
        self.assertEqual(new_project.safe_name(None, "заказ"), "заказ")

    def test_money_handles_bad_values(self):
        self.assertEqual(new_project.money("abc"), 0.0)
        self.assertEqual(new_project.money(None), 0.0)
        self.assertEqual(new_project.money("12.5"), 12.5)

    def test_render_table_computes_rows_and_total(self):
        table, total = new_project.render_table(
            [
                {"name": "Кабель", "unit": "м", "qty": 10, "price": 90, "note": ""},
                {"name": "Автомат", "unit": "шт", "qty": 2, "price": 350},
            ]
        )
        self.assertEqual(total, 1600.0)
        self.assertIn("Кабель", table)
        self.assertIn("| 10 | 90 | 900 |", table)
        self.assertIn("**Итого: 1600 руб.**", table)


class TestEndToEnd(unittest.TestCase):
    def _run(self, sample: Path) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        out_dir = Path(tmp.name) / "out"
        new_project.main_with_args(
            ["--input", str(sample), "--out", str(out_dir)]
        )
        dirs = [p for p in out_dir.iterdir() if p.is_dir()]
        self.assertEqual(len(dirs), 1)
        return dirs[0]

    def test_sample_order_produces_full_set(self):
        order_dir = self._run(ROOT / "examples" / "sample-order.json")
        for name in (
            "contract.md", "checklist.md", "estimate.md", "act.md",
            "panel-spec.md", "README.md", "input.json",
        ):
            self.assertTrue((order_dir / name).is_file(), name)
        estimate = (order_dir / "estimate.md").read_text(encoding="utf-8")
        self.assertIn("ИТОГО: 33950 руб.", estimate)
        act = (order_dir / "act.md").read_text(encoding="utf-8")
        self.assertIn("Итого: 20800 руб.", act)
        self.assertNotIn("[Работа]", act)

    def _render_contract(self, contract_type: str, **overrides) -> str:
        data = json.loads((ROOT / "examples" / "sample-order.json").read_text(encoding="utf-8"))
        data["contract_type"] = contract_type
        data["client"] = {"name": "Иван Заказчиков", "phone": "+7-900-000-00-01"}
        data["executor"] = {
            "name": "Пётр Исполнителин",
            "inn": "111111111111",
            "ogrnip": "222222222222222",
            "phone": "+7-900-000-00-02",
            "bank": "Тестбанк",
            "account": "40802810000000000001",
        }
        for dotted, value in overrides.items():
            section, key = dotted.split("__", 1)
            data[section][key] = value
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = tmp_path / "order.json"
            src.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            new_project.main_with_args(["--input", str(src), "--out", str(tmp_path / "out")])
            order_dir = next(p for p in (tmp_path / "out").iterdir() if p.is_dir())
            return (order_dir / "contract.md").read_text(encoding="utf-8")

    def test_self_employed_contract_signatures_and_amounts(self):
        contract = self._render_contract("self_employed")
        self.assertIn("Подпись: _____________ / Пётр Исполнителин /", contract)
        self.assertIn("Подпись: _____________ / Иван Заказчиков /", contract)
        self.assertIn("Телефон: +7-900-000-00-02", contract)
        self.assertIn("Телефон: +7-900-000-00-01", contract)
        # суммы считаются по позициям сметы: работы 20800, материалы 13150, итого 33950
        self.assertIn("(Двадцать тысяч восемьсот рублей 00 копеек)", contract)
        self.assertIn("(Тридцать три тысячи девятьсот пятьдесят рублей 00 копеек)", contract)

    def test_ip_contract_uses_ip_details(self):
        contract = self._render_contract("ip")
        self.assertIn("ИП: Пётр Исполнителин", contract)
        self.assertIn("Банк: Тестбанк", contract)
        self.assertIn("Р/с: 40802810000000000001", contract)
        self.assertIn("Подпись: _____________ / Пётр Исполнителин /", contract)

    def test_individual_contract_is_selected(self):
        contract = self._render_contract("individual")
        self.assertIn("физическое лицо", contract)
        self.assertIn("Свердловская область, Екатеринбург", contract)
        self.assertIn("Подпись: _____________ / Иван Заказчиков /", contract)

    def test_generate_scheme_files_creates_report_and_svg(self):
        data = json.loads((ROOT / "examples" / "sample-order.json").read_text(encoding="utf-8"))
        house = json.loads((ROOT / "examples" / "sample-house.json").read_text(encoding="utf-8"))
        data["points"] = house["points"]
        data["reserve_pct"] = house.get("reserve_pct", 10)
        with tempfile.TemporaryDirectory() as td:
            order_dir = Path(td) / "order"
            order_dir.mkdir()
            lines = new_project.generate_scheme_files(data, order_dir, estimate=data.get("estimate"))
            self.assertGreaterEqual(len(lines), 17)
            for name in ("scheme.md", "scheme.csv", "materials.csv", "panel-spec.md", "panel.svg", "report.html"):
                self.assertTrue((order_dir / name).is_file(), name)
            report = (order_dir / "report.html").read_text(encoding="utf-8")
            self.assertIn("Паспорт электропроводки", report)
            self.assertIn("<svg", report)

    def test_cli_with_scheme_input_makes_unified_kit(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            out = td / "out"
            new_project.main_with_args([
                "--input", str(ROOT / "examples" / "sample-order.json"),
                "--scheme-input", str(ROOT / "examples" / "sample-house.json"),
                "--out", str(out),
            ])
            order_dir = next(p for p in out.iterdir() if p.is_dir())
            for name in ("contract.md", "estimate.md", "act.md", "checklist.md", "panel-spec.md",
                         "scheme.md", "scheme.csv", "materials.csv", "panel.svg", "report.html", "README.md", "input.json"):
                self.assertTrue((order_dir / name).is_file(), name)
            readme = (order_dir / "README.md").read_text(encoding="utf-8")
            self.assertIn("report.html", readme)
            self.assertIn("act.md", readme)


if __name__ == "__main__":
    unittest.main()
