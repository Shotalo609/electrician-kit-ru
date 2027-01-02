#!/usr/bin/env python3
"""Создаёт папку заказа и заполняет шаблоны по JSON-вводным.

Примеры:
  python scripts/new_project.py --input examples/sample-order.json --out out
  python scripts/new_project.py --input examples/sample-order.json --scheme-input examples/sample-house.json --out out

Если во входном JSON (или в --scheme-input) есть "points", дополнительно генерируются
scheme.md/csv, panel-spec.md (расчётный) и materials.csv.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import build_scheme  # noqa: E402
from amount_words import rubles_in_words  # noqa: E402

__version__ = "1.0.0"

CONTRACT_MAP = {
    "self_employed": ROOT / "templates/contract/contract-self-employed.md",
    "ip": ROOT / "templates/contract/contract-ip.md",
    "individual": ROOT / "templates/contract/contract-individual.md",
}


def load_json(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def ensure(value: object, default: str = "[НЕ УКАЗАНО]") -> str:
    if value is None:
        return default
    if isinstance(value, str) and not value.strip():
        return default
    return str(value)


def safe_name(value: str, default: str) -> str:
    """Оставляет безопасное имя для папки (без переходов по путям)."""
    import re
    v = ensure(value, default)
    v = v.strip().replace("\\", "/").split("/")[-1]
    v = re.sub(r"[^A-Za-z0-9._\-А-Яа-яЁё]+", "-", v).strip("-._")
    return v or default


def money(value: object) -> float:
    try:
        return float(value)
    except Exception:
        return 0.0


def fmt_money(value: float) -> str:
    if abs(value - round(value)) < 0.01:
        return str(int(round(value)))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def render_table(items: list[dict]) -> tuple[str, float]:
    headers = ["№", "Наименование", "Ед.", "Кол-во", "Цена, руб.", "Сумма, руб.", "Примечание"]
    lines = ["| " + " | ".join(headers) + " |", "|---|---|---:|---:|---:|---:|---|"]
    total = 0.0
    for i, item in enumerate(items, 1):
        name = ensure(item.get("name"), "[Позиция]")
        unit = ensure(item.get("unit"), "шт")
        qty = money(item.get("qty"))
        price = money(item.get("price"))
        s = qty * price
        total += s
        note = ensure(item.get("note"), "")
        if note == "[НЕ УКАЗАНО]":
            note = ""
        lines.append(f"| {i} | {name} | {unit} | {fmt_money(qty)} | {fmt_money(price)} | {fmt_money(s)} | {note} |")
    lines.append("")
    lines.append(f"**Итого: {fmt_money(total)} руб.**")
    return "\n".join(lines), total


def compute_totals(data: dict) -> dict:
    works = data.get("estimate", {}).get("works", [])
    materials = data.get("estimate", {}).get("materials", [])
    work = data.get("work", {})

    work_total = sum(money(i.get("qty")) * money(i.get("price")) for i in works) if works else money(work.get("work_total"))
    materials_total = sum(money(i.get("qty")) * money(i.get("price")) for i in materials) if materials else money(work.get("materials_total"))
    total = work_total + materials_total
    if not works and not materials and work.get("total") not in (None, ""):
        total = money(work.get("total"))
    return {
        "work_total": work_total,
        "materials_total": materials_total,
        "total": total,
        "has_items": bool(works or materials),
    }


def generate_scheme_files(data: dict, order_dir: Path, estimate: dict | None = None) -> list[dict]:
    points = data.get("points", [])
    if not points:
        return []
    voltage = build_scheme.as_int(data.get("voltage_v"), 230) or 230
    phases = build_scheme.normalize_phases(data.get("phases"), voltage)
    obj = data.get("object", {})
    rooms_meta = {r.get("name"): r for r in data.get("rooms", []) if r.get("name")}
    reserve_pct = build_scheme.as_float(data.get("reserve_pct"), 10.0)
    install_method = build_scheme.normalize_install_method(data.get("install_method"))
    ambient_c = build_scheme.as_float(data.get("ambient_c"), 25.0)
    bundled = max(1, build_scheme.as_int(data.get("bundled_cables"), 1))
    supply_z_ohm = data.get("supply_z_ohm")
    supply_z_ohm = build_scheme.as_float(supply_z_ohm, -1.0)
    supply_z_ohm = supply_z_ohm if supply_z_ohm >= 0 else None

    points = build_scheme.split_overloaded_points(points, voltage, phases)

    lines = []
    for i, p in enumerate(points, 1):
        room_name = build_scheme.ensure(p.get("room"), "")
        room_area = None
        if room_name in rooms_meta:
            room_area = rooms_meta[room_name].get("area_m2")
        if p.get("room_area_m2") not in (None, ""):
            room_area = p.get("room_area_m2")
        room_area = build_scheme.as_float(room_area, 0.0) or None
        line = build_scheme.calc_line(
            p, voltage, phases,
            room_area_m2=room_area,
            default_install_method=install_method,
            default_ambient_c=ambient_c,
            default_bundled=bundled,
            supply_z_ohm=supply_z_ohm,
        )
        line["line_no"] = f"L{i}"
        lines.append(line)

    panel_plan = build_scheme.plan_panel_groups(lines, voltage, phases, supply_z_ohm=supply_z_ohm)
    materials_rows, summary = build_scheme.collect_materials(lines, reserve_pct, panel_plan)

    # scheme.csv
    headers = [
        "line_no", "room", "name", "type", "power_w", "voltage_v", "phases", "current_a",
        "cable_type", "cable_mm2", "breaker_a", "breaker_curve", "breaker_poles", "rcd", "rcd_type",
        "length_m", "length_src", "voltage_drop_pct", "install_method", "ambient_c", "bundled_cables", "ampacity_a",
        "z_line_ohm", "z_total_ohm", "ik_a", "ik_required_a", "ik_ok", "note",
    ]
    import csv
    with (order_dir / "scheme.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=headers)
        w.writeheader()
        for ln in lines:
            w.writerow({k: ln.get(k, "") for k in headers})

    (order_dir / "scheme.md").write_text(
        build_scheme.render_scheme_md(data, lines, obj, voltage, phases, reserve_pct, summary),
        encoding="utf-8",
    )
    (order_dir / "panel-spec.md").write_text(
        build_scheme.render_panel_md(obj, lines, voltage, phases, panel_plan),
        encoding="utf-8",
    )

    with (order_dir / "materials.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["type", "name", "spec", "qty", "unit", "note"])
        w.writeheader()
        for row in materials_rows:
            w.writerow(row)

    panel_svg = build_scheme.render_panel_svg(lines, panel_plan, obj)
    (order_dir / "panel.svg").write_text(panel_svg, encoding="utf-8")
    (order_dir / "report.html").write_text(
        build_scheme.render_report_html(data, lines, obj, voltage, phases, reserve_pct, summary, materials_rows, panel_svg, estimate=estimate),
        encoding="utf-8",
    )

    return lines


def configure_stdout() -> None:
    """UTF-8 для stdout/stderr: русский текст не ломается в консоли и пайпах."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def main_with_args(argv: list[str] | None = None) -> Path:
    configure_stdout()
    parser = argparse.ArgumentParser(description="Комплект документов электрика (договор/смета/акт/анкета) + опционально схема.")
    parser.add_argument("--input", required=True, help="Путь к JSON с вводными заказа")
    parser.add_argument("--out", default="out", help="Папка для результата (по умолчанию: out)")
    parser.add_argument("--scheme-input", help="Дополнительный JSON со схемой (points/rooms/voltage)")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = parser.parse_args(argv)

    data = load_json(Path(args.input))
    if args.scheme_input:
        scheme_data = load_json(Path(args.scheme_input))
        # scheme fields fill missing keys, but do not overwrite explicit order fields
        for k in ("points", "rooms", "voltage_v", "phases", "reserve_pct"):
            if k not in data and k in scheme_data:
                data[k] = scheme_data[k]
        if "object" not in data and "object" in scheme_data:
            data["object"] = scheme_data["object"]
        elif "object" in data and "object" in scheme_data:
            merged_obj = dict(scheme_data["object"])
            merged_obj.update(data["object"])
            data["object"] = merged_obj

    out_root = Path(args.out)
    order_id = safe_name(data.get("order_id"), datetime.now().strftime("%Y%m%d-%H%M%S"))
    slug = safe_name(data.get("slug"), "zakaz")
    order_dir = out_root / f"{order_id}-{slug}"
    order_dir.mkdir(parents=True, exist_ok=True)

    client = data.get("client", {})
    executor = data.get("executor", {})
    obj = data.get("object", {})
    work = data.get("work", {})
    contract_type = ensure(data.get("contract_type"), "self_employed")
    totals = compute_totals(data)

    replacements = {
        "[Город]": ensure(obj.get("city")),
        "[Регион]": ensure(obj.get("region")),
        "[Адрес объекта]": ensure(obj.get("address")),
        "[Адрес]": ensure(obj.get("address")),
        "[ФИО заказчика]": ensure(client.get("name")),
        "[Телефон заказчика]": ensure(client.get("phone")),
        "[ФИО исполнителя]": ensure(executor.get("name")),
        "[ФИО/Название исполнителя]": ensure(executor.get("name")),
        "[ФИО ИП]": ensure(executor.get("name")),
        "[ИНН исполнителя]": ensure(executor.get("inn")),
        "[ИНН]": ensure(executor.get("inn")),
        "[ОГРНИП]": ensure(executor.get("ogrnip")),
        "[Банк]": ensure(executor.get("bank")),
        "[Расчётный счёт]": ensure(executor.get("account")),
        "[Телефон исполнителя]": ensure(executor.get("phone")),
        "[Дата]": ensure(data.get("date"), datetime.now().strftime("%Y-%m-%d")),
        "[Дата начала]": ensure(work.get("start_date")),
        "[Дата окончания]": ensure(work.get("end_date")),
        "[Срок]": ensure(work.get("deadline")),
        "[Срок гарантии]": ensure(work.get("warranty"), "12 месяцев"),
        "[Итоговая сумма цифрами]": fmt_money(totals["total"]),
        "[Сумма работ цифрами]": fmt_money(totals["work_total"]),
        "[Сумма материалов цифрами]": fmt_money(totals["materials_total"]),
        "[Сумма работ прописью]": rubles_in_words(totals["work_total"]),
        "[Сумма материалов прописью]": rubles_in_words(totals["materials_total"]),
        "[Итоговая сумма прописью]": rubles_in_words(totals["total"]),
        "[Тип работ]": ensure(obj.get("type")),
    }

    # Contract
    contract_src = CONTRACT_MAP.get(contract_type, CONTRACT_MAP["self_employed"])
    contract_text = contract_src.read_text(encoding="utf-8")
    for k, v in replacements.items():
        contract_text = contract_text.replace(k, v)
    (order_dir / "contract.md").write_text(contract_text, encoding="utf-8")

    # Checklist (copy and prefill)
    checklist = (ROOT / "templates/checklist/client-intake.md").read_text(encoding="utf-8")
    for k, v in replacements.items():
        checklist = checklist.replace(k, v)
    (order_dir / "checklist.md").write_text(checklist, encoding="utf-8")

    # Estimate
    works = data.get("estimate", {}).get("works", [])
    materials = data.get("estimate", {}).get("materials", [])
    est = []
    est.append(f"# Смета № {ensure(data.get('order_id'))}")
    est.append("")
    est.append(f"Дата: {replacements['[Дата]']}  ")
    est.append(f"Объект: {replacements['[Регион]']}, {replacements['[Город]']}, {replacements['[Адрес объекта]']}  ")
    est.append(f"Заказчик: {replacements['[ФИО заказчика]']}  ")
    est.append(f"Исполнитель: {replacements['[ФИО/Название исполнителя]']}")
    est.append("")
    est.append("## Работы")
    est.append("")
    works_table, works_total = render_table(works)
    est.append(works_table)
    est.append("")
    est.append("## Материалы")
    est.append("")
    materials_table, materials_total = render_table(materials)
    est.append(materials_table)
    est.append("")
    est.append("## Итого")
    est.append("")
    est.append(f"- Работы: {fmt_money(works_total)} руб.")
    est.append(f"- Материалы: {fmt_money(materials_total)} руб.")
    est.append(f"- **ИТОГО: {fmt_money(works_total + materials_total)} руб.**")
    if totals["has_items"]:
        source_note = "суммы рассчитаны по позициям сметы"
    else:
        source_note = "позиции сметы не заданы; суммы взяты из work.*"
    est.append("")
    est.append(f"_Примечание: {source_note}._")
    (order_dir / "estimate.md").write_text("\n".join(est) + "\n", encoding="utf-8")

    # Act
    act = (ROOT / "templates/contract/act-template.md").read_text(encoding="utf-8")
    for k, v in replacements.items():
        act = act.replace(k, v)
    act_rows = [
        "| № | Наименование работ | Ед. | Кол-во | Цена, руб. | Сумма, руб. |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for i, item in enumerate(works, 1):
        qty = money(item.get("qty"))
        price = money(item.get("price"))
        act_rows.append(
            f"| {i} | {ensure(item.get('name'), '[Позиция]')} | {ensure(item.get('unit'), 'шт')} | {qty:g} | {price:g} | {qty * price:g} |"
        )
    act_rows.append("")
    act_rows.append(f"Итого: {fmt_money(works_total)} руб.")
    act = re.sub(
        r"\| № \| Наименование работ.*?Итого: \[Сумма\] руб\.",
        "\n".join(act_rows),
        act,
        flags=re.S,
    )
    (order_dir / "act.md").write_text(act, encoding="utf-8")

    # Optional scheme generation (unified workflow)
    scheme_lines = generate_scheme_files(data, order_dir, estimate=data.get("estimate"))

    # If no scheme generated, keep a panel-spec template copy/prefill as before
    if not scheme_lines:
        panel = (ROOT / "templates/panel/panel-spec-template.md").read_text(encoding="utf-8")
        for k, v in replacements.items():
            panel = panel.replace(k, v)
        lines = data.get("panel", {}).get("lines", [])
        if lines:
            panel += "\n\n## Линии (из вводных)\n\n| Линия | Нагрузка | Кабель | Автомат | Примечание |\n|---|---|---|---|---|\n"
            for i, ln in enumerate(lines, 1):
                panel += f"| L{i} | {ensure(ln.get('name'))} | {ensure(ln.get('cable'))} | {ensure(ln.get('breaker'))} | {ensure(ln.get('note'), '')} |\n"
        (order_dir / "panel-spec.md").write_text(panel, encoding="utf-8")

    # Summary
    files = [
        "- contract.md — договор",
        "- checklist.md — анкета замера",
        "- estimate.md — смета",
        "- act.md — акт выполненных работ",
        "- panel-spec.md — спецификация щита",
    ]
    if scheme_lines:
        files.extend([
            "- scheme.md — схема линий (расчётный черновик)",
            "- scheme.csv — схема линий (таблица)",
            "- materials.csv — материалы (ориентир)",
            "- panel.svg — однолинейная схема щита (SVG для печати)",
            "- report.html — паспорт/печатный отчёт (открыть в браузере и распечатать в PDF)",
        ])
    files.append("- input.json — исходные данные")

    summary = f"""# Комплект документов по заказу

Заказ: {order_id}
Дата: {replacements['[Дата]']}
Объект: {replacements['[Регион]']}, {replacements['[Город]']}, {replacements['[Адрес объекта]']}
Клиент: {replacements['[ФИО заказчика]']}
Исполнитель: {replacements['[ФИО/Название исполнителя]']}
Тип договора: {contract_type}

## Файлы
{chr(10).join(files)}

## Статус
- [ ] Смета согласована
- [ ] Договор подписан
- [ ] Работы выполнены
- [ ] Акт подписан
"""
    (order_dir / "README.md").write_text(summary, encoding="utf-8")

    # Save normalized input
    (order_dir / "input.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"Создано: {order_dir}")
    if scheme_lines:
        print(f"Линий в схеме: {len(scheme_lines)}")
    return order_dir


def main() -> None:
    main_with_args()


if __name__ == "__main__":
    main()
