# -*- coding: utf-8 -*-
"""
Генерация судебных документов по шаблонам.

Шаблоны — официальные формы из приказа Минэкономразвития России
от 05.08.2015 N 530, лежат в court_docs/templates/ без изменений
(файл можно открыть в Word и поправить — код оформление не трогает).

Механика: в таблицах формы есть строки-прототипы с нумерацией
("1.1", "1.2", "1.3" и "2.1", "2.2", "2.3"). Генератор клонирует
прототип под каждую запись, заполняет ячейки и перенумеровывает строки.
Лишние прототипы удаляются; если записей нет — остаётся одна строка
с пометкой «отсутствуют».
"""
import os
import re
import time
from copy import deepcopy

from docx import Document
from docx.table import _Row

from court_docs import mapping

TEMPLATES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")

DOC_TITLES = {
    "spisok_kreditorov": "Список кредиторов и должников гражданина",
}

_NUM_RE = re.compile(r"^(\d+)\.(\d+)$")

_INFO_MATCH = [
    ("фамилия", "fam"),
    ("имя", "im"),
    ("отчество", "otch"),
    ("в случае изменения", "former_names"),
    ("дата рождения", "dob"),
    ("место рождения", "pob"),
    ("снилс", "snils"),
    ("инн", "inn"),
    ("вид документа", "id_doc_type"),
    ("серия (при наличии) и номер", "id_doc_number"),
    ("субъект", "addr_region"),
    ("район", "addr_district"),
    ("город", "addr_city"),
    ("населенный пункт", "addr_settlement"),
    ("улица", "addr_street"),
    ("номер дома", "addr_house"),
    ("номер корпуса", "addr_building"),
    ("номер квартиры", "addr_apartment"),
]


# --- работа с ячейками -------------------------------------------------------

def _unique_cells(row):
    seen, out = set(), []
    for c in row.cells:
        if id(c._tc) in seen:
            continue
        seen.add(id(c._tc))
        out.append(c)
    return out


def _set_cell_text(cell, text):
    for p in cell.paragraphs[1:]:
        p._element.getparent().remove(p._element)
    p = cell.paragraphs[0]
    for r in list(p.runs):
        r._element.getparent().remove(r._element)
    if text:
        p.add_run(str(text))


def _row_section(row):
    """'1' для строк '1.1'..'1.3', '2' для '2.1'..'2.3', иначе None."""
    m = _NUM_RE.match(row.cells[0].text.strip())
    return m.group(1) if m else None


def _fill_block(table, section, records, writer, empty_text="отсутствуют"):
    """Заполняет блок строк с нумерацией данного раздела в таблице."""
    proto = [r for r in table.rows if _row_section(r) == section]
    if not proto:
        return
    keep = max(len(records), 1)
    while len(proto) > keep:
        r = proto.pop()
        r._tr.getparent().remove(r._tr)
    while len(proto) < keep:
        src = proto[-1]
        new_tr = deepcopy(src._tr)
        src._tr.addnext(new_tr)
        proto.append(_Row(new_tr, src._parent))
    for i, rec in enumerate(records):
        writer(proto[i], i, rec)
    if not records:
        cells = _unique_cells(proto[0])
        for c in cells[1:]:
            _set_cell_text(c, "")
        if len(cells) > 1:
            _set_cell_text(cells[1], empty_text)


# --- писатели строк ----------------------------------------------------------

def _money_writer(section):
    """Строка денежных обязательств: 8 колонок формы."""
    def w(row, idx, rec):
        cells = _unique_cells(row)
        vals = [
            f"{section}.{idx + 1}",
            mapping.money_subject(rec),
            mapping.creditor_name(rec),
            mapping.creditor_address(rec),
            mapping.basis(rec),
            mapping.money_total(rec),
            mapping.money_debt(rec),
            mapping.money_sanctions(rec),
        ]
        for c, v in zip(cells, vals):
            _set_cell_text(c, v)
    return w


def _payments_writer(section):
    """Строка обязательных платежей: 4 колонки (в 8-колоночной таблице ячейки
    слиты по вертикали шапки, в строке данных 4 уникальных ячейки)."""
    def w(row, idx, rec):
        cells = _unique_cells(row)
        if len(cells) == 4:
            vals = [
                f"{section}.{idx + 1}",
                mapping.tax_name(rec),
                mapping.tax_due(rec),
                mapping.tax_sanctions(rec),
            ]
        else:
            vals = [f"{section}.{idx + 1}"] + [""] * (len(cells) - 1)
            if len(cells) >= 8:
                vals[2] = mapping.tax_name(rec)
                vals[5] = mapping.tax_due(rec)
                vals[7] = mapping.tax_sanctions(rec)
        for c, v in zip(cells, vals):
            _set_cell_text(c, v)
    return w


# --- заполнение шапки --------------------------------------------------------

def _fill_info_tables(doc, info):
    for tbl in doc.tables:
        if not tbl.rows:
            continue
        first = tbl.rows[0].cells[0].text.strip()
        if first != "Информация о гражданине":
            continue
        for row in tbl.rows:
            label = row.cells[0].text.strip().lower()
            for prefix, field in _INFO_MATCH:
                if label.startswith(prefix):
                    _set_cell_text(row.cells[-1], info.get(field, ""))
                    break


# --- заполнение документов ---------------------------------------------------

def _fill_creditors(doc, lead_data):
    tables = doc.tables
    # Порядок таблиц в шаблоне: [0] инфо, [1] раздел I (кредиторы,
    # непредпринимательские), [2] раздел II (предпринимательские),
    # [3] раздел III и [4] раздел IV (должники — не заполняем),
    # [5] подпись.
    if len(tables) < 3:
        raise RuntimeError("Неожиданная структура шаблона: таблиц меньше ожидаемого")
    info = mapping.personal(lead_data)
    _fill_info_tables(doc, info)

    nonip, ip = mapping.loans_nonip(lead_data), mapping.loans_ip(lead_data)
    _fill_block(tables[1], "1", nonip, _money_writer("1"))
    _fill_block(tables[1], "2", mapping.taxes_nonip(lead_data), _payments_writer("2"))
    _fill_block(tables[2], "1", ip, _money_writer("1"))
    _fill_block(tables[2], "2", mapping.taxes_ip(lead_data), _payments_writer("2"))


_FILLERS = {
    "spisok_kreditorov": _fill_creditors,
}


def generate(doc_type, lead_data, base_dir):
    """Собирает документ и сохраняет его в base_dir. Возвращает путь к файлу."""
    if doc_type not in _FILLERS:
        raise ValueError(f"Неизвестный тип документа: {doc_type}")
    tpl = os.path.join(TEMPLATES_DIR, f"{doc_type}.docx")
    if not os.path.exists(tpl):
        raise FileNotFoundError(f"Шаблон не найден: {tpl}")
    doc = Document(tpl)
    _FILLERS[doc_type](doc, lead_data)
    os.makedirs(base_dir, exist_ok=True)
    fname = f"{int(time.time())}_{DOC_TITLES[doc_type]}.docx"
    path = os.path.join(base_dir, fname)
    doc.save(path)
    return path
