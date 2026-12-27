#!/usr/bin/env python3
"""Строит нумерованную схему линий, спецификацию щита и материалы из вводных.

Пример:
  python scripts/build_scheme.py --input examples/sample-house.json --out out

Важно: результат — расчётный черновик. Перед монтажом проверить по фактической нагрузке,
длине линий, способу прокладки, условиям объекта и актуальным нормам РФ.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

BREAKER_RATINGS = [6, 10, 16, 20, 25, 32, 40, 50, 63]
CABLE_SECTIONS = [1.5, 2.5, 4, 6, 10, 16]

# Консервативные бытовые соответствия (медь, типовые условия прокладки).
# Это ориентир для черновика, не замена проектному расчёту по ПУЭ/ГОСТ/СП.
# Значения намеренно консервативны: при пограничных случаях лучше поднять сечение.
CABLE_MAX_BREAKER = {
    1.5: 10,
    2.5: 16,
    4.0: 25,
    6.0: 32,
    10.0: 50,
    16.0: 63,
}

# Рекомендуемая стартовая конфигурация для типовых линий
DEFAULT_BY_TYPE = {
    "lighting":       {"cable": 1.5, "breaker": 10, "rcd": "30mA", "rcd_type": "A", "cos_phi": 1.0},
    "socket":         {"cable": 2.5, "breaker": 16, "rcd": "30mA", "rcd_type": "A", "cos_phi": 0.95},
    "kitchen_socket": {"cable": 2.5, "breaker": 16, "rcd": "30mA", "rcd_type": "A", "cos_phi": 0.95},
    "bathroom":       {"cable": 2.5, "breaker": 16, "rcd": "30mA", "rcd_type": "A", "cos_phi": 0.95},
    "ac":             {"cable": 2.5, "breaker": 16, "rcd": "30mA", "rcd_type": "A", "cos_phi": 0.95},
    "water_heater":   {"cable": 2.5, "breaker": 16, "rcd": "30mA", "rcd_type": "A", "cos_phi": 1.0},
    "washing_machine":{"cable": 2.5, "breaker": 16, "rcd": "30mA", "rcd_type": "A", "cos_phi": 0.95},
    "dishwasher":     {"cable": 2.5, "breaker": 16, "rcd": "30mA", "rcd_type": "A", "cos_phi": 0.95},
    "fridge":         {"cable": 2.5, "breaker": 16, "rcd": "30mA", "rcd_type": "A", "cos_phi": 0.95},
    "oven":           {"cable": 4.0, "breaker": 20, "rcd": "30mA", "rcd_type": "A", "cos_phi": 1.0},
    "cooktop":        {"cable": 6.0, "breaker": 32, "rcd": "30mA", "rcd_type": "A", "cos_phi": 1.0},
    "electric_stove": {"cable": 6.0, "breaker": 32, "rcd": "30mA", "rcd_type": "A", "cos_phi": 1.0},
    "floor_heating":  {"cable": 2.5, "breaker": 16, "rcd": "30mA", "rcd_type": "A", "cos_phi": 1.0},
    "other":          {"cable": 2.5, "breaker": 16, "rcd": "30mA", "rcd_type": "A", "cos_phi": 0.95},
}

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


def as_float(value, default: float = 0.0) -> float:
    try:
        if value is None or (isinstance(value, str) and not value.strip()):
            return default
        return float(value)
    except Exception:
        return default


def as_int(value, default: int = 0) -> int:
    try:
        if value is None or (isinstance(value, str) and not value.strip()):
            return default
        return int(float(value))
    except Exception:
        return default


def normalize_phases(value, voltage_v: int) -> int:
    if isinstance(value, str):
        v = value.strip().lower()
        if v in {"3", "3f", "3ф", "three", "трехфаз", "трёхфаз", "380"}:
            return 3
        if v in {"1", "1f", "1ф", "one", "однофаз", "220", "230"}:
            return 1
    p = as_int(value, 0)
    if p in (1, 3):
        return p
    return 3 if voltage_v >= 380 else 1


def pick_breaker(current_a: float) -> int:
    # Небольшой запас к расчётному току, затем ближайший стандартный номинал.
    need = current_a * 1.1
    for r in BREAKER_RATINGS:
        if r >= need:
            return r
    return BREAKER_RATINGS[-1]


def cable_for_breaker(breaker_a: int) -> float | None:
    for s in CABLE_SECTIONS:
        if CABLE_MAX_BREAKER[s] >= breaker_a:
            return s
    return None


def voltage_drop_pct(length_m: float, current_a: float, mm2: float, voltage_v: int, phases: int) -> float:
    if length_m <= 0 or current_a <= 0 or mm2 <= 0 or voltage_v <= 0:
        return 0.0
    rho = 0.0175  # медь, Ом*мм2/м
    if phases == 3:
        drop_v = (1.732 * rho * length_m * current_a) / mm2
    else:
        drop_v = (2 * rho * length_m * current_a) / mm2
    return (drop_v / voltage_v) * 100


def estimate_length_m(point: dict, room_area_m2: float | None) -> tuple[float, str]:
    """Estimate cable length. If length given, use it. Else rough estimate."""
    if point.get("length_m") not in (None, ""):
        return as_float(point.get("length_m"), 0.0), "указана"
    ptype = str(ensure(point.get("type"), "other")).lower()
    base = float(DEFAULT_LENGTH_BY_TYPE.get(ptype, 12))
    # грубая поправка на площадь комнаты
    if room_area_m2 and room_area_m2 > 10:
        base += (room_area_m2 - 10) / 5
    # запас на опуски/подъёмы/подключение
    base += 3
    return round(base, 1), "оценка"


def calc_line(point: dict, default_voltage: int, default_phases: int, room_area_m2: float | None = None) -> dict:
    ptype = str(ensure(point.get("type"), "other")).lower()
    defaults = DEFAULT_BY_TYPE.get(ptype, DEFAULT_BY_TYPE["other"])
    power_w = as_float(point.get("power_w"), 0.0)
    cos_phi = as_float(point.get("cos_phi"), defaults["cos_phi"])
    voltage = as_int(point.get("voltage_v"), default_voltage) or default_voltage
    phases = normalize_phases(point.get("phases"), voltage)
    if phases != 3:
        phases = default_phases if default_phases in (1, 3) else phases

    if phases == 3:
        current_a = power_w / (1.732 * voltage * cos_phi) if power_w > 0 else 0.0
    else:
        current_a = power_w / (voltage * cos_phi) if power_w > 0 else 0.0

    cable = float(defaults["cable"])
    breaker = int(defaults["breaker"])
    notes: list[str] = []

    if power_w <= 0:
        notes.append("[ПРОВЕРИТЬ] мощность не указана, выбрано типовое решение")
    else:
        breaker_by_current = pick_breaker(current_a)
        if breaker_by_current > breaker:
            breaker = breaker_by_current
            notes.append("номинал автомата увеличен по расчётному току")
        required_cable = cable_for_breaker(breaker)
        if required_cable is None:
            notes.append("[ПРОВЕРИТЬ] ток слишком большой для типовых бытовых сечений таблицы")
            required_cable = CABLE_SECTIONS[-1]
        if required_cable > cable:
            cable = required_cable
            notes.append("сечение кабеля увеличено под выбранный автомат/ток")

    # Не допускаем автомат выше консервативного предела для сечения.
    max_breaker = CABLE_MAX_BREAKER.get(cable, 0)
    if breaker > max_breaker:
        fixed = cable_for_breaker(breaker)
        if fixed is not None:
            cable = fixed
            max_breaker = CABLE_MAX_BREAKER.get(cable, max_breaker)
            notes.append("сечение поднято, чтобы автомат не превышал предел для кабеля")
        else:
            notes.append("[ПРОВЕРИТЬ] автомат превышает предел для выбранного сечения")

    # Если линия мощная на 1 фазе — предупреждаем.
    if phases == 1 and power_w >= 7000:
        notes.append("[ПРОВЕРИТЬ] большая мощность на 1 фазе: проверить ввод, допуск и возможность 3Ф подключения")
    if phases == 1 and current_a > 32:
        notes.append("[ПРОВЕРИТЬ] ток > 32А на 1Ф: проверить ввод, сечение, способ прокладки и коммутацию")
    if phases == 1 and current_a > 40:
        notes.append("[ПРОВЕРИТЬ] ток > 40А: рассмотреть 3-фазное питание/разделение нагрузки")

    length_m, length_src = estimate_length_m(point, room_area_m2)
    if length_src == "оценка":
        notes.append("длина кабеля оценочная (уточнить по трассе)")

    vdrop = voltage_drop_pct(length_m, current_a, cable, voltage, phases)
    if vdrop > 5:
        notes.append(f"[ПРОВЕРИТЬ] падение напряжения ~{vdrop:.1f}% (>5%): увеличить сечение/укоротить линию")
    elif vdrop > 3:
        notes.append(f"падение напряжения ~{vdrop:.1f}% (погранично, проверить по факту)")

    if ptype == "bathroom":
        notes.append("влажная зона: требуется защита УЗО/дифавтомат, IP и зоны ванной")
    if ptype in ("cooktop", "electric_stove", "oven") and power_w > 0:
        notes.append("мощная кухонная линия: проверить отдельную линию и схему щита")
    if phases == 3:
        notes.append("3-фазная линия: проверить количество полюсов автомата и УЗО/диф")

    # Убираем дубли
    deduped = []
    seen = set()
    for n in notes:
        if n not in seen:
            deduped.append(n)
            seen.add(n)

    breaker_poles = 3 if phases == 3 else 1
    return {
        "type": ptype,
        "room": ensure(point.get("room"), "[Комната]"),
        "name": ensure(point.get("name"), "[Прибор/линия]"),
        "power_w": power_w,
        "voltage_v": voltage,
        "phases": phases,
        "cos_phi": cos_phi,
        "current_a": round(current_a, 2),
        "breaker_a": breaker,
        "breaker_curve": ensure(point.get("breaker_curve"), "C"),
        "breaker_poles": breaker_poles,
        "cable_mm2": cable,
        "cable_type": ensure(point.get("cable_type"), "ВВГнг(А)-LS"),
        "rcd": ensure(point.get("rcd"), defaults["rcd"]),
        "rcd_type": ensure(point.get("rcd_type"), defaults["rcd_type"]),
        "length_m": length_m,
        "length_src": length_src,
        "voltage_drop_pct": round(vdrop, 2),
        "note": "; ".join(deduped),
    }


def collect_materials(lines: list[dict], reserve_pct: float) -> tuple[list[dict], dict]:
    cable_counts: Counter = Counter()
    cable_meters: Counter = Counter()
    breaker_counts: Counter = Counter()
    rcd_items: list[dict] = []

    for ln in lines:
        key = (ln["cable_type"], ln["cable_mm2"], ln["phases"])
        cable_counts[key] += 1
        cable_meters[key] += float(ln.get("length_m") or 0)
        breaker_counts[(ln["breaker_curve"], ln["breaker_a"], ln["breaker_poles"])] += 1
        rcd_items.append({
            "line_no": ln["line_no"],
            "name": ln["name"],
            "rcd": ln.get("rcd"),
            "rcd_type": ln.get("rcd_type"),
            "phases": ln["phases"],
        })

    rows: list[dict] = []

    # Вводной аппарат/щит — как обязательные позиции для уточнения.
    rows.append({"type": "input", "name": "Вводной автомат/выключатель нагрузки", "spec": "[УТОЧНИТЬ по вводу/нагрузке]", "qty": 1, "unit": "шт", "note": "подбор по выделенной мощности и току ввода"})
    rows.append({"type": "panel", "name": "Щит распределительный", "spec": "[УТОЧНИТЬ по числу модулей]", "qty": 1, "unit": "шт", "note": "заложить резерв модулей"})
    rows.append({"type": "bus", "name": "Шины N/PE", "spec": "[УТОЧНИТЬ]", "qty": 1, "unit": "компл", "note": ""})

    for (curve, rating, poles), cnt in sorted(breaker_counts.items(), key=lambda x: (x[0][2], x[0][1], x[0][0])):
        rows.append({
            "type": "breaker",
            "name": f"Автомат {curve}{rating}",
            "spec": f"{curve}{rating} {poles}P",
            "qty": cnt,
            "unit": "шт",
            "note": "",
        })

    # УЗО/диф — группировка зависит от схемы щита; даём честную рекомендацию.
    rcd_groups: Counter = Counter()
    for r in rcd_items:
        rcd_groups[(r["rcd"], r["rcd_type"], r["phases"])] += 1
    for (rcd, rcd_type, phases), cnt in sorted(rcd_groups.items(), key=lambda x: (x[0][2], str(x[0][0]))):
        poles = 2 if phases == 1 else 4
        rows.append({
            "type": "rcd",
            "name": "УЗО/дифавтомат (рекомендация по линиям)",
            "spec": f"{rcd}, тип {rcd_type}, {poles}P",
            "qty": cnt,
            "unit": "линий",
            "note": "[УТОЧНИТЬ] группировка по щиту: можно объединять линии, где это допустимо",
        })

    for (ctype, cmm, phases), cnt in sorted(cable_counts.items(), key=lambda x: (x[0][2], x[0][1], x[0][0])):
        meters = round(cable_meters[(ctype, cmm, phases)], 1)
        meters_r = math.ceil(meters * (1 + reserve_pct / 100))
        cores = "5x" if phases == 3 else "3x"
        rows.append({
            "type": "cable",
            "name": f"Кабель {ctype}",
            "spec": f"{cores}{cmm:g}",
            "qty": meters_r,
            "unit": "м",
            "note": f"линий: {cnt}, расчёт: {meters:g} м + запас {reserve_pct:g}%",
        })

    summary = {
        "cable_counts": cable_counts,
        "cable_meters": cable_meters,
        "breaker_counts": breaker_counts,
        "rcd_groups": rcd_groups,
    }
    return rows, summary


def render_scheme_md(data: dict, lines: list[dict], obj: dict, voltage: int, phases: int, reserve_pct: float, summary: dict) -> str:
    md: list[str] = []
    md.append("# Схема электропроводки (нумерованные линии)")
    md.append("")
    md.append(f"Дата: {ensure(data.get('date'), datetime.now().strftime('%Y-%m-%d'))}  ")
    md.append(f"Объект: {ensure(obj.get('region'))}, {ensure(obj.get('city'))}, {ensure(obj.get('address'))}  ")
    md.append(f"Тип объекта: {ensure(obj.get('type'))}  ")
    md.append(f"Напряжение/фазы (по умолчанию): {voltage} В, {phases}Ф  ")
    md.append("")
    md.append("## Линии")
    md.append("")
    md.append("| № | Комната | Прибор/линия | Мощность, Вт | Фазы | Ток, А | Кабель | Сечение, мм² | Длина, м | Падение, % | Автомат | УЗО/диф | Примечание |")
    md.append("|---|---|---|---:|---:|---:|---|---:|---:|---:|---|---|---|")
    for ln in lines:
        cores = "5x" if ln["phases"] == 3 else "3x"
        md.append(
            f"| {ln['line_no']} | {ln['room']} | {ln['name']} | {ln['power_w']:g} | {ln['phases']} | {ln['current_a']} | "
            f"{ln['cable_type']} {cores}{ln['cable_mm2']:g} | {ln['cable_mm2']:g} | {ln['length_m']:g} ({ln['length_src']}) | "
            f"{ln['voltage_drop_pct']:.2f} | {ln['breaker_curve']}{ln['breaker_a']} {ln['breaker_poles']}P | {ln['rcd']} ({ln['rcd_type']}) | {ln['note']} |"
        )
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
            cores = "5x" if ln["phases"] == 3 else "3x"
            note = f" — {ln['note']}" if ln["note"] else ""
            md.append(
                f"- **{ln['line_no']}** — {ln['name']}: кабель {ln['cable_type']} {cores}{ln['cable_mm2']:g}, "
                f"автомат {ln['breaker_curve']}{ln['breaker_a']} {ln['breaker_poles']}P, УЗО/диф {ln['rcd']} ({ln['rcd_type']}){note}"
            )
        md.append("")

    md.append("## Итоги по материалам (ориентир)")
    md.append("")
    md.append("### Кабели (метраж для закупки)")
    md.append("")
    md.append(f"Запас: {reserve_pct:g}% (оценка).")
    md.append("")
    md.append("| Кабель | Маркировка | Фазы | Сечение, мм² | Линий | Длина, м | Длина с запасом, м |")
    md.append("|---|---|---:|---:|---:|---:|---:|")
    for (ctype, cmm, phases_), cnt in sorted(summary["cable_counts"].items(), key=lambda x: (x[0][2], x[0][1], x[0][0])):
        meters = round(summary["cable_meters"][(ctype, cmm, phases_)], 1)
        meters_r = math.ceil(meters * (1 + reserve_pct / 100))
        cores = "5x" if phases_ == 3 else "3x"
        md.append(f"| {ctype} | {ctype} {cores}{cmm:g} | {phases_} | {cmm:g} | {cnt} | {meters:g} | {meters_r} |")
    md.append("")

    md.append("### Автоматы")
    md.append("")
    md.append("| Автомат | Полюсов | Кол-во |")
    md.append("|---|---:|---:|")
    for (curve, rating, poles), cnt in sorted(summary["breaker_counts"].items(), key=lambda x: (x[0][2], x[0][1], x[0][0])):
        md.append(f"| {curve}{rating} | {poles}P | {cnt} |")
    md.append("")

    md.append("### УЗО/дифавтоматы (рекомендация по линиям)")
    md.append("")
    md.append("| Защита | Тип | Полюсов | Линий | Примечание |")
    md.append("|---|---|---:|---:|---|")
    for (rcd, rcd_type, phases_), cnt in sorted(summary["rcd_groups"].items(), key=lambda x: (x[0][2], str(x[0][0]))):
        poles = 2 if phases_ == 1 else 4
        md.append(f"| {rcd} | {rcd_type} | {poles}P | {cnt} | [УТОЧНИТЬ] группировка по схеме щита |")
    md.append("")

    md.append("## Допущения (важно)")
    md.append("")
    md.append("- Расчёт тока: 1Ф — I = P / (U × cosφ), 3Ф — I = P / (√3 × U × cosφ).")
    md.append("- Сечения подобраны по консервативным бытовым соответствиям медного кабеля и выбранному автомату (черновик).")
    md.append(f"- Длина кабеля: если не задана, оценена по типу точки/площади комнаты + запас на трассу; к итогу добавлен запас {reserve_pct:g}%.")
    md.append("- Падение напряжения рассчитано ориентировочно для меди (ρ=0.0175 Ом·мм²/м). При пограничных значениях нужен точный расчёт.")
    md.append("- УЗО/дифавтоматы указаны как рекомендация по линиям; фактическая группировка выполняется по схеме щита.")
    md.append("- Перед монтажом обязательно проверить: фактическую мощность, длину и способ прокладки, падение напряжения, селективность, ток КЗ, условия ввода и требования актуальных норм РФ (ПУЭ, СП, ГОСТ).")
    md.append("- Строки с пометкой [ПРОВЕРИТЬ] требуют ручного подтверждения.")
    return "\n".join(md) + "\n"


def render_panel_md(obj: dict, lines: list[dict], input_voltage: int, input_phases: int) -> str:
    ps: list[str] = []
    ps.append("# Спецификация щита (по расчёту линий)")
    ps.append("")
    ps.append(f"Объект: {ensure(obj.get('region'))}, {ensure(obj.get('city'))}, {ensure(obj.get('address'))}")
    ps.append(f"Ввод (по умолчанию): {input_voltage} В, {input_phases}Ф")
    ps.append("")
    ps.append("## Линии")
    ps.append("")
    ps.append("| Поз. | Линия | Комната | Нагрузка | Кабель | Автомат | УЗО/диф | Падение, % |")
    ps.append("|---|---|---|---|---|---|---|---:|")
    for idx, ln in enumerate(lines, 1):
        cores = "5x" if ln["phases"] == 3 else "3x"
        ps.append(
            f"| {idx} | {ln['line_no']} | {ln['room']} | {ln['name']} ({ln['power_w']:g} Вт) | "
            f"{ln['cable_type']} {cores}{ln['cable_mm2']:g} | {ln['breaker_curve']}{ln['breaker_a']} {ln['breaker_poles']}P | "
            f"{ln['rcd']} ({ln['rcd_type']}) | {ln['voltage_drop_pct']:.2f} |"
        )
    ps.append("")
    ps.append("## Узлы щита (уточнить)")
    ps.append("")
    ps.append("| Узел | Рекомендация | Примечание |")
    ps.append("|---|---|---|")
    ps.append("| Вводной автомат/рубильник | [УТОЧНИТЬ по вводу/нагрузке] | подобрать по выделенной мощности |")
    ps.append("| УЗО/дифавтоматы | см. таблицу линий | [УТОЧНИТЬ] группировка по схеме щита |")
    ps.append("| Реле напряжения | [ОПЦИЯ] | по необходимости |")
    ps.append("| УЗИП | [ОПЦИЯ] | для частного дома/уязвимого ввода |")
    return "\n".join(ps) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--out", default="out")
    args = ap.parse_args()

    data = json.loads(Path(args.input).read_text(encoding="utf-8"))
    voltage = as_int(data.get("voltage_v"), 230) or 230
    phases = normalize_phases(data.get("phases"), voltage)
    obj = data.get("object", {})
    order_id = safe_name(data.get("order_id"), datetime.now().strftime("%Y%m%d-%H%M%S"))
    slug = safe_name(data.get("slug"), "scheme")
    out_dir = Path(args.out) / f"{order_id}-{slug}"
    out_dir.mkdir(parents=True, exist_ok=True)

    rooms_meta = {r.get("name"): r for r in data.get("rooms", []) if r.get("name")}
    reserve_pct = as_float(data.get("reserve_pct"), 10.0)
    points = data.get("points", [])
    lines = []
    for i, p in enumerate(points, 1):
        room_name = ensure(p.get("room"), "")
        room_area = None
        if room_name in rooms_meta:
            room_area = rooms_meta[room_name].get("area_m2")
        if p.get("room_area_m2") not in (None, ""):
            room_area = p.get("room_area_m2")
        room_area = as_float(room_area, 0.0) or None
        line = calc_line(p, voltage, phases, room_area_m2=room_area)
        line["line_no"] = f"L{i}"
        lines.append(line)

    materials_rows, summary = collect_materials(lines, reserve_pct)

    # scheme.csv
    csv_path = out_dir / "scheme.csv"
    headers = [
        "line_no", "room", "name", "type", "power_w", "voltage_v", "phases", "current_a",
        "cable_type", "cable_mm2", "breaker_a", "breaker_curve", "breaker_poles", "rcd", "rcd_type",
        "length_m", "length_src", "voltage_drop_pct", "note",
    ]
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=headers)
        w.writeheader()
        for ln in lines:
            w.writerow({k: ln.get(k, "") for k in headers})

    (out_dir / "scheme.md").write_text(render_scheme_md(data, lines, obj, voltage, phases, reserve_pct, summary), encoding="utf-8")
    (out_dir / "panel-spec.md").write_text(render_panel_md(obj, lines, voltage, phases), encoding="utf-8")

    # materials.csv
    mat_path = out_dir / "materials.csv"
    with mat_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["type", "name", "spec", "qty", "unit", "note"])
        w.writeheader()
        for row in materials_rows:
            w.writerow(row)

    # input.json
    (out_dir / "input.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"Создано: {out_dir}")
    print(f"Линий: {len(lines)}")


if __name__ == "__main__":
    main()
