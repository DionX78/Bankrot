# -*- coding: utf-8 -*-
"""Общие утилиты обработчиков документов.

Здесь только то, что не зависит от формата конкретного БКИ: нормализация
наименований, парсинг дат, чистка OCR-мусора. Форматно-специфичный код
живёт в файлах движков (ki_okb.py и далее).
"""
import re


def norm_name(s):
    """Нормализация наименования для сопоставления: регистр, кавычки, пунктуация."""
    s = str(s or "").upper().replace("Ё", "Е")
    s = re.sub(r"[\"'«»]", "", s)
    s = re.sub(r"[^А-ЯA-Z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def extract_is_empty(data):
    """True, если во всех списках результата нет ни одной записи."""
    if not isinstance(data, dict):
        return True
    return not any(isinstance(v, list) and v for v in data.values())


MONTHS = {"января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6,
          "июля": 7, "августа": 8, "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12}


def date_words_to_iso(day, month_word, year):
    """«29 апреля 1992» -> «29.04.1992»; None, если месяц не распознан."""
    mon = MONTHS.get(str(month_word).lower(), 0)
    if not mon:
        return None
    return "%02d.%02d.%s" % (int(day), mon, year)


def val_after(line, keyword, nxt):
    """Значение после ключевого слова: в той же строке или на следующей.
    Чистит markdown-звёздочки и обрезает по вертикальной черте таблицы."""
    j = (line or "").find(keyword)
    if j < 0:
        return ""
    rest = re.sub(r"[*_]", "", line[j + len(keyword):]).strip()
    rest = rest.lstrip(":—–- ").strip()
    if not rest:
        rest = re.sub(r"[*_]", "", nxt or "").strip()
    return rest.split("|")[0].strip()
