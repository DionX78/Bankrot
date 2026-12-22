# -*- coding: utf-8 -*-
"""extractors.fns_export — движок выгрузки из личного кабинета
налогоплательщика (xlsx), блок «Налоги и прочие обязательные платежи».

Без LLM: openpyxl + регэкспы, результат детерминированный.

Разделение «личное / предпринимательское» — п. 3 ст. 213.4 ФЗ-127,
форма списка кредиторов — приказ Минэкономразвития от 05.08.2015 № 530
(раздел I — прочие, раздел II — из предпринимательской деятельности).
"""

import re
from decimal import Decimal, InvalidOperation

DEBT_SHEET = "Задолженность"
UPCOMING_SHEET = "Предстоящие платежи"


def _classify(view):
    """Вид обязательства → (раздел, наименование для списка кредиторов)."""
    v = (view or "").lower()
    if "усн" in v or "упрощен" in v:
        return "business", "Налог по УСН"
    if "пенсионн" in v or "опс" in v:
        return "business", "Страховые взносы на обязательное пенсионное страхование"
    if "медицинск" in v or "омс" in v:
        return "business", "Страховые взносы на обязательное медицинское страхование"
    if "фиксированн" in v:
        return "business", "Страховые взносы в фиксированном размере (ИП)"
    if "ндфл" in v or "доходы физ" in v:
        return "personal", "НДФЛ (по умолчанию личный — возможен и ИП, проверить)"
    if "имущество" in v:
        return "personal", "Налог на имущество физических лиц"
    if "земельн" in v:
        return "personal", "Земельный налог"
    if "транспортн" in v:
        return "personal", "Транспортный налог"
    if "пени" in v:
        return "penalty", "Пени по налогам и взносам"
    if "штраф" in v:
        return "personal", "Административный штраф (проверить: связан ли с бизнесом)"
    return "personal", (view or "Прочий обязательный платеж").strip()


def _parse_amount(raw):
    """'841.00 ₽' → Decimal('841.00'); числа openpyxl — как есть."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return Decimal(str(raw))
    s = re.sub(r"[^\d,.\-]", "", str(raw))
    if not s:
        return None
    neg = s.startswith("-")
    s = s.lstrip("-")
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        d = Decimal(s)
    except InvalidOperation:
        return None
    return -d if neg else d


def _read_sheet(wb, sheet_name, period_header):
    """Возвращает [(вид, сумма, период)], шапку ищет сам."""
    if sheet_name not in wb.sheetnames:
        return []
    colmap = {}
    out = []
    for row in wb[sheet_name].iter_rows(values_only=True):
        cells = [str(c).strip() if c is not None else "" for c in row]
        if not colmap:
            if "Вид обязательства" in cells and "Сумма" in cells:
                for i, c in enumerate(cells):
                    if c:
                        colmap[c] = i
            continue

        def col(name):
            i = colmap.get(name)
            return row[i] if i is not None and i < len(row) else None

        view = str(col("Вид обязательства") or "").strip()
        amount = _parse_amount(col("Сумма"))
        if not view or amount is None or amount == 0:
            continue
        out.append((view, amount, str(col(period_header) or "").strip()))
    return out


def process_xlsx(path):
    """Главная точка входа. Возвращает:
    {"taxes": [...строки блока...], "upcoming": [...], "meta": {...}}
    Имена полей строк блока: section, name, debt_amount, penalties,
    period, basis, needs_review. Ключ 'taxes' при врезке сверим с тем,
    как называется блок в admin.html, при необходимости переименую."""
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True)
    debt = _read_sheet(wb, DEBT_SHEET, "Период")

    agg, penalty, penalty_periods = {}, Decimal(0), []
    for view, amount, period in debt:
        section, name = _classify(view)
        if section == "penalty":
            penalty += amount
            if period and period not in penalty_periods:
                penalty_periods.append(period)
            continue
        e = agg.setdefault((section, name), {"debt": Decimal(0), "periods": []})
        e["debt"] += amount
        if period and period not in e["periods"]:
            e["periods"].append(period)

    taxes = []
    for (section, name), e in sorted(agg.items()):
        taxes.append({
            "section": section,
            "name": name,
            "debt_amount": float(round(e["debt"], 2)),
            "penalties": 0.0,
            "period": ", ".join(sorted(e["periods"])),
            "basis": "Выгрузка ЛК ФНС",
            "needs_review": "проверить" in name.lower(),
        })
    if penalty > 0:
        taxes.append({
            "section": "business",
            "name": "Пени по налогам и взносам (без привязки к налогу — проверить)",
            "debt_amount": 0.0,
            "penalties": float(round(penalty, 2)),
            "period": ", ".join(sorted(penalty_periods)),
            "basis": "Выгрузка ЛК ФНС",
            "needs_review": True,
        })

    upcoming = [{"name": v, "amount": float(a), "due": p}
                for v, a, p in _read_sheet(wb, UPCOMING_SHEET, "Срок уплаты")]
    return {"taxes": taxes, "upcoming": upcoming,
            "meta": {"engine": "fns_export", "rows_in_source": len(debt)}}
