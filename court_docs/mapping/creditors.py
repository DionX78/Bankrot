# -*- coding: utf-8 -*-
"""Блок 1 «Кредиторы» → форма «Список кредиторов и должников гражданина».

loans — денежные обязательства (разделы I/II формы: личные / по
предпринимательской деятельности), taxes — обязательные платежи.
Функции money_*, creditor_*, tax_* дают значения для колонок строк формы.
"""
from .common import _first, _s, _block, _list


# --- кредиторы ---------------------------------------------------------------

def is_ip_record(rec):
    """Признак записи по предпринимательской деятельности."""
    if not isinstance(rec, dict):
        return False
    for k in ("ip", "is_business", "business", "предпринимательская"):
        if rec.get(k):
            return True
    try:
        blob = str(rec).lower()
    except Exception:
        return False
    return "предприниматель" in blob


def _creditors_block(lead_data):
    return _block(lead_data, "creditors")


def loans(lead_data):
    return _list(_creditors_block(lead_data), "loans")


def loans_nonip(lead_data):
    return [r for r in loans(lead_data) if not is_ip_record(r)]


def loans_ip(lead_data):
    return [r for r in loans(lead_data) if is_ip_record(r)]


def is_tax_ip(rec):
    """Поле «Раздел» из таблицы налогов блока 1: ИП/предпринимательская —
    раздел II, личное/пустое — раздел I. Значения из админки — "personal"
    и "business" (select), плюс всякие рукописные варианты («ИП», «Личный»)."""
    section = str(_first(rec, ["section", "раздел"], default="")).strip().lower()
    if not section:
        return False
    if section in ("business", "ip"):
        return True
    if section in ("personal", "личный", "личное"):
        return False
    return "ип" in section or "предприниматель" in section


def taxes(lead_data):
    return _list(_creditors_block(lead_data), "taxes")


def taxes_nonip(lead_data):
    return [r for r in taxes(lead_data) if not is_tax_ip(r)]


def taxes_ip(lead_data):
    return [r for r in taxes(lead_data) if is_tax_ip(r)]


# --- поля строк формы --------------------------------------------------------

def money_subject(rec):
    return _s(_first(rec, ["subject", "content", "описание", "содержание", "type", "тип"],
                     default="Кредит"))


def creditor_name(rec):
    return _s(_first(rec, ["creditor", "creditor_name", "name", "наименование", "кредитор", "organization", "bank"]))


def creditor_address(rec):
    return _s(_first(rec, ["address", "адрес", "creditor_address", "place"]))


def basis(rec):
    return _s(_first(rec, ["basis", "основание", "contract", "договор", "basis_text", "agreement"]))


def money_total(rec):
    return _s(_first(rec, ["total_amount", "total", "amount", "сумма", "total_debt"]))


def money_debt(rec):
    return _s(_first(rec, ["debt_amount", "overdue", "overdue_amount", "задолженность", "debt", "просрочка"]))


def money_sanctions(rec):
    return _s(_first(rec, ["penalties", "penalty", "sanctions", "санкции", "штрафы", "fine", "peni"]))


def tax_name(rec):
    name = _s(_first(rec, ["name", "вид", "наименование", "tax", "type", "налог"]))
    period = _s(_first(rec, ["period", "период"]))
    if period and period not in name:
        name = f"{name} ({period})" if name else period
    return name


def tax_due(rec):
    return _s(_first(rec, ["debt_amount", "amount", "недоимка", "сумма", "due", "total"]))


def tax_sanctions(rec):
    return _s(_first(rec, ["penalties", "penalty", "sanctions", "штрафы", "пени", "санкции", "fine"]))
