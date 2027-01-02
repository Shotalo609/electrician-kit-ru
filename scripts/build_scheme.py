#!/usr/bin/env python3
"""Строит нумерованную схему линий, спецификацию щита и смету из вводных.

Пример:
  python scripts/build_scheme.py --input examples/sample-house.json --out out

Важно: результат — расчётный черновик. Перед монтажом проверить по фактической нагрузке,
длине линий, способу прокладки, условиям объекта и актуальным нормам РФ.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from datetime import datetime

BREAKER_RATINGS = [6, 10, 16, 20, 25, 32, 40, 50, 63]
CABLE_SECTIONS = [1.5, 2.5, 4, 6, 10, 16]

# Оценка падения напряжения (медь, активное сопротивление).
RESISTIVITY_COPPER = 0.018  # Ом·мм²/м
MAX_VOLTAGE_DROP_PCT = 5.0
MAX_VOLTAGE_DROP_PCT_LIGHTING = 3.0

# Консервативные бытовые соответствия (медь, типовые условия).
# Используются как расчётный ориентир, а не как замена проектному расчёту.
CABLE_MAX_BREAKER = {
    1.5: 16,  # для освещения обычно C10, но защита сечения до 16А при типовых условиях
    2.5: 25,
    4.0: 32,
    6.0: 40,
    10.0: 63,
    16.0: 63,
}

# Рекомендуемый автомат для типовых линий
DEFAULT_BY_TYPE = {
    "lighting":      {"cable": 1.5, "breaker": 10, "rcd": "30mA", "rcd_type": "A", "cos_phi": 1.0},
    "socket":        {"cable": 2.5, "breaker": 16, "rcd": "30mA", "rcd_type": "A", "cos_phi": 0.95},
    "kitchen_socket":{"cable": 2.5, "breaker": 16, "rcd": "30mA", "rcd_type": "A", "cos_phi": 0.95},
    "bathroom":      {"cable": 2.5, "breaker": 16, "rcd": "30mA", "rcd_type": "A", "cos_phi": 0.95},
    "ac":            {"cable": 2.5, "breaker": 16, "rcd": "30mA", "rcd_type": "A", "cos_phi": 0.95},
    "water_heater":  {"cable": 2.5, "breaker": 16, "rcd": "30mA", "rcd_type": "A", "cos_phi": 1.0},
    "washing_machine":{"cable": 2.5,"breaker": 16, "rcd": "30mA", "rcd_type": "A", "cos_phi": 0.95},
    "dishwasher":    {"cable": 2.5, "breaker": 16, "rcd": "30mA", "rcd_type": "A", "cos_phi": 0.95},
    "fridge":        {"cable": 2.5, "breaker": 16, "rcd": "30mA", "rcd_type": "A", "cos_phi": 0.95},
    "oven":          {"cable": 4.0, "breaker": 20, "rcd": "30mA", "rcd_type": "A", "cos_phi": 1.0},
    "cooktop":       {"cable": 6.0, "breaker": 32, "rcd": "30mA", "rcd_type": "A", "cos_phi": 1.0},
    "electric_stove":{"cable": 6.0, "breaker": 40, "rcd": "30mA", "rcd_type": "A", "cos_phi": 1.0},
    "floor_heating": {"cable": 2.5, "breaker": 16, "rcd": "30mA", "rcd_type": "A", "cos_phi": 1.0},
    "other":         {"cable": 2.5, "breaker": 16, "rcd": "30mA", "rcd_type": "A", "cos_phi": 0.95},
}


def ensure(v, default=""):
    if v is None:
        return default
    if isinstance(v, str) and not v.strip():
        return default
    return v


def safe_name(value: str, default: str) -> str:
    import re
    v = str(ensure(value, default)).strip().replace("\\", "/").split("/")[-1]
    v = re.sub(r"[^A-Za-z0-9._\-А-Яа-яЁё]+", "-", v).strip("-._")
    return v or default


def pick_breaker(current_a: float) -> int:
    # запас ~1.25 (ориентир), затем ближайший стандартный номинал
    need = current_a * 1.1
    for r in BREAKER_RATINGS:
        if r >= need:
            return r
    return BREAKER_RATINGS[-1]


def pick_cable(breaker_a: int, current_a: float) -> float:
    for s in CABLE_SECTIONS:
        if CABLE_MAX_BREAKER[s] >= breaker_a and s >= 1.5:
            # простая проверка: сечение должно быть не меньше минимального для типа
            return s
    return CABLE_SECTIONS[-1]


DEFAULT_LENGTH_BY_TYPE = {
    "lighting": 12,
    "socket": 15,
    "kitchen_socket": 12,
    "bathroom": 10,
    "ac": 10,
    "water_heater": 8,
    "washing_machine": 8,
    "dishwasher": 8,
    "fridge": 6,
    "oven": 8,
    "cooktop": 8,
    "electric_stove": 10,
    "floor_heating": 15,
    "other": 12,
}


def estimate_length_m(point: dict, room_area_m2: float | None) -> tuple[float, str]:
    """Estimate cable length. If length given, use it. Else rough estimate."""
    if point.get("length_m"):
        return float(point["length_m"]), "указана"
    ptype = str(ensure(point.get("type"), "other")).lower()
    base = float(DEFAULT_LENGTH_BY_TYPE.get(ptype, 12))
    # rough adjustment by room area: +1m per 5 m2 above 10
    if room_area_m2 and room_area_m2 > 10:
        base += (room_area_m2 - 10) / 5
    # reserve for loops/connection/panel route
    base += 3
    return round(base, 1), "оценка"


def voltage_drop_pct(current_a: float, length_m: float, cable_mm2: float, voltage: int, phases: int = 1) -> float:
    """Падение напряжения на линии, % от номинала (оценка, активная нагрузка)."""
    if current_a <= 0 or length_m <= 0 or cable_mm2 <= 0 or voltage <= 0:
        return 0.0
    coeff = 2.0 if phases == 1 else math.sqrt(3)
    drop_v = coeff * current_a * length_m * RESISTIVITY_COPPER / cable_mm2
    return round(drop_v / voltage * 100, 2)


def calc_line(point: dict, voltage: int, room_area_m2: float | None = None, phases: int = 1) -> dict:
    ptype = str(ensure(point.get("type"), "other")).lower()
    defaults = DEFAULT_BY_TYPE.get(ptype, DEFAULT_BY_TYPE["other"])
    power_w = float(ensure(point.get("power_w"), 0) or 0)
    cos_phi = float(ensure(point.get("cos_phi"), defaults["cos_phi"]) or defaults["cos_phi"])
    voltage = int(ensure(point.get("voltage_v"), voltage) or voltage)
    phases = int(ensure(point.get("phases"), phases) or phases)
    if power_w > 0:
        if phases == 3:
            current_a = power_w / (math.sqrt(3) * voltage * cos_phi)
        else:
            current_a = power_w / (voltage * cos_phi)
    else:
        current_a = 0.0

    # start with typical solution, then tighten by current
    cable = float(defaults["cable"])
    breaker = int(defaults["breaker"])
    notes = []

    if power_w > 0:
        breaker_by_current = pick_breaker(current_a)
        if breaker_by_current > breaker:
            breaker = breaker_by_current
            notes.append("номинал автомата увеличен по расчётному току")
        cable_by_breaker = pick_cable(breaker, current_a)
        if cable_by_breaker > cable:
            cable = cable_by_breaker
            notes.append("сечение кабеля увеличено под выбранный автомат/ток")
    else:
        notes.append("[ПРОВЕРИТЬ] мощность не указана, выбрано типовое решение")

    # cable/breaker compatibility
    if CABLE_MAX_BREAKER.get(cable, 0) < breaker:
        for s in CABLE_SECTIONS:
            if CABLE_MAX_BREAKER[s] >= breaker:
                cable = s
                notes.append("сечение поднято для соответствия автомату")
                break

    # length
    length_m, length_src = estimate_length_m(point, room_area_m2)
    if length_src == "оценка":
        notes.append("длина кабеля оценочная (уточнить по трассе)")

    # special notes
    if ptype in ("cooktop", "electric_stove") and power_w >= 7000 and phases == 1:
        notes.append("[ПРОВЕРИТЬ] большая мощность: проверить возможность 1Ф/3Ф подключения и ввод")
    if current_a > 32 and phases == 1:
        notes.append("[ПРОВЕРИТЬ] ток > 32А на 1Ф: проверить ввод, сечение и способ прокладки")
    if ptype in ("bathroom",):
        notes.append("влажная зона: требуется защита УЗО/дифавтомат")
    drop_pct = voltage_drop_pct(current_a, length_m, cable, voltage, phases)
    drop_limit = MAX_VOLTAGE_DROP_PCT_LIGHTING if ptype == "lighting" else MAX_VOLTAGE_DROP_PCT
    if drop_pct > drop_limit:
        notes.append(f"[ПРОВЕРИТЬ] падение напряжения {drop_pct:g}% > {drop_limit:g}%: увеличить сечение или сократить линию")

    return {
        "type": ptype,
        "room": ensure(point.get("room"), "[Комната]"),
        "name": ensure(point.get("name"), "[Прибор/линия]"),
        "power_w": power_w,
        "voltage_v": voltage,
        "phases": phases,
        "cos_phi": cos_phi,
        "current_a": round(current_a, 2),
        "voltage_drop_pct": drop_pct,
        "breaker_a": breaker,
        "breaker_curve": ensure(point.get("breaker_curve"), "C"),
        "cable_mm2": cable,
        "cable_type": ensure(point.get("cable_type"), "ВВГнг(А)-LS"),
        "rcd": ensure(point.get("rcd"), defaults["rcd"]),
        "rcd_type": ensure(point.get("rcd_type"), defaults["rcd_type"]),
        "length_m": length_m,
        "length_src": length_src,
        "note": "; ".join(notes),
    }


def configure_stdout() -> None:
    """UTF-8 для stdout/stderr: русский текст не ломается в консоли и пайпах."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--out", default="out")
    args = ap.parse_args()

    configure_stdout()
    data = json.loads(Path(args.input).read_text(encoding="utf-8"))
    phases = int(ensure(data.get("phases"), 1) or 1)
    default_voltage = 400 if phases == 3 else 230
    voltage = int(ensure(data.get("voltage_v"), default_voltage) or default_voltage)
    obj = data.get("object", {})
    order_id = safe_name(data.get("order_id"), datetime.now().strftime("%Y%m%d-%H%M%S"))
    slug = safe_name(data.get("slug"), "scheme")
    out_dir = Path(args.out) / f"{order_id}-{slug}"
    out_dir.mkdir(parents=True, exist_ok=True)

    rooms_meta = {r.get("name"): r for r in data.get("rooms", []) if r.get("name")}
    reserve_pct = float(ensure(data.get("reserve_pct"), 10) or 10)
    points = data.get("points", [])
    lines = []
    for i, p in enumerate(points, 1):
        room_name = ensure(p.get("room"), "")
        room_area = None
        if room_name in rooms_meta:
            room_area = rooms_meta[room_name].get("area_m2")
        if p.get("room_area_m2"):
            room_area = p.get("room_area_m2")
        room_area = float(room_area) if room_area else None
        line = calc_line(p, voltage, room_area_m2=room_area, phases=phases)
        line["line_no"] = f"L{i}"
        lines.append(line)

    # scheme.csv
    csv_path = out_dir / "scheme.csv"
    headers = ["line_no","room","name","type","power_w","voltage_v","phases","current_a","voltage_drop_pct","cable_type","cable_mm2","breaker_a","breaker_curve","rcd","rcd_type","length_m","length_src","note"]
    import csv
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=headers)
        w.writeheader()
        for ln in lines:
            w.writerow({k: ln.get(k, "") for k in headers})

    # scheme.md
    md = []
    md.append(f"# Схема электропроводки (нумерованные линии)")
    md.append("")
    md.append(f"Дата: {ensure(data.get('date'), datetime.now().strftime('%Y-%m-%d'))}  ")
    md.append(f"Объект: {ensure(obj.get('region'))}, {ensure(obj.get('city'))}, {ensure(obj.get('address'))}  ")
    md.append(f"Тип объекта: {ensure(obj.get('type'))}  ")
    md.append(f"Напряжение: {voltage} В, фаз: {phases}  ")
    md.append("")
    md.append("## Линии")
    md.append("")
    md.append("| № | Комната | Прибор/линия | Мощность, Вт | Ток, А | Кабель | Сечение, мм² | Длина, м | Падение, % | Автомат | УЗО/диф | Примечание |")
    md.append("|---|---|---|---:|---:|---|---:|---:|---:|---|---|---|")
    for ln in lines:
        md.append(f"| {ln['line_no']} | {ln['room']} | {ln['name']} | {ln['power_w']:g} | {ln['current_a']} | {ln['cable_type']} | {ln['cable_mm2']:g} | {ln['length_m']:g} ({ln['length_src']}) | {ln['voltage_drop_pct']} | {ln['breaker_curve']}{ln['breaker_a']} | {ln['rcd']} ({ln['rcd_type']}) | {ln['note']} |")
    md.append("")
    md.append("## По комнатам (для монтажа)")
    md.append("")
    rooms = []
    seen = set()
    for ln in lines:
        if ln["room"] not in seen:
            rooms.append(ln["room"])
            seen.add(ln["room"])
    for room in rooms:
        md.append(f"### {room}")
        md.append("")
        for ln in lines:
            if ln["room"] != room:
                continue
            md.append(f"- **{ln['line_no']}** — {ln['name']}: кабель {ln['cable_type']} 3x{ln['cable_mm2']:g}, автомат {ln['breaker_curve']}{ln['breaker_a']}, УЗО/диф {ln['rcd']}" + (f" — {ln['note']}" if ln['note'] else ""))
        md.append("")
    md.append("## Итоги по материалам (ориентир)")
    md.append("")
    from collections import Counter
    cable_counts = Counter()
    cable_meters = Counter()
    breaker_counts = Counter()
    for ln in lines:
        key = (ln['cable_type'], ln['cable_mm2'])
        cable_counts[key] += 1
        cable_meters[key] += float(ln.get('length_m') or 0)
        breaker_counts[(ln['breaker_curve'], ln['breaker_a'], 1)] += 1

    md.append("### Кабели (метраж для закупки)")
    md.append("")
    md.append(f"Запас: {reserve_pct:g}% (оценка).")
    md.append("")
    md.append("| Кабель | Маркировка | Сечение, мм² | Линий | Длина, м | Длина с запасом, м |")
    md.append("|---|---|---:|---:|---:|---:|")
    for (ctype, cmm), cnt in sorted(cable_counts.items(), key=lambda x: x[0][1]):
        meters = round(cable_meters[(ctype, cmm)], 1)
        meters_r = math.ceil(meters * (1 + reserve_pct/100))
        md.append(f"| {ctype} | {ctype} 3x{cmm:g} | {cmm:g} | {cnt} | {meters:g} | {meters_r} |")
    md.append("")
    md.append("### Автоматы")
    md.append("")
    md.append("| Автомат | Кол-во |")
    md.append("|---|---:|")
    for (curve, rating, _), cnt in sorted(breaker_counts.items(), key=lambda x: x[0][1]):
        md.append(f"| {curve}{rating} 1P | {cnt} |")
    md.append("")
    md.append("## Допущения (важно)")
    md.append("")
    md.append(f"- Расчёт тока: I = P / (U × cosφ) для 1Ф, I = P / (√3 × U × cosφ) для 3Ф (напряжение {voltage} В, фаз: {phases}).")
    md.append(f"- Падение напряжения: оценка для меди, порог {MAX_VOLTAGE_DROP_PCT_LIGHTING:g}% для освещения и {MAX_VOLTAGE_DROP_PCT:g}% для остальных линий.")
    md.append("- Сечения подобраны по типовым бытовым соответствиям медного кабеля и выбранному автомату (консервативный ориентир).")
    md.append(f"- Длина кабеля: если не задана, оценена по типу точки/площади комнаты + запас на трассу; к итогу добавлен запас {reserve_pct:g}%. Перед закупкой уточнить по фактической трассе.")
    md.append("- Для влажных зон/мощных потребителей предусмотрена защита УЗО/дифавтоматом (проверить тип и уставку).")
    md.append("- Перед монтажом обязательно проверить: фактическую мощность приборов, длину линий, способ прокладки, падение напряжения, селективность и требования актуальных норм РФ (ПУЭ, профильные СП/ГОСТ).")
    md.append("- Строки с пометкой [ПРОВЕРИТЬ] требуют ручного подтверждения.")
    (out_dir / "scheme.md").write_text("\n".join(md) + "\n", encoding="utf-8")

    # panel-spec.md
    ps = []
    ps.append("# Спецификация щита (по расчёту линий)")
    ps.append("")
    ps.append(f"Объект: {ensure(obj.get('region'))}, {ensure(obj.get('city'))}, {ensure(obj.get('address'))}")
    ps.append("")
    ps.append("## Линии")
    ps.append("")
    ps.append("| Поз. | Линия | Комната | Нагрузка | Кабель | Автомат | УЗО/диф |")
    ps.append("|---|---|---|---|---|---|---|")
    for idx, ln in enumerate(lines, 1):
        ps.append(f"| {idx} | {ln['line_no']} | {ln['room']} | {ln['name']} ({ln['power_w']:g} Вт) | {ln['cable_type']} 3x{ln['cable_mm2']:g} | {ln['breaker_curve']}{ln['breaker_a']} | {ln['rcd']} |")
    ps.append("")
    (out_dir / "panel-spec.md").write_text("\n".join(ps) + "\n", encoding="utf-8")

    # materials.csv
    mat_path = out_dir / "materials.csv"
    with mat_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["type","name","spec","qty","unit","note"])
        for (curve, rating, _), cnt in sorted(breaker_counts.items(), key=lambda x: x[0][1]):
            w.writerow(["breaker", f"Автомат {curve}{rating}", f"{curve}{rating} 1P", cnt, "шт", ""])
        for (ctype, cmm), cnt in sorted(cable_counts.items(), key=lambda x: x[0][1]):
            meters = round(cable_meters[(ctype, cmm)], 1)
            meters_r = math.ceil(meters * (1 + reserve_pct/100))
            w.writerow(["cable", f"Кабель {ctype}", f"3x{cmm:g}", meters_r, "м", f"линий: {cnt}, расчёт: {meters:g} м + запас {reserve_pct:g}%"])

    # save input
    (out_dir / "input.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"Создано: {out_dir}")
    print(f"Линий: {len(lines)}")


if __name__ == "__main__":
    main()
