# -*- coding: utf-8 -*-
"""extractors.doc_classifier — единый реестр поддерживаемых документов.

classify(path) возвращает словарь:
  type_id    — машинный идентификатор ("fns_income", "fns_accounts", ...)
  title      — человеческое название для списка файлов
  block      — «родной» блок (creditors / property / income), "" если нет
  block_name — название блока для сообщений пользователю
  recognized — опознан ли документ хотя бы одним детектором

Классификация дешёвая: только текстовый слой первых страниц, без OCR и LLM.
Добавление нового типа = один детектор + одна запись в REGISTRY.
"""

import re

try:
    import pymupdf
except ImportError:
    import fitz as pymupdf

# Классификатор отказывает нераспознанным файлам. False — маркирует их
# как "Документ (общий разбор)" и пропускает в общий конвейер.
STRICT_MODE = True

ACCEPTED_TEXT = ("Документ не распознан, загрузка отклонена. Система принимает:\n"
                 "• справку о доходах (КНД 1175018) — Блок 3;\n"
                 "• справку об открытых счетах (КНД 1120498) — Блок 2;\n"
                 "• выгрузку \"Мои объекты\" из ЛК Росреестра (CSV) — Блок 2;\n"
                 "• выгрузку налоговой задолженности из ЛК ФНС — Блок 1;\n"
                 "• кредитную историю (отчёт БКИ) — Блок 1.")


def pdf_text(path, max_pages=3):
    try:
        doc = pymupdf.open(path)
        return "\n".join(doc[i].get_text("text")
                         for i in range(min(len(doc), max_pages)))
    except Exception:
        return ""


def det_accounts(path):
    t = pdf_text(path)
    if "КНД 1120498" not in t and "Сведения об открытых банковских счетах" not in t:
        return None
    m = re.search(r"по состоянию на\s*(\d{2}\.\d{2}\.\d{4})", t)
    return ("Справка ФНС об открытых счетах"
            + (f", по состоянию на {m.group(1)}" if m else ""))


def det_income(path):
    t = pdf_text(path, 1)
    if "КНД 1175018" not in t and "СПРАВКА О ДОХОДАХ" not in t.upper():
        return None
    # год и агент берём из готового движка — он надёжен
    try:
        from extractors.fns_income import process as p_inc
        meta = p_inc(path)["meta"]
    except Exception:
        meta = {}
    parts = ["Справка о доходах (НДФЛ)"]
    if meta.get("year"):
        parts.append(f"за {meta['year']} год")
    if meta.get("agent"):
        parts.append(meta["agent"].strip())
    return " — ".join(parts)


def det_taxes(path):
    if path.lower().endswith((".xlsx", ".xls")):
        try:
            from openpyxl import load_workbook
            wb = load_workbook(path, read_only=True, data_only=True)
            cells = []
            for row in wb.active.iter_rows(min_row=1, max_row=10,
                                           max_col=10, values_only=True):
                cells.extend(str(c) for c in row if c)
            txt = " ".join(cells).lower()
            if any(k in txt for k in ("задолженност", "кбк", "налог")):
                return "Выгрузка налоговой (задолженность по налогам)"
        except Exception:
            pass
        return None
    t = pdf_text(path, 2).lower()
    if "задолженность" in t and ("налог" in t or "пени" in t):
        return "Выгрузка налоговой (задолженность по налогам)"
    return None


BKI_LIST = ("НБКИ", "ОВК", "Эквифакс", "СКБ", "Айди-Консалт", "Кредо",
            "Интерфакс", "Национальное бюро")


def det_credit(path):
    t = pdf_text(path, 2)
    low = t.lower()
    if not any(k in low for k in ("кредитная история", "кредитный отчет",
                                  "кредитный отчёт", "кредитный отчет")):
        return None
    bki = next((w for w in BKI_LIST if w.lower() in low), "")
    return "Кредитная история" + (f" ({bki})" if bki else "")


def _plural_obj(n):
    if n % 10 == 1 and n % 100 != 11:
        return f"({n} объект)"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return f"({n} объекта)"
    return f"({n} объектов)"


def det_rosreestr_csv(path):
    """Выгрузка «Мои объекты» из ЛК Росреестра. Опознаём исключительно по
    заголовку — он стабилен и специфичен; число объектов показываем в
    названии. Расширение файла не проверяем: csv и txt внутри одинаково
    текстовые, а клиенты пересохраняют и переименовывают файлы."""
    try:
        from extractors.rosreestr_csv import _read_rows
        rows = _read_rows(path)
    except Exception:
        return None
    if not rows:
        return None
    header = " ".join(c.strip().lower() for c in rows[0])
    if "кадастровый номер" not in header or "вид объекта" not in header:
        return None
    n = sum(1 for r in rows[1:] if len(r) >= 3 and r[0].strip() and r[1].strip())
    return "Объекты недвижимости из ЛК Росреестра" + (_plural_obj(n) if n else "")


# порядок перебора: детекторы с более специфичными маркерами — выше
REGISTRY = [
    ("rosreestr_csv", det_rosreestr_csv, "property", "2 · Имущество"),
    ("fns_income",    det_income,   "income",    "3 · Сведения о доходах"),
    ("fns_accounts",  det_accounts, "property",  "2 · Имущество"),
    ("fns_taxes",     det_taxes,    "creditors", "1 · Кредиторы и обязательные платежи"),
    ("credit_report", det_credit,   "creditors", "1 · Кредиторы и обязательные платежи"),
]


def classify(path):
    for type_id, det, block, block_name in REGISTRY:
        try:
            title = det(path)
        except Exception:
            title = None
        if title:
            return {"type_id": type_id, "title": title, "block": block,
                    "block_name": block_name, "recognized": True}
    if not STRICT_MODE:
        return {"type_id": "generic", "title": "Документ (общий разбор)",
                "block": "", "block_name": "", "recognized": False}
    return {"type_id": "unknown", "title": "", "block": "",
            "block_name": "", "recognized": False}
