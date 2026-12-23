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
import glob
import os
import re
import subprocess
import tempfile
from copy import deepcopy

from docx import Document
from docx.oxml.ns import qn
from docx.table import _Row

from court_docs import mapping

TEMPLATES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")

DOC_TITLES = {
    "spisok_kreditorov": "Список кредиторов и должников гражданина",
    "opis_imushchestva": "Опись имущества гражданина",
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
    """Полностью заменяет содержимое ячейки на text: первый параграф чистим
    от всех элементов, кроме свойств (в т.ч. гиперссылок-сносок бланка),
    лишние параграфы удаляем."""
    for p in cell.paragraphs[1:]:
        p._element.getparent().remove(p._element)
    p = cell.paragraphs[0]
    for el in list(p._element):
        if el.tag == qn("w:pPr"):
            continue
        p._element.remove(el)
    if text:
        p.add_run(str(text))


def _row_section(row):
    """'1' для строк '1.1'..'1.3', '2' для '2.1'..'2.3', иначе None."""
    m = _NUM_RE.match(row.cells[0].text.strip())
    return m.group(1) if m else None


def _row_num(row):
    """Точный номер строки ('1.1', '3.2') — для групп описи имущества."""
    t = row.cells[0].text.strip()
    return t if _NUM_RE.match(t) else None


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


# --- опись имущества ---------------------------------------------------------

def _fill_opis_group_rows(table, grouped, data_writer):
    """Разделы I/II описи: строки-группы («1.1» ... «2.7»). Группу с записями
    превращаем в строку-заголовок (только название группы) плюс строку данных
    на каждый объект. Пустую группу не трогаем — в бланке остаётся её штатный
    вид с пунктами «1)», «2)» для ручного заполнения."""
    for sec, recs in grouped.items():
        proto = [r for r in table.rows if _row_num(r) == sec]
        if not proto:
            continue
        row = proto[0]
        blank_tr = deepcopy(row._tr)
        cells = _unique_cells(row)
        if len(cells) >= 2:
            # Название группы не переписываем, а лишь убираем лишние пункты
            # «1)», «2)» — так в заголовке сохраняется настоящая сноска Word
            # (например, <5> у «Земельные участки»).
            for extra in cells[1].paragraphs[1:]:
                extra._element.getparent().remove(extra._element)
            for c in cells[2:]:
                _set_cell_text(c, "")
        prev = row
        for rec in recs:
            new_tr = deepcopy(blank_tr)
            prev._tr.addnext(new_tr)
            prev = _Row(new_tr, row._parent)
            data_writer(prev, rec)


def _fill_opis_re(table, records):
    grouped = {}
    for rec in records:
        grouped.setdefault(mapping.re_group(rec), []).append(rec)
    _fill_opis_group_rows(table, grouped, _re_writer)


def _fill_opis_mov(table, records):
    grouped = {}
    for rec in records:
        grouped.setdefault(mapping.mov_group(rec), []).append(rec)
    _fill_opis_group_rows(table, grouped, _mov_writer)


def _re_writer(row, rec):
    """Строка данных раздела I: №(пусто) | вид | собственность | адрес |
    площадь | основание и стоимость | залог."""
    cells = _unique_cells(row)
    if len(cells) != 7:
        return
    _set_cell_text(cells[0], "")
    vals = [
        mapping.re_kind(rec),
        mapping.re_ownership(rec),
        mapping.re_location(rec),
        mapping.re_area(rec),
        mapping.re_basis_cost(rec),
        mapping.pledge_text(rec),
    ]
    for c, v in zip(cells[1:], vals):
        _set_cell_text(c, v)


def _mov_writer(row, rec):
    """Строка данных раздела II: №(пусто) | вид/модель | идентификационный
    номер | собственность(нет) | место(нет) | стоимость | залог."""
    cells = _unique_cells(row)
    if len(cells) != 7:
        return
    _set_cell_text(cells[0], "")
    vals = [
        mapping.mov_model(rec),
        mapping.mov_vin(rec),
        "",
        "",
        mapping.mov_value(rec),
        mapping.pledge_text(rec),
    ]
    for c, v in zip(cells[1:], vals):
        _set_cell_text(c, v)


def _fill_opis_accounts(table, records):
    proto = [r for r in table.rows if _row_section(r) == "3"]
    if not proto or not records:
        return
    while len(proto) < len(records):
        src = proto[-1]
        new_tr = deepcopy(src._tr)
        src._tr.addnext(new_tr)
        proto.append(_Row(new_tr, src._parent))
    for i, rec in enumerate(records):
        cells = _unique_cells(proto[i])
        if len(cells) != 5:
            continue
        _set_cell_text(cells[0], f"3.{i + 1}")
        vals = [
            mapping.acc_bank(rec),
            mapping.acc_kind(rec),
            mapping.acc_opened(rec),
            mapping.acc_balance(rec),
        ]
        for c, v in zip(cells[1:], vals):
            _set_cell_text(c, v)


def _fill_opis(doc, lead_data):
    tables = doc.tables
    # [0] инфо, [1] I. недвижимость, [2] II. движимое, [3] III. счета;
    # [4] IV. акции/доли и [5] V. ценные бумаги — данных в блоке 2 нет,
    # бланк оставляем как есть; [6] VI. наличные и иное имущество — аналогично.
    if len(tables) < 4:
        raise RuntimeError("Неожиданная структура шаблона: таблиц меньше ожидаемого")
    info = mapping.personal(lead_data)
    _fill_info_tables(doc, info)
    _fill_opis_re(tables[1], mapping.real_estate(lead_data))
    _fill_opis_mov(tables[2], mapping.movable(lead_data))
    _fill_opis_accounts(tables[3], mapping.accounts(lead_data))


_FILLERS = {
    "spisok_kreditorov": _fill_creditors,
    "opis_imushchestva": _fill_opis,
}


def _page_count(docx_path):
    """Число страниц DOCX через рендер LibreOffice.

    Word сам не знает число страниц — это свойство рендера. Считаем честно:
    конвертируем в PDF через LibreOffice и читаем количество страниц.
    Если LibreOffice или pypdf недоступны — None, имя файла будет без «стр».
    Причина обязательно пишется в журнал (stderr → journalctl), чтобы
    «имя без страниц» не оставалось молчаливой загадкой.
    """
    import sys
    try:
        from pypdf import PdfReader
    except ImportError:
        print("[generator] pypdf не установлен — имя файла без количества страниц", file=sys.stderr)
        return None
    with tempfile.TemporaryDirectory() as td:
        # Свой профиль и свой HOME: LibreOffice не должен упираться в залоченный
        # профиль сервисного пользователя и работать только с «системной» средой.
        env = {**os.environ, "HOME": td}
        try:
            r = subprocess.run(
                ["soffice", "--headless",
                 f"-env:UserInstallation=file://{td}/lo",
                 "--convert-to", "pdf", "--outdir", td, docx_path],
                timeout=60, env=env,
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            )
            if r.returncode != 0:
                print(f"[generator] soffice код {r.returncode}: "
                      f"{r.stderr.decode('utf-8', 'ignore')[-300:]}", file=sys.stderr)
                return None
            pdfs = glob.glob(os.path.join(td, "*.pdf"))
            if not pdfs:
                print("[generator] soffice не создал PDF — имя файла без количества страниц", file=sys.stderr)
                return None
            return len(PdfReader(pdfs[0]).pages)
        except Exception as e:
            print(f"[generator] подсчёт страниц не удался: {e!r}", file=sys.stderr)
            return None


def _save_with_pages(doc, title, base_dir):
    """Сохраняет документ с именем формата «Мой арбитр»: суть документа +
    количество страниц («Опись имущества гражданина 6 стр.docx»).
    Если число страниц посчитать не удалось — просто «Название.docx»."""
    path = os.path.join(base_dir, f"{title}.docx")
    doc.save(path)
    pages = _page_count(path)
    if pages:
        renamed = os.path.join(base_dir, f"{title} {pages} стр.docx")
        os.replace(path, renamed)
        path = renamed
    return path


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
    return _save_with_pages(doc, DOC_TITLES[doc_type], base_dir)
