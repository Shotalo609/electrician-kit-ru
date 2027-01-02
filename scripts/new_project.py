#!/usr/bin/env python3
"""Создаёт папку заказа и заполняет шаблоны по JSON-вводным.

Пример:
  python scripts/new_project.py --input examples/sample-order.json --out out
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path
from datetime import datetime

from amount_words import rubles_in_words

ROOT = Path(__file__).resolve().parents[1]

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


def configure_stdout() -> None:
    """UTF-8 для stdout/stderr: русский текст не ломается в консоли и пайпах."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def render_table(items: list[dict]) -> str:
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
        lines.append(f"| {i} | {name} | {unit} | {qty:g} | {price:g} | {s:g} | {note} |")
    lines.append("")
    lines.append(f"**Итого: {total:g} руб.**")
    return "\n".join(lines)


def main_with_args(argv: list[str] | None = None) -> Path:
    configure_stdout()
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True, help="Путь к JSON с вводными")
    parser.add_argument("--out", default="out", help="Папка для результата")
    args = parser.parse_args(argv)

    data = load_json(Path(args.input))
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
        "[Итоговая сумма цифрами]": ensure(work.get("total")),
        "[Сумма работ цифрами]": ensure(work.get("work_total")),
        "[Сумма материалов цифрами]": ensure(work.get("materials_total")),
        "[Сумма работ прописью]": rubles_in_words(work.get("work_total")),
        "[Сумма материалов прописью]": rubles_in_words(work.get("materials_total")),
        "[Итоговая сумма прописью]": rubles_in_words(work.get("total")),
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
    est.append(render_table(works))
    est.append("")
    est.append("## Материалы")
    est.append("")
    est.append(render_table(materials))
    work_total = sum(money(i.get("qty")) * money(i.get("price")) for i in works)
    mat_total = sum(money(i.get("qty")) * money(i.get("price")) for i in materials)
    est.append("")
    est.append("## Итого")
    est.append("")
    est.append(f"- Работы: {work_total:g} руб.")
    est.append(f"- Материалы: {mat_total:g} руб.")
    est.append(f"- **ИТОГО: {(work_total + mat_total):g} руб.**")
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
    act_rows.append(f"Итого: {work_total:g} руб.")
    act = re.sub(
        r"\| № \| Наименование работ.*?Итого: \[Сумма\] руб\.",
        "\n".join(act_rows),
        act,
        flags=re.S,
    )
    (order_dir / "act.md").write_text(act, encoding="utf-8")

    # Panel spec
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
    summary = f"""# Комплект документов по заказу

Заказ: {order_id}
Дата: {replacements['[Дата]']}
Объект: {replacements['[Регион]']}, {replacements['[Город]']}, {replacements['[Адрес объекта]']}
Клиент: {replacements['[ФИО заказчика]']}
Исполнитель: {replacements['[ФИО/Название исполнителя]']}
Тип договора: {contract_type}

## Файлы
- contract.md — договор
- checklist.md — анкета замера
- estimate.md — смета
- act.md — акт выполненных работ
- panel-spec.md — спецификация щита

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
    return order_dir


def main() -> None:
    main_with_args()


if __name__ == "__main__":
    main()
