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

BREAKER_RATINGS = [6, 10, 16, 20, 25, 32, 40, 50, 63, 80, 100]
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

# Ориентировочная допустимая токовая нагрузка (А), медь, PVC, 1 цепь, до 30C.
# Упрощённая таблица для черновика. Реальный выбор зависит от ПУЭ/ГОСТ, способа прокладки и условий.
AMPACITY_BASE = {
    1.5:  {"concealed": 15, "conduit": 15, "air": 21, "tray": 19, "cable_channel": 17},
    2.5:  {"concealed": 21, "conduit": 20, "air": 27, "tray": 25, "cable_channel": 24},
    4.0:  {"concealed": 27, "conduit": 25, "air": 36, "tray": 34, "cable_channel": 32},
    6.0:  {"concealed": 34, "conduit": 34, "air": 46, "tray": 43, "cable_channel": 41},
    10.0: {"concealed": 50, "conduit": 47, "air": 63, "tray": 60, "cable_channel": 57},
    16.0: {"concealed": 80, "conduit": 75, "air": 85, "tray": 80, "cable_channel": 76},
}

INSTALL_METHOD_ALIASES = {
    "concealed": "concealed",
    "hidden": "concealed",
    "wall": "concealed",
    "штроба": "concealed",
    "в_стене": "concealed",
    "в стене": "concealed",
    "conduit": "conduit",
    "pipe": "conduit",
    "гофра": "conduit",
    "труба": "conduit",
    "air": "air",
    "open": "air",
    "открыто": "air",
    "tray": "tray",
    "лоток": "tray",
    "cable_channel": "cable_channel",
    "канал": "cable_channel",
    "кабель-канал": "cable_channel",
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

SPLITTABLE_TYPES = {"socket", "kitchen_socket", "floor_heating", "lighting", "other"}
NON_SPLITTABLE_TYPES = {"cooktop", "electric_stove", "oven", "water_heater", "washing_machine", "dishwasher", "fridge", "ac", "bathroom"}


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


def normalize_install_method(value: str | None) -> str:
    if not value:
        return "concealed"
    v = str(value).strip().lower()
    return INSTALL_METHOD_ALIASES.get(v, v if v in AMPACITY_BASE[1.5] else "concealed")


def temp_factor(ambient_c: float) -> float:
    # PVC insulation, base 25C. Conservative simplified table.
    if ambient_c <= 25:
        return 1.0
    if ambient_c <= 30:
        return 0.94
    if ambient_c <= 35:
        return 0.87
    if ambient_c <= 40:
        return 0.79
    if ambient_c <= 45:
        return 0.71
    if ambient_c <= 50:
        return 0.62
    return 0.55


def bundling_factor(cables: int) -> float:
    n = max(1, int(cables))
    if n <= 1:
        return 1.0
    if n == 2:
        return 0.8
    if n == 3:
        return 0.7
    if n == 4:
        return 0.65
    if n <= 6:
        return 0.6
    return 0.5


def effective_ampacity(mm2: float, method: str, ambient_c: float, bundled: int) -> float:
    base = AMPACITY_BASE.get(mm2, {}).get(method)
    if base is None:
        base = AMPACITY_BASE.get(mm2, {}).get("concealed", 0)
    return base * temp_factor(ambient_c) * bundling_factor(bundled)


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


def line_impedance_ohm(length_m: float, mm2: float, phases: int) -> float:
    if length_m <= 0 or mm2 <= 0:
        return 0.0
    rho = 0.0175
    if phases == 3:
        # single conductor loop approximation not used for 3ph; return phase conductor R
        return (rho * length_m) / mm2
    # 1ph loop (phase + N/PE) simplified
    return (2 * rho * length_m) / mm2


def short_circuit_check(line: dict, supply_z_ohm: float | None) -> dict:
    phases = line["phases"]
    voltage = line["voltage_v"]
    breaker = line["breaker_a"]
    curve = str(line.get("breaker_curve", "C")).upper()
    length_m = line.get("length_m", 0.0) or 0.0
    mm2 = line.get("cable_mm2", 0.0) or 0.0

    z_line = line_impedance_ohm(length_m, mm2, phases)
    result = {
        "z_line_ohm": round(z_line, 4),
        "z_total_ohm": None,
        "ik_a": None,
        "ik_required_a": None,
        "ik_ok": None,
        "ik_note": "",
    }

    if supply_z_ohm is None:
        result["ik_note"] = "нет данных о Z источника (проверка КЗ/отключения не выполнена)"
        return result

    z_total = supply_z_ohm + z_line
    if z_total <= 0:
        result["ik_note"] = "некорректное полное сопротивление петли"
        return result

    u0 = 230 if phases == 1 else 400
    # conservative factor 0.95 for minimum short-circuit current estimate
    ik_a = (0.95 * u0) / z_total
    # Simplified instantaneous trip threshold: C=10*In, B=5*In, D=20*In
    mult = {"B": 5, "C": 10, "D": 20}.get(curve, 10)
    ik_required = mult * breaker
    ok = ik_a >= ik_required

    result["z_total_ohm"] = round(z_total, 4)
    result["ik_a"] = round(ik_a, 1)
    result["ik_required_a"] = ik_required
    result["ik_ok"] = ok
    if ok:
        result["ik_note"] = f"оценка КЗ: Ik~{ik_a:.0f}A >= {ik_required}A ({curve}{breaker})"
    else:
        result["ik_note"] = f"[ПРОВЕРИТЬ] оценка КЗ: Ik~{ik_a:.0f}A < {ik_required}A ({curve}{breaker}) — автомат может не отключиться мгновенно"
    return result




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


def calc_line(point: dict, default_voltage: int, default_phases: int, room_area_m2: float | None = None,
              default_install_method: str = "concealed", default_ambient_c: float = 25.0,
              default_bundled: int = 1, supply_z_ohm: float | None = None) -> dict:
    ptype = str(ensure(point.get("type"), "other")).lower()
    defaults = DEFAULT_BY_TYPE.get(ptype, DEFAULT_BY_TYPE["other"])
    power_w = as_float(point.get("power_w"), 0.0)
    cos_phi = as_float(point.get("cos_phi"), defaults["cos_phi"])
    voltage = as_int(point.get("voltage_v"), default_voltage) or default_voltage
    phases = normalize_phases(point.get("phases"), voltage)
    if phases != 3:
        phases = default_phases if default_phases in (1, 3) else phases

    install_method = normalize_install_method(point.get("install_method") or default_install_method)
    ambient_c = as_float(point.get("ambient_c"), default_ambient_c)
    bundled = max(1, as_int(point.get("bundled_cables"), default_bundled))

    if phases == 3:
        current_a = power_w / (1.732 * voltage * cos_phi) if power_w > 0 else 0.0
    else:
        current_a = power_w / (voltage * cos_phi) if power_w > 0 else 0.0

    cable = float(defaults["cable"])
    breaker = int(defaults["breaker"])
    notes: list[str] = []

    if point.get("_split_note"):
        notes.append(str(point.get("_split_note")))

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

    # Учёт условий прокладки/температуры/группировки (тепловая допустимая нагрузка).
    iz = effective_ampacity(cable, install_method, ambient_c, bundled)
    if iz > 0 and breaker > iz:
        upgraded = None
        for s in CABLE_SECTIONS:
            if s < cable:
                continue
            iz_s = effective_ampacity(s, install_method, ambient_c, bundled)
            if iz_s >= breaker and CABLE_MAX_BREAKER.get(s, 0) >= breaker:
                upgraded = s
                break
        if upgraded and upgraded != cable:
            notes.append(f"сечение увеличено по условиям прокладки/температуры/группировки ({install_method}, {ambient_c:g}°C, вместе {bundled})")
            cable = upgraded
            iz = effective_ampacity(cable, install_method, ambient_c, bundled)
        else:
            notes.append(f"[ПРОВЕРИТЬ] при условиях ({install_method}, {ambient_c:g}°C, вместе {bundled}) допустимый ток кабеля {iz:.1f}А < автомата {breaker}А")
    elif iz > 0 and current_a > iz:
        notes.append(f"[ПРОВЕРИТЬ] расчётный ток {current_a:.1f}А превышает допустимый ток кабеля {iz:.1f}А с учётом условий")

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

    breaker_poles = 3 if phases == 3 else 1

    line = {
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
        "install_method": install_method,
        "ambient_c": ambient_c,
        "bundled_cables": bundled,
        "ampacity_a": round(iz, 1) if iz > 0 else "",
        "note": "",
    }

    sc = short_circuit_check(line, supply_z_ohm)
    line.update(sc)
    if sc.get("ik_note"):
        notes.append(sc["ik_note"])

    # Убираем дубли
    deduped = []
    seen = set()
    for n in notes:
        if n and n not in seen:
            deduped.append(n)
            seen.add(n)
    line["note"] = "; ".join(deduped)
    return line

def split_overloaded_points(points: list[dict], default_voltage: int, default_phases: int) -> list[dict]:
    result = []
    for p in points:
        ptype = str(ensure(p.get("type"), "other")).lower()
        power_w = as_float(p.get("power_w"), 0.0)
        voltage = as_int(p.get("voltage_v"), default_voltage) or default_voltage
        phases = normalize_phases(p.get("phases"), voltage) if p.get("phases") not in (None, "") else default_phases
        cos_phi = as_float(p.get("cos_phi"), DEFAULT_BY_TYPE.get(ptype, DEFAULT_BY_TYPE["other"])["cos_phi"])
        if phases == 3:
            current_a = power_w / (1.732 * voltage * cos_phi) if power_w > 0 else 0.0
        else:
            current_a = power_w / (voltage * cos_phi) if power_w > 0 else 0.0

        can_split = ptype in SPLITTABLE_TYPES and ptype not in NON_SPLITTABLE_TYPES
        no_split = bool(p.get("no_split"))
        # Split only when clearly overloaded for a single household circuit
        limit_a = 16.0
        if (not no_split) and can_split and power_w > 0 and current_a > limit_a and phases == 1:
            n = max(2, math.ceil(current_a / 14.0))
            n = min(n, 4)
            per_power = round(power_w / n, 1)
            for i in range(n):
                np = dict(p)
                np["power_w"] = per_power
                base_name = ensure(p.get("name"), "[Прибор/линия]")
                np["name"] = f"{base_name} (группа {i+1}/{n})"
                np["_split_note"] = f"разбито автоматически на {n} линии из-за нагрузки {power_w:g} Вт (~{current_a:.1f}А); проверить раскладку по помещению"
                result.append(np)
        else:
            result.append(p)
    return result


def plan_panel_groups(lines: list[dict], input_voltage: int, input_phases: int, supply_z_ohm: float | None = None) -> dict:
    by_key: dict = {}
    for ln in lines:
        key = (ln.get("rcd"), ln.get("rcd_type"), ln.get("phases"))
        by_key.setdefault(key, []).append(ln)
    groups = []
    gid = 1
    for (rcd, rcd_type, phases), lns in by_key.items():
        # Группируем с учётом нагрузки: новый RCD, если группа переполнена.
        max_lines_per_group = 4
        max_sum_a = 40.0 if phases == 1 else 63.0
        current_chunk: list[dict] = []
        current_sum = 0.0
        def flush_chunk(chunk, gid_num):
            if not chunk:
                return gid_num
            s = sum(as_float(x.get("current_a"), 0.0) for x in chunk)
            # Подбираем номинал RCD по суммарному току группы (стандартные: 25/40/63/80)
            rcd_a = 25
            for cand in (25, 40, 63, 80, 100):
                if cand >= s:
                    rcd_a = cand
                    break
            else:
                rcd_a = 100
            groups.append({
                "group_id": f"G{gid_num}",
                "rcd": rcd,
                "rcd_type": rcd_type,
                "phases": phases,
                "poles": 2 if phases == 1 else 4,
                "lines": [x["line_no"] for x in chunk],
                "line_names": [x["name"] for x in chunk],
                "sum_current_a": round(s, 2),
                "suggested_rcd_a": rcd_a,
            })
            return gid_num + 1
        for ln in lns:
            la = as_float(ln.get("current_a"), 0.0)
            would_exceed = current_chunk and (current_sum + la > max_sum_a or len(current_chunk) >= max_lines_per_group)
            if would_exceed:
                gid = flush_chunk(current_chunk, gid)
                current_chunk = []
                current_sum = 0.0
            current_chunk.append(ln)
            current_sum += la
        gid = flush_chunk(current_chunk, gid)

    installed_w = sum(as_float(l.get("power_w"), 0.0) for l in lines)
    # rough demand factor (conservative household draft)
    if installed_w <= 5000:
        demand_factor = 0.9
    elif installed_w <= 10000:
        demand_factor = 0.8
    elif installed_w <= 20000:
        demand_factor = 0.7
    else:
        demand_factor = 0.65
    demand_w = installed_w * demand_factor
    if input_phases == 3:
        demand_a = demand_w / (1.732 * input_voltage * 0.95) if input_voltage > 0 else 0.0
    else:
        demand_a = demand_w / (input_voltage * 0.95) if input_voltage > 0 else 0.0
    input_breaker = pick_breaker(demand_a) if demand_a > 0 else 40

    return {
        "installed_power_w": round(installed_w, 1),
        "demand_factor": demand_factor,
        "demand_power_w": round(demand_w, 1),
        "demand_current_a": round(demand_a, 2),
        "suggested_input_breaker_a": input_breaker,
        "suggested_input_breaker_poles": 2 if input_phases == 1 else 4,
        "groups": groups,
        "supply_z_ohm": supply_z_ohm,
    }


def collect_materials(lines: list[dict], reserve_pct: float, panel_plan: dict) -> tuple[list[dict], dict]:
    cable_counts: Counter = Counter()
    cable_meters: Counter = Counter()
    breaker_counts: Counter = Counter()

    for ln in lines:
        key = (ln["cable_type"], ln["cable_mm2"], ln["phases"])
        cable_counts[key] += 1
        cable_meters[key] += float(ln.get("length_m") or 0)
        breaker_counts[(ln["breaker_curve"], ln["breaker_a"], ln["breaker_poles"])] += 1

    rows: list[dict] = []

    # Вводной аппарат/щит — как обязательные позиции для уточнения.
    in_a = panel_plan.get("suggested_input_breaker_a", "[УТОЧНИТЬ]")
    in_p = panel_plan.get("suggested_input_breaker_poles", 2)
    rows.append({"type": "input", "name": "Вводной автомат/выключатель нагрузки", "spec": f"{in_a}A {in_p}P (черновик)", "qty": 1, "unit": "шт", "note": f"по расчётной нагрузке ~{panel_plan.get('demand_current_a', '?')}А, коэф. спроса {panel_plan.get('demand_factor', '?')}; [ПРОВЕРИТЬ] по вводу/ТУ"})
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

    # УЗО/диф по предложенным группам
    for g in panel_plan.get("groups", []):
        rows.append({
            "type": "rcd",
            "name": "УЗО/дифавтомат (черновая группа)",
            "spec": f"{g['rcd']}, тип {g['rcd_type']}, {g['suggested_rcd_a']}A, {g['poles']}P",
            "qty": 1,
            "unit": "шт",
            "note": f"группа {g['group_id']} для линий {', '.join(g['lines'])}; [ПРОВЕРИТЬ] группировку/селективность",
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
        "panel_plan": panel_plan,
    }
    return rows, summary


def render_scheme_md(data: dict, lines: list[dict], obj: dict, voltage: int, phases: int, reserve_pct: float, summary: dict) -> str:
    md: list[str] = []
    panel_plan = summary.get("panel_plan", {})
    md.append("# Схема электропроводки (нумерованные линии)")
    md.append("")
    md.append(f"Дата: {ensure(data.get('date'), datetime.now().strftime('%Y-%m-%d'))}  ")
    md.append(f"Объект: {ensure(obj.get('region'))}, {ensure(obj.get('city'))}, {ensure(obj.get('address'))}  ")
    md.append(f"Тип объекта: {ensure(obj.get('type'))}  ")
    md.append(f"Напряжение/фазы (по умолчанию): {voltage} В, {phases}Ф  ")
    md.append("")
    md.append("## Линии")
    md.append("")
    md.append("| № | Комната | Прибор/линия | Мощность, Вт | Фазы | Ток, А | Кабель | Сечение, мм² | Длина, м | Падение, % | Автомат | УЗО/диф | Iz, А | Примечание |")
    md.append("|---|---|---|---:|---:|---:|---|---:|---:|---:|---|---|---:|---|")
    for ln in lines:
        cores = "5x" if ln["phases"] == 3 else "3x"
        iz = ln.get("ampacity_a", "")
        md.append(
            f"| {ln['line_no']} | {ln['room']} | {ln['name']} | {ln['power_w']:g} | {ln['phases']} | {ln['current_a']} | "
            f"{ln['cable_type']} {cores}{ln['cable_mm2']:g} | {ln['cable_mm2']:g} | {ln['length_m']:g} ({ln['length_src']}) | "
            f"{ln['voltage_drop_pct']:.2f} | {ln['breaker_curve']}{ln['breaker_a']} {ln['breaker_poles']}P | {ln['rcd']} ({ln['rcd_type']}) | {iz} | {ln['note']} |"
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

    md.append("## Предложенная группировка щита (черновик)")
    md.append("")
    md.append(f"- Установленная мощность: {panel_plan.get('installed_power_w', 0):g} Вт")
    md.append(f"- Коэффициент спроса (ориентир): {panel_plan.get('demand_factor', '?')}")
    md.append(f"- Расчётная нагрузка: {panel_plan.get('demand_power_w', 0):g} Вт (~{panel_plan.get('demand_current_a', 0):g} А)")
    md.append(f"- Предлагаемый вводной автомат: {panel_plan.get('suggested_input_breaker_a', '?')}A {panel_plan.get('suggested_input_breaker_poles', '?')}P [ПРОВЕРИТЬ по вводу/ТУ]")
    md.append("")
    md.append("| Группа | УЗО/диф | Полюсов | Линии | Суммарный ток, А | Примечание |")
    md.append("|---|---|---:|---|---:|---|")
    for g in panel_plan.get("groups", []):
        md.append(f"| {g['group_id']} | {g['rcd']} тип {g['rcd_type']} {g['suggested_rcd_a']}A | {g['poles']}P | {', '.join(g['lines'])} | {g['sum_current_a']} | [ПРОВЕРИТЬ] группировку/селективность |")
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

    md.append("## Допущения (важно)")
    md.append("")
    md.append("- Расчёт тока: 1Ф — I = P / (U × cosφ), 3Ф — I = P / (√3 × U × cosφ).")
    md.append("- Сечения подобраны по консервативным бытовым соответствиям медного кабеля и выбранному автомату (черновик).")
    md.append("- Допустимый ток (Iz) оценён по упрощённой таблице с поправками на способ прокладки, температуру и число совместно проложенных кабелей.")
    md.append(f"- Длина кабеля: если не задана, оценена по типу точки/площади комнаты + запас на трассу; к итогу добавлен запас {reserve_pct:g}%.")
    md.append("- Падение напряжения рассчитано ориентировочно для меди (ρ=0.0175 Ом·мм²/м).")
    md.append("- Проверка КЗ/отключения выполняется только если задан `supply_z_ohm` (или данные петли); без этого селективность/отключение не подтверждаются.")
    md.append("- Группировка щита и вводной автомат — черновая рекомендация, не проект. Перед монтажом нужен расчёт по фактическим данным объекта и ТУ.")
    md.append("- Строки с пометкой [ПРОВЕРИТЬ] требуют ручного подтверждения.")
    return "\n".join(md) + "\n"


def render_panel_md(obj: dict, lines: list[dict], input_voltage: int, input_phases: int, panel_plan: dict) -> str:
    ps: list[str] = []
    ps.append("# Спецификация щита (по расчёту линий)")
    ps.append("")
    ps.append(f"Объект: {ensure(obj.get('region'))}, {ensure(obj.get('city'))}, {ensure(obj.get('address'))}")
    ps.append(f"Ввод (по умолчанию): {input_voltage} В, {input_phases}Ф")
    ps.append("")
    ps.append("## Линии")
    ps.append("")
    ps.append("| Поз. | Линия | Комната | Нагрузка | Кабель | Автомат | УЗО/диф | Падение, % | Iz, А |")
    ps.append("|---|---|---|---|---|---|---|---:|---:|")
    for idx, ln in enumerate(lines, 1):
        cores = "5x" if ln["phases"] == 3 else "3x"
        iz = ln.get("ampacity_a", "")
        ps.append(
            f"| {idx} | {ln['line_no']} | {ln['room']} | {ln['name']} ({ln['power_w']:g} Вт) | "
            f"{ln['cable_type']} {cores}{ln['cable_mm2']:g} | {ln['breaker_curve']}{ln['breaker_a']} {ln['breaker_poles']}P | "
            f"{ln['rcd']} ({ln['rcd_type']}) | {ln['voltage_drop_pct']:.2f} | {iz} |"
        )
    ps.append("")
    ps.append("## Узлы щита (черновик)")
    ps.append("")
    ps.append("| Узел | Рекомендация | Примечание |")
    ps.append("|---|---|---|")
    ps.append(f"| Вводной автомат/рубильник | {panel_plan.get('suggested_input_breaker_a', '?')}A {panel_plan.get('suggested_input_breaker_poles', '?')}P | [ПРОВЕРИТЬ] по выделенной мощности/ТУ; нагрузка ~{panel_plan.get('demand_current_a', 0):g} А |")
    for g in panel_plan.get("groups", []):
        ps.append(f"| УЗО/диф {g['group_id']} | {g['rcd']} тип {g['rcd_type']} {g['suggested_rcd_a']}A {g['poles']}P | линии {', '.join(g['lines'])}; [ПРОВЕРИТЬ] |")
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
    install_method = normalize_install_method(data.get("install_method"))
    ambient_c = as_float(data.get("ambient_c"), 25.0)
    bundled = max(1, as_int(data.get("bundled_cables"), 1))
    supply_z_ohm = data.get("supply_z_ohm")
    supply_z_ohm = as_float(supply_z_ohm, -1.0)
    supply_z_ohm = supply_z_ohm if supply_z_ohm >= 0 else None

    points = data.get("points", [])
    points = split_overloaded_points(points, voltage, phases)

    lines = []
    for i, p in enumerate(points, 1):
        room_name = ensure(p.get("room"), "")
        room_area = None
        if room_name in rooms_meta:
            room_area = rooms_meta[room_name].get("area_m2")
        if p.get("room_area_m2") not in (None, ""):
            room_area = p.get("room_area_m2")
        room_area = as_float(room_area, 0.0) or None
        line = calc_line(
            p, voltage, phases,
            room_area_m2=room_area,
            default_install_method=install_method,
            default_ambient_c=ambient_c,
            default_bundled=bundled,
            supply_z_ohm=supply_z_ohm,
        )
        line["line_no"] = f"L{i}"
        lines.append(line)

    panel_plan = plan_panel_groups(lines, voltage, phases, supply_z_ohm=supply_z_ohm)
    materials_rows, summary = collect_materials(lines, reserve_pct, panel_plan)

    # scheme.csv
    csv_path = out_dir / "scheme.csv"
    headers = [
        "line_no", "room", "name", "type", "power_w", "voltage_v", "phases", "current_a",
        "cable_type", "cable_mm2", "breaker_a", "breaker_curve", "breaker_poles", "rcd", "rcd_type",
        "length_m", "length_src", "voltage_drop_pct", "install_method", "ambient_c", "bundled_cables", "ampacity_a",
        "z_line_ohm", "z_total_ohm", "ik_a", "ik_required_a", "ik_ok", "note",
    ]
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=headers)
        w.writeheader()
        for ln in lines:
            w.writerow({k: ln.get(k, "") for k in headers})

    (out_dir / "scheme.md").write_text(render_scheme_md(data, lines, obj, voltage, phases, reserve_pct, summary), encoding="utf-8")
    (out_dir / "panel-spec.md").write_text(render_panel_md(obj, lines, voltage, phases, panel_plan), encoding="utf-8")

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
