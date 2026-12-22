# -*- coding: utf-8 -*-
"""extractors.ki_okb — обработчик кредитных отчётов формата ОКБ
(сервис «Кредистория», шапка «КРЕДИТНЫЙ ОТЧЕТ», разделы «ДЕЙСТВУЮЩИЕ
КРЕДИТНЫЕ ДОГОВОРЫ» и «ПЕРСОНАЛЬНЫЕ ДАННЫЕ»).

Весь парсинг — бесплатный, регулярными выражениями по кэшированному тексту.
Нейросеть не используется."""

import re

import egrul

from .base import Extractor, register


_ACTIVE_SECTION = "ДЕЙСТВУЮЩИЕ КРЕДИТНЫЕ ДОГОВОРЫ"
_NEXT_SECTIONS = ("ЗАКРЫТЫЕ КРЕДИТНЫЕ", "ИНДИВИДУАЛЬНЫЙ ПЕРСОНИФИЦИРОВАННЫЙ",
                  "СВЕДЕНИЯ О КРЕДИТАХ", "ЗАПРОСЫ", "ОТЧЕТ ПО СУБЪЕКТУ")



_INN_RE = re.compile(r"ИНН\D{0,3}(\d{12}|\d{10})")


_OGRN_RE = re.compile(r"ОГРН\D{0,3}(\d{15}|\d{13})")


