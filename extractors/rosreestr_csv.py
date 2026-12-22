# -*- coding: utf-8 -*-
"""extractors.rosreestr_csv — разбор выгрузки «Мои объекты» из ЛК Росреестра.

Файл — CSV с разделителем «;» и заголовком:
  Кадастровый номер;Вид объекта;Адрес;Характеристики;Значения характеристик;
  Единицы измерения характеристик;Кадастровая стоимость (руб.);Дата постановки
  на кадастровый учет

Разбор полностью детерминированный, без OCR и нейросети. Строки с одинаковым
кадастровым номером группируются в один объект, из пар «Характеристики /
Значения характеристик» берётся площадь.
"""

import csv
import re


def _read_rows(path):
    # ЛК Росреестра выгружает UTF-8 (часто с BOM); страхуемся cp1251
    last_err = None
    for enc in ("utf-8-sig", "utf-8", "cp1251"):
        try:
            with open(path, encoding=enc, newline="") as f:
                return list(csv.reader(f, delimiter=";"))
        except (UnicodeDecodeError, UnicodeError) as e:
            last_err = e
    raise ValueError(f"Не удалось определить кодировку файла: {last_err}")


def process_csv(path):
    rows = _read_rows(path)
    if not rows:
        raise ValueError("Файл пустой")
    header = [c.strip().lower() for c in rows[0]]
    if "кадастровый номер" not in header or "вид объекта" not in header \
            or "адрес" not in header:
        raise ValueError("Это не выгрузка «Мои объекты» из ЛК Росреестра")
    idx = {name: header.index(name) for name in
           ("кадастровый номер", "вид объекта", "адрес", "характеристики",
            "значения характеристик")}
    # Колонка стоимости есть в текущей выгрузке, но не факт, что останется во
    # всех будущих — поэтому берём мягко, без падения на старых файлах
    cad_idx = (header.index("кадастровая стоимость (руб.)")
               if "кадастровая стоимость (руб.)" in header else None)

    objects = {}
    for r in rows[1:]:
        if len(r) <= idx["адрес"] or not r[idx["кадастровый номер"]].strip():
            continue  # пустые строки
        cadastral = r[idx["кадастровый номер"]].strip()
        obj = objects.setdefault(cadastral, {
            "type": r[idx["вид объекта"]].strip(),
            "location": r[idx["адрес"]].strip(),
            "area": "",
            "cadastral_value": "",
            "mortgage": "",
        })
        if cad_idx is not None and not obj["cadastral_value"] and len(r) > cad_idx:
            obj["cadastral_value"] = r[cad_idx].strip()
        # Дополнительные строки того же объекта (иные характеристики)
        if not obj["area"]:
            char = r[idx["характеристики"]].strip().lower()
            val = r[idx["значения характеристик"]].strip()
            if char.startswith("площад") and val:
                m = re.match(r"(\d+(?:[.,]\d+)?)", val)
                if m:
                    obj["area"] = m.group(1).replace(",", ".")

    real_estate = []
    for cadastral, obj in objects.items():
        # Вид «Помещение» с адресом, содержащим «кв.», — это квартира:
        # Росреестр в выгрузке не уточняет назначение помещения.
        if obj["type"].lower() == "помещение" and "кв." in obj["location"].lower():
            obj["type"] = "Квартира"
        if obj["location"] and "кад." not in obj["location"].lower():
            obj["location"] += f", кад. № {cadastral}"
        real_estate.append(obj)
    return {"real_estate": real_estate}
