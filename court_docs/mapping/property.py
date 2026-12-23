# -*- coding: utf-8 -*-
"""Блок 2 «Имущество» → форма «Опись имущества гражданина».

real_estate / movable_property / accounts — записи блока 2 админки;
re_* / mov_* / acc_* — значения колонок соответствующих разделов формы,
re_group / mov_group — раскладка записей по строкам-группам бланка.
"""
import json
import re

from .common import _first, _s, _block, _list, fmt_money


# --- имущество (блок 2) ------------------------------------------------------

# Блок 2 в админке: property.real_estate[{type, location, area, cadastral_value,
# mortgage, pledge, only_home, ownership, share}], movable_property[{model, vin,
# value, mortgage, pledge}], accounts[{bank, type, account_number, opened, balance}].

def _property_block(lead_data):
    return _block(lead_data, "property")


def real_estate(lead_data):
    return _list(_property_block(lead_data), "real_estate", "недвижимость", "real_estate")


def movable(lead_data):
    return _list(_property_block(lead_data), "movable_property", "движимое", "vehicles")


def accounts(lead_data):
    return _list(_property_block(lead_data), "accounts", "счета", "bank_accounts")


# Группы раздела I формы: «Земельные участки», «Жилые дома, дачи», «Квартиры»,
# «Гаражи», «Иное недвижимое имущество». Классификация по видам из блока 2.
_RE_GROUPS = [
    ("1.1", r"участок|земельн"),
    ("1.2", r"\bдом\b|дач|\bжил"),
    ("1.3", r"квартир"),
    ("1.4", r"гараж|машиномест|машин\s*мест|парковочн"),
]

def re_group(rec):
    t = _s(_first(rec, ["type", "вид", "наименование"])).lower()
    for sec, pat in _RE_GROUPS:
        if re.search(pat, t):
            return sec
    return "1.5"  # иное недвижимое имущество


# Группы раздела II формы: «Автомобили легковые», «Автомобили грузовые»,
# «Мототранспортные средства», «Сельскохозяйственная техника», «Водный транспорт»,
# «Воздушный транспорт», «Иные транспортные средства». По умолчанию — легковые.
_MOV_GROUPS = [
    ("2.2", r"груз|газель|фургон|\bбус\b|тягач|камаз|\bзил\b|самосвал|автобус|прицеп"),
    ("2.3", r"мото|байк|скутер|квадро|мопед"),
    ("2.4", r"трактор|комбайн|сельхоз|культиватор"),
    ("2.5", r"катер|лодк|яхт|судно|теплоход"),
    ("2.6", r"самол[её]т|вертол[её]т"),
]

def mov_group(rec):
    model = _s(_first(rec, ["model", "вид", "марка", "тип"])).lower()
    for sec, pat in _MOV_GROUPS:
        if re.search(pat, model):
            return sec
    return "2.1"  # легковые — самый частый случай


def re_kind(rec):
    """«Вид и наименование имущества» в строке данных."""
    return _s(_first(rec, ["type", "вид", "наименование"]))


def re_ownership(rec):
    """«Индивидуальная» / «Долевая, 1/2» / «Совместная»."""
    own = _s(_first(rec, ["ownership", "вид собственности"]))
    share = _s(_first(rec, ["share", "доля"]))
    if own and share and own.lower().startswith("долев"):
        return f"{own}, {share}"
    return own


def re_area(rec):
    return _s(_first(rec, ["area", "площадь"]))


def re_location(rec):
    return _s(_first(rec, ["location", "address", "адрес", "местонахождение"]))


def re_basis_cost(rec):
    """Графа «Основание приобретения и стоимость». Основания в блоке 2 нет —
    пишем кадастровую стоимость; реквизиты документа-основания юрист впишет."""
    basis = _s(_first(rec, ["basis", "основание", "acquisition"]))
    cost = _s(_first(rec, ["cadastral_value", "cost", "value", "стоимость", "оценка"]))
    if basis and cost:
        return f"{basis}; стоимость: {fmt_money(cost)}"
    if basis:
        return basis
    if cost:
        return f"кадастровая стоимость: {fmt_money(cost)}"
    return ""


def pledge_text(rec):
    """Графа «Сведения о залоге и залогодержателе». Поле pledge в блоке 2 —
    JSON {type, holder, num, date} из модалки залога (строкой или объектом)."""
    pledge = _first(rec, ["pledge", "залог"])
    if isinstance(pledge, str) and pledge.strip():
        try:
            pledge = json.loads(pledge)
        except ValueError:
            return "залог: " + pledge.strip()
    if isinstance(pledge, dict) and (pledge.get("type") or pledge.get("holder")):
        typ = _s(pledge.get("type"))
        num, date = _s(pledge.get("num")), _s(pledge.get("date"))
        contract = ""
        if num or date:
            contract = ", договор" + (f" № {num}" if num else "") \
                + (f" от {date}" if date else "")
        parts = [f"залог: {typ}{contract}"] if (typ or contract) else []
        if pledge.get("holder"):
            parts.append(f"залогодержатель: {pledge['holder']}")
        return "; ".join(parts)
    mort = _s(_first(rec, ["mortgage", "ипотека"])).strip().lower()
    return "залог (залогодержатель не указан)" if mort.startswith("да") else ""


def mov_model(rec):
    return _s(_first(rec, ["model", "марка", "модель", "вид"]))


def mov_vin(rec):
    return _s(_first(rec, ["vin", "идентификационный номер", "номер"]))


def mov_value(rec):
    return _s(_first(rec, ["value", "стоимость", "оценка"]))


def acc_bank(rec):
    return _s(_first(rec, ["bank", "банк", "наименование"]))


def acc_kind(rec):
    """«Вид и валюта счета»: тип + номер счёта (графы для номера в форме нет)."""
    kind = _s(_first(rec, ["type", "вид счета", "вид", "account_type"]))
    num = _s(_first(rec, ["account_number", "number", "номер счета", "счёт", "счет"]))
    if kind and num:
        return f"{kind}, счёт № {num}"
    return kind or num


def acc_opened(rec):
    return _s(_first(rec, ["opened", "дата открытия", "date", "open_date"]))


def acc_balance(rec):
    return _s(_first(rec, ["balance", "остаток", "остаток на счете", "amount"]))