_MONTHS = {"января": 1, "февраля": 2, "марта": 3, "апреля": 4, "мая": 5, "июня": 6,
           "июля": 7, "августа": 8, "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12}


_DATE_WORDS_RE = re.compile(r"Дата совершения сделки\D{0,5}(\d{1,2})\s+([а-яё]+)\s+(\d{4})", re.I)


_DATE_NUM_RE = re.compile(r"Дата совершения сделки\D{0,5}(\d{1,2}\.\d{1,2}\.\d{4})")


_DEAL_NUM_RE = re.compile(r"Номер сделки\D{0,5}(\d{4,20})")


_DEAL_TYPE_RE = re.compile(r"Тип сделки\s+(.+?)(?:\s+Вид займа|\s+Цель займа|\||\n|$)")


def _norm_name(s):
    """Нормализация наименования для сопоставления: регистр, кавычки, пунктуация."""
    s = str(s or "").upper().replace("Ё", "Е")
    s = re.sub(r"[\"'«»]", "", s)
    s = re.sub(r"[^А-ЯA-Z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _active_credit_pages(pages, block_type):
    """Префильтр для кредитных отчётов: если блок «creditors» и документ —
    кредитный отчёт, оставляем только раздел действующих договоров.
    Если раздел не найден — обрабатываем весь документ (фоллбэк)."""
    if block_type != "creditors" or len(pages) < 3:
        return pages
    full = " ".join((t or "") for _, t in pages).upper().replace("Ё", "Е")
    if "КРЕДИТНЫЙ ОТЧЕТ" not in full and "КРЕДИТНОЙ ИСТОРИИ" not in full:
        return pages
    # Название раздела в отчёте ОКБ повторяется на каждой странице как
    # «шапка» («Действующие кредитные договоры  14 из 119»). Поэтому ищем
    # НАЧАЛО раздела: первую страницу с названием раздела, на которой нет
    # названий других разделов (то есть не оглавление).
    toc_flags = [any(s in (t or "").upper().replace("Ё", "Е") for s in _NEXT_SECTIONS)
                 for _, t in pages]
    start = end = None
    for i, (_, t) in enumerate(pages):
        up = (t or "").upper().replace("Ё", "Е")
        if _ACTIVE_SECTION in up and not toc_flags[i]:
            start = i
            break
    if start is not None:
        # На первой странице раздела лежит сводная таблица со ВСЕМИ
        # кредиторами: наименование, вид договора, общая и просроченная
        # задолженность. Этого достаточно для блока «Кредиторы». Подробные
        # платёжные истории сделок (80+ страниц) в ИИ не отправляем —
        # они не влезут в контекст модели и не нужны для этой таблицы.
        end = start + 1
    if start is None:
        print("--- [KI_OKB] Кредитный отчет распознан, но раздел действующих договоров не найден. Обрабатываю весь документ.")
        return pages
    section = pages[start:(end if end is not None else len(pages))]
    print(f"--- [KI_OKB] Кредитный отчет: взят раздел «ДЕЙСТВУЮЩИЕ КРЕДИТНЫЕ ДОГОВОРЫ», страниц: {len(section)} из {len(pages)}")
    return section


def _extract_inn_map(all_pages):
    """Сканирует страницы документа и собирает «наименование источника → ИНН/ОГРН».
    В отчёте ОКБ каждый источник открывается заголовком
    «1. АО ПКО "ЦДУ" - Договор займа (кредита) - ...», а ИНН идёт ниже
    в блоке «Сведения об источнике» (строка вида «ИНН 7730592401»)."""
    result = {}
    current = None
    for _, text in all_pages:
        for line in (text or "").split("\n"):
            m = re.match(r"^\s*\d+\.\s+(.+?)\s+-\s+", line)
            if m:
                current = _norm_name(m.group(1))
                continue
            mi = _INN_RE.search(line)
            mo = _OGRN_RE.search(line)
            if (mi or mo) and current:
                entry = result.setdefault(current, {"inn": "", "ogrn": ""})
                if mi and not entry["inn"]:
                    entry["inn"] = mi.group(1)
                if mo and not entry["ogrn"]:
                    entry["ogrn"] = mo.group(1)
    return result


def _val_after(line, keyword, nxt):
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

def _extract_basis_map(all_pages):
    """Собирает по разделам кредиторов реквизиты сделки: тип, номер, дату.
    Раздел открывается заголовком «1. АО ПКО "ЦДУ" - Договор займа (кредита) - ...»
    (дефис, тире или среднее тире — OCR даёт разные). Значения ищем и в той же
    строке, и на следующей — ячейки таблиц в тексте PDF выгружаются по-разному.
    Возвращает {нормализованное имя: [сделка, ...]} в порядке появления разделов."""
    result = {}
    current = None
    deal = None

    def _flush():
        if current and deal and (deal.get("type") or deal.get("num") or deal.get("date")):
            result.setdefault(current, []).append(dict(deal))

    for _, text in all_pages:
        lines = (text or "").split("\n")
        for i, line in enumerate(lines):
            nxt = lines[i + 1] if i + 1 < len(lines) else ""
            m = re.match(r"^\s*\d+[.)]\s+(.+?)\s+[-—–]\s+", line)
            if m:
                _flush()
                current = _norm_name(m.group(1))
                deal = {"type": "", "num": "", "date": ""}
                continue
            if not current:
                continue
            if "Тип сделки" in line and not deal.get("type"):
                t = re.split(r"\s+Вид займа", _val_after(line, "Тип сделки", nxt))[0]
                t = t.strip().rstrip(",;")
                if t:
                    deal["type"] = t
            if "Номер сделки" in line and not deal.get("num"):
                mn = re.search(r"\d{4,20}", _val_after(line, "Номер сделки", nxt))
                if mn:
                    deal["num"] = mn.group(0)
            if "Дата совершения сделки" in line and not deal.get("date"):
                v = _val_after(line, "Дата совершения сделки", nxt)
                md = re.search(r"\d{1,2}\.\d{1,2}\.\d{4}", v)
                if md:
                    deal["date"] = md.group(0)
                else:
                    md = _DATE_WORDS_RE.search("Дата совершения сделки " + v)
                    if md:
                        mon = _MONTHS.get(md.group(2).lower(), 0)
                        if mon:
                            deal["date"] = f"{int(md.group(1)):02d}.{mon:02d}.{md.group(3)}"
    _flush()
    return result

_PERSONAL_STOP_KEYWORDS = ("Дата и место рождения", "Документ, удостоверяющий личность",
                           "удостоверяющий личность", "Адрес регистрации",
                           "Адрес фактического проживания", "Телефон и электронная почта",
                           "Специальный налоговый режим", "Признак иностранного гражданина",
                           "Номер адреса в ГАР", "Дата формирования информации",
                           "Сведения о дееспособности", "Вид дееспособности")


def _clean_personal(s):
    s = re.sub(r"[*_#|]+", " ", str(s or ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s.strip(" :,;-—–")


def _personal_val_after(text, keyword):
    """Значение после ключевого слова до ближайшего другого ключевого слова
    раздела. Учитывает, что OCR может вынести значение на следующую строку."""
    i = text.find(keyword)
    if i < 0:
        return ""
    rest = _clean_personal(text[i + len(keyword):])
    for kw in _PERSONAL_STOP_KEYWORDS:
        j = rest.find(kw)
        if j > 0:
            rest = rest[:j]
    return _clean_personal(rest)


def _personal_from_text(pages):
    """Персональные данные из раздела «ПЕРСОНАЛЬНЫЕ ДАННЫЕ» кредитного отчёта.
    В отчёте заголовок раздела и данные источников встречаются несколько раз,
    а между ними — обложка и сводки. Поэтому собираем фрагменты по всем
    анкерам (заголовок раздела, строка «Информация о персональных данных…»),
    каждый отрезаем до начала следующего известного раздела, разбираем поля
    и объединяем: за основу — самый заполненный фрагмент."""
    full = "\n".join((t or "") for _, t in pages)
    header_re = (r"П\s*Е\s*Р\s*С\s*О\s*Н\s*А\s*Л\s*Ь\s*Н\s*Ы\s*[ЕЄ]"
                 r"[\s\-]*Д\s*А\s*Н\s*Н\s*Ы\s*[ЕЄ]")
    starts = [m.start() for m in re.finditer(header_re, full, re.I)]
    starts += [m.start() for m in re.finditer(
        r"Информация\s+о\s+персональных\s+данных", full, re.I)]
    if not starts:
        m2 = re.search(r"\bФИО\b", full)
        if not m2:
            print("--- [KI_OKB] В тексте КИ не найдено ни одного анкера персональных данных.")
            return {}
        starts = [max(0, m2.start() - 300)]
    end_re = re.compile(
        r"ДЕЙСТВУЮЩИЕ\s+КРЕДИТНЫЕ|ЗАКРЫТЫЕ\s+КРЕДИТНЫЕ|"
        r"ИНДИВИДУАЛЬНЫЙ\s+ПЕРСОНИФИЦИР|ЗАПРОСЫ\s+ЗА\s+\d+", re.I)
    candidates = []
    for a in sorted(set(starts)):
        em = end_re.search(full, a)
        section = full[a:em.start()] if em else full[a:]
        if len(section) < 100:
            continue
        d = _personal_fields(section)
        if d:
            candidates.append(d)
    if not candidates:
        print("--- [KI_OKB] Анкеры найдены, но ни одного поля не извлечено — нужен вывод диагностики.")
        return {}
    candidates.sort(key=len, reverse=True)
    result = dict(candidates[0])
    for d in candidates[1:]:
        for k, v in d.items():
            if not result.get(k):
                result[k] = v
    print(f"--- [KI_OKB] Персональные данные: полей {len(result)}, фрагментов {len(candidates)}.")
    return result


def _personal_fields(section):
    """Разбор полей из одного фрагмента персональных данных."""
    out = {}
    fio = _personal_val_after(section, "ФИО")
    if fio:
        out["fio"] = fio[:150]
    bm = _personal_val_after(section, "Дата и место рождения")
    if bm:
        dm = re.search(r"(\d{1,2}\.\d{1,2}\.\d{4})", bm) or re.search(r"(\d{1,2})\s+([а-яё]+)\s+(\d{4})", bm, re.I)
        if dm:
            if dm.lastindex == 1:
                out["birth_date"] = dm.group(1)
            else:
                mon = _MONTHS.get(dm.group(2).lower(), 0)
                out["birth_date"] = f"{int(dm.group(1)):02d}.{mon:02d}.{dm.group(3)}" if mon else dm.group(0)
            place = bm[dm.end():].strip(" ,;:")
            place = place.split("Документ")[0]
            for cut in ("ЗАВЕДЕН", "ТЕХ. ПОЛЬЗОВАТЕЛЕМ", "Номер адреса"):
                place = place.split(cut)[0]
            place = place.strip(" ,;|.-")
            if place:
                out["birth_place"] = place[:200]
    pm = _personal_val_after(section, "Документ, удостоверяющий личность")
    if not pm:
        pm = _personal_val_after(section, "удостоверяющий личность")
    if pm:
        out["passport_full"] = pm[:300]
        sn = re.search(r"(\d{4})\s+(\d{6})", pm)
        if sn:
            out["passport_num"] = f"{sn.group(1)} {sn.group(2)}"
        dv = re.search(r"(\d{2}\.\d{2}\.\d{4})", pm)
        if dv:
            out["passport_date"] = dv.group(1)
        wm = re.search(r"выдан\s*(.+)", pm, re.I)
        if wm:
            issuer = wm.group(1).split("к/п")[0]
            issuer = re.sub(r"^\d{2}\.\d{2}\.\d{4}\s*[,\s]*", "", issuer)
            issuer = re.sub(r"^ТП\s*№?\s*\d*\s*[,\s]*", "", issuer, flags=re.I)
            issuer = issuer.strip(" ,;-—–")
            if issuer:
                out["passport_issuer"] = issuer[:250]
        kp = re.search(r"к/п\s*([\d-]+)", pm)
        if kp:
            out["passport_code"] = kp.group(1)
    am = _personal_val_after(section, "Адрес регистрации")
    if not am:
        am = _personal_val_after(section, "Адрес фактического проживания")
    if am:
        # Снимаем значки сносок (¹²³), префикс «Адрес:» и хвост «Номер адреса в ГАР»
        a = re.sub(r"^\s*[\d¹²³\s]*Адрес[:\s]*", "", am, flags=re.I)
        a = a.split("Номер адреса")[0]
        a = a.strip(" ,;-—–¹²³")
        if a:
            out["address"] = a[:300]
    for tm in re.finditer(r"Телефон", section):
        val = section[tm.start():tm.start() + 200]
        ph = re.search(r"\+?7[\s\(]?\d{3}[\)]?\s?\d{3}[\s\-]?\d{2}[\s\-]?\d{2}", val)
        if not ph:
            ph = re.search(r"(?<!\d)(\d{10})(?!\d)", val)
        if ph:
            out["phone"] = _clean_personal(ph.group(0))
            break
    em2 = re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", section)
    if em2:
        out["email"] = em2.group(0)
    im = re.search(r"(?<!\d)\d{12}(?!\d)", section)
    if im:
        out["inn"] = im.group(0)
    sn = _personal_val_after(section, "СНИЛС")
    if sn:
        m = re.search(r"(?<!\d)\d{3}[\s-]*\d{3}[\s-]*\d{3}[\s-]*\d{2}(?!\d)", sn)
        if m:
            dg = re.sub(r"\D", "", m.group(0))
            out["snils"] = f"{dg[:3]}-{dg[3:6]}-{dg[6:9]} {dg[9:11]}"
    cit = _personal_val_after(section, "Признак иностранного гражданина")
    if cit:
        # Обрезаем по началу следующего источника («2. РУСИНТЕРФИНАНС…»)
        # и по «ИНН…» — значение склеивается с заголовком соседнего блока.
        cit = re.split(r"\s*\d+\.\s+[А-ЯЁA-Z]", cit)[0]
        cit = cit.split("ИНН")[0]
        mg = re.search(r"Только\s+гражданство[^,;|]*", cit, re.I)
        if mg:
            cit = mg.group(0)
        cit = cit.strip(" ,;-—–")
        if cit:
            out["citizenship"] = cit[:100]
    return out

def _enrich_creditors(extracted_data, all_pages):
    """Обогащение кредиторов без нейросети: ИНН/ОГРН — регулярными выражениями
    из отчёта, адрес — из ЕГРЮЛ по ИНН (свой кэш в БД), основание — реквизиты
    сделки из детального раздела отчёта. Сопоставление по нормализованному
    наименованию; повторные договоры одного кредитора — по порядку разделов."""
    inn_map = _extract_inn_map(all_pages)
    basis_map = _extract_basis_map(all_pages)
    matched = 0
    addr_filled = 0
    name_counts = {}
    for rec in (extracted_data.get("loans") or []):
        nm = _norm_name(rec.get("name"))
        idx = name_counts.get(nm, 0)
        name_counts[nm] = idx + 1
        deals = basis_map.get(nm) or []
        if idx < len(deals) and not (rec.get("basis") or "").strip():
            d = deals[idx]
            basis = d.get("type") or (rec.get("content") or "")
            if d.get("num"):
                basis = (basis + f" № {d['num']}").strip()
            if d.get("date"):
                basis = (basis + f" от {d['date']}").strip()
            if basis:
                rec["basis"] = basis
        info = inn_map.get(nm)
        if info and info["inn"]:
            rec["inn"] = info["inn"]
            matched += 1
            if info["ogrn"]:
                rec["ogrn"] = info["ogrn"]
        inn_for_addr = rec.get("inn") or (info or {}).get("inn", "")
        if inn_for_addr and not (rec.get("address") or "").strip():
            a = egrul.get_by_inn(inn_for_addr)
            if a and a.get("address"):
                rec["address"] = a["address"]
                addr_filled += 1
    print(f"--- [KI_OKB] ИНН сопоставлены: {matched}; адресов получено: {addr_filled} "
          f"из {len(extracted_data.get('loans') or [])}.")
    return extracted_data

_DETECT_MARKERS = ("КРЕДИТНЫЙ ОТЧЕТ", "КРЕДИТНОЙ ИСТОРИИ", "КРЕДИСТОРИЯ",
                   "ИНДИВИДУАЛЬНЫЙ ПЕРСОНИФИЦИРОВАННЫЙ")


class KiOkbExtractor(Extractor):
    """Движок для кредитных отчётов формата ОКБ (сервис credistory.ru)."""

    name = "ki_okb"

    def detect(self, pages):
        full = " ".join((t or "") for _, t in pages).upper().replace("Ё", "Е")
        return 1.0 if any(m in full for m in _DETECT_MARKERS) else 0.0

    def prefilter(self, pages, block_type):
        return _active_credit_pages(pages, block_type)

    def enrich_creditors(self, extracted_data, all_pages):
        return _enrich_creditors(extracted_data, all_pages)

    def personal_from_pages(self, pages):
        return _personal_from_text(pages)


register(KiOkbExtractor())
