# -*- coding: utf-8 -*-
"""extractors.fns_accounts — справка ФНС об открытых счетах
(КНД 1120498, форма 9ф), PDF. Без OCR и LLM: у справки есть текстовый
слой, разбор регэкспами, результат детерминированный.

Важно: форма не содержит остатков и движения денег — только факты
открытия. Остаток юрист заполняет по выпискам банка.
"""

import re

try:
    import pymupdf
except ImportError:
    import fitz as pymupdf

MARKERS = ("КНД 1120498", "Форма 9ф", "Сведения об открытых банковских счетах")
ACC_RE = re.compile(r"^(\d{20})$")
DATE_RE = re.compile(r"^\d{2}\.\d{2}\.\d{4}$")
INN_RE = re.compile(r"ИНН/КПП:\s*(\d{10})/")
SKIP_LINES = {
    "Номер счета/номер ЭСП", "Дата открытия/дата",
    "предоставления права", "Вид счета",
}


def read_text(path):
    doc = pymupdf.open(path)
    return "\n".join(p.get_text("text") for p in doc)


def detect(path):
    """Наша ли это справка. КИ и другие PDF маркеры не содержат —
    они спокойно пройдут дальше в обычный конвейер."""
    try:
        text = read_text(path)
    except Exception:
        return False
    return any(m in text for m in MARKERS)


def norm_type(t):
    tl = (t or "").lower()
    if "вклад" in tl or "депозит" in tl:
        return "Счет по вкладу (депозит)"
    if "текущ" in tl or "расчет" in tl or "расчёт" in tl:
        return "Текущий/расчётный счет"
    if "эсп" in tl:
        return "Электронное средство платежа (карта)"
    return t.strip()


def process(path):
    """Возвращает {"accounts": [...], "meta": {...}}.
    Поля строки: bank, inn, account_number, opened, type, balance (пусто)."""
    doc = pymupdf.open(path)
    lines = []
    for page in doc:
        for ln in page.get_text("text").splitlines():
            ln = ln.strip()
            if ln and ln not in SKIP_LINES and not ln.startswith("Страница "):
                lines.append(ln)

    accounts, current_bank, current_inn = [], "", ""
    i = 0
    while i < len(lines):
        ln = lines[i]
        if "РегНом:" in ln and "БИК" in ln:
            m = INN_RE.search(ln)
            current_bank = re.sub(r"\s+", " ", lines[i - 1].strip()) if i > 0 else ""
            current_inn = m.group(1) if m else ""
            i += 1
            continue
        m = ACC_RE.match(ln)
        if m:
            number, date, atype = m.group(1), "", ""
            j = i + 1
            # ищем дату открытия, не перескакивая в следующий банк/счёт
            while (j < len(lines) and not DATE_RE.match(lines[j])
                   and not ACC_RE.match(lines[j]) and "РегНом:" not in lines[j]):
                j += 1
            if j < len(lines) and DATE_RE.match(lines[j]):
                date = lines[j]
                if j + 1 < len(lines):
                    atype = lines[j + 1]
                    j += 1
            accounts.append({
                "bank": current_bank, "inn": current_inn, "account_number": number,
                "opened": date, "type": norm_type(atype), "balance": "",
            })
            i = j + 1
            continue
        i += 1

    fio, inn = "", ""
    for ln in lines[:12]:
        if not fio and re.match(r"^[А-ЯЁ][А-ЯЁ ]+$", ln):
            fio = ln
        m = re.match(r"^ИНН\s(\d{12})$", ln)
        if m:
            inn = m.group(1)
    return {"accounts": accounts,
            "meta": {"engine": "fns_accounts", "fio": fio, "debtor_inn": inn,
                     "accounts_found": len(accounts)}}
