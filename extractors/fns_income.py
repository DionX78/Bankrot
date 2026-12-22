# -*- coding: utf-8 -*-
"""extractors.fns_income — справка о доходах и суммах налога физлица
(КНД 1175018, бывшая 2-НДФЛ), PDF из ЛК ФНС. Без OCR и LLM: у справки
есть текстовый слой, разбор регэкспами, результат детерминированный.

Справка выдаётся по каждому налоговому агенту отдельно (один файл =
один агент и один год). Помесячные строки агрегируются по месяцам:
код дохода в таблицу блока 3 не выносим, только сумму и период.
"""

import re

try:
    import pymupdf
except ImportError:
    import fitz as pymupdf

MARKERS = ("КНД 1175018", "СПРАВКА О ДОХОДАХ И СУММАХ НАЛОГА")
MONTH_RE = re.compile(r"^(?:1[0-2]|0?[1-9])$")
CODE_RE = re.compile(r"^\d{4}$")
AMT_RE = re.compile(r"^\d+(?:[.,]\d{1,2})?$")
INN10_RE = re.compile(r"^\d{10}$")
INN12_RE = re.compile(r"^\d{12}$")
UPPER_RE = re.compile(r"^[А-ЯЁ][А-ЯЁ-]*$")
# Ярлыки-колонтитулы, которые мешают поиску значений, — выбрасываем сразу
LABELS = {"Код по ОКТМО", "Телефон", "ИНН", "КПП",
          "Фамилия", "Имя", "Отчество"}


def read_lines(path):
    doc = pymupdf.open(path)
    out = []
    for page in doc:
        for ln in page.get_text("text").splitlines():
            ln = ln.strip()
            if ln and ln not in LABELS:
                out.append(ln)
    return out


def detect(path):
    try:
        text = "\n".join(read_lines(path))
    except Exception:
        return False
    return any(m in text for m in MARKERS)


def fnum(s):
    return float(s.replace(",", ".").replace(" ", ""))


def process(path):
    """Возвращает {"income": [...], "meta": {...}}.
    Поля строки: source, amount, period (YYYY-MM)."""
    lines = read_lines(path)

    # --- год справки: 4-значная строка после "за" ---
    year = ""
    for i, ln in enumerate(lines):
        if ln == "за":
            for j in range(i + 1, min(i + 6, len(lines))):
                if AMT_RE.match(lines[j]) and len(lines[j]) == 4 and 1990 <= int(lines[j]) <= 2100:
                    year = lines[j]
                    break
            if year:
                break

    # --- налоговый агент: универсальный подбор имени ---
    # Редакции формы (2022, 2025 и далее) по-разному раскладывают текст в
    # PDF: телефон и название стоят то до, то после ИНН, между ними
    # вклиниваются колонтитулы и шапки разделов. Поэтому не привязываемся
    # к порядку строк: собираем кандидатов в окне вокруг ИНН и выбираем
    # лучший по признакам названия организации (кавычки, слова-подсказки).
    PHONE_RE = re.compile(r"^\+?[\d\s()\-]{7,}$")
    ORG_HINTS = ("банк", "общество", "ооо", "пао", "зао", "оао", "фгуп",
                 "гуп", "компания", "корпорац", "фонд", "учреждение",
                 "предприятие", "организация", "центр", "агентство")
    LABEL_WORDS = ("налоговый агент", "сведения о налоговом агенте",
                   "октмо", "телефон", "кпп", "реорганизованной",
                   "данные о физическом", "сведения о физическом",
                   "получателе", "фамилия", "отчество", "дата рождения",
                   "гражданство", "серия и номер", "код документа",
                   "статус налогоплательщика", "форма реорганизации",
                   "удержан", "подпись")
    cyr = re.compile(r"[А-Яа-яЁё]{2,}")

    def org_score(s):
        sl = s.lower()
        if not cyr.search(s) or AMT_RE.match(s) or PHONE_RE.match(s):
            return -1
        if any(w in sl for w in LABEL_WORDS):
            return -1
        if re.match(r"^\d+[.)]", s):  # заголовки разделов «2. Данные о…»
            return -1
        score = 1
        if "«" in s or "»" in s or '"' in s:
            score += 3
        if any(h in sl for h in ORG_HINTS):
            score += 3
        if 5 <= len(s) <= 120:
            score += 1
        return score

    agent, agent_inn, kpp = "", "", ""
    for i, ln in enumerate(lines):
        if INN10_RE.match(ln):
            agent_inn = ln
            if i + 1 < len(lines) and re.match(r"^\d{9}$", lines[i + 1]):
                kpp = lines[i + 1]
            cands = [(abs(j - i), org_score(lines[j]), lines[j])
                     for j in range(max(0, i - 6), min(len(lines), i + 7))]
            good = [c for c in cands if c[1] > 0]
            if good:
                # лучший балл; при равенстве — строка ближе к ИНН
                good.sort(key=lambda c: (-c[1], c[0]))
                agent = good[0][2]
            break

    if not agent:  # запасной путь: ближайшая строка-название по всему файлу
        alts = []
        for i, ln in enumerate(lines):
            if INN10_RE.match(ln):
                alts = [(abs(j - i), org_score(lines[j]), lines[j])
                        for j in range(len(lines))]
                break
        alts = [c for c in alts if c[1] > 0]
        if alts:
            alts.sort(key=lambda c: (-c[1], c[0]))
            agent = alts[0][2]

    # --- физлицо: 12-значный ИНН, затем фамилия/имя/отчество ---
    fio, debtor_inn = [], ""
    for i, ln in enumerate(lines):
        if INN12_RE.match(ln):
            debtor_inn = ln
            for j in range(i + 1, min(i + 5, len(lines))):
                if UPPER_RE.match(lines[j]):
                    fio.append(lines[j])
                    if len(fio) == 3:
                        break
            break

    # --- помесячные строки: месяц / код дохода / сумма дохода ---
    rows = []
    i = 0
    while i < len(lines) - 2:
        if (MONTH_RE.match(lines[i]) and CODE_RE.match(lines[i + 1])
                and AMT_RE.match(lines[i + 2]) and not MONTH_RE.match(lines[i + 2])):
            rows.append((int(lines[i]), lines[i + 1], fnum(lines[i + 2])))
            i += 3
        else:
            i += 1

    # агрегируем по месяцам (в справке бывает несколько кодов на один месяц)
    by_month = {}
    for month, code, amount in rows:
        by_month[month] = round(by_month.get(month, 0.0) + amount, 2)

    # --- общая сумма дохода (для кросс-проверки) ---
    total = 0.0
    for i, ln in enumerate(lines):
        if ln == "Общая сумма дохода":
            for j in range(i + 1, min(i + 8, len(lines))):
                if AMT_RE.match(lines[j]) and len(lines[j]) != 4:
                    total = fnum(lines[j])
                    break
            break

    # период YYYY-MM; без года строку не собираем
    income = []
    if year:
        for month in sorted(by_month):
            income.append({
                "source": f"{agent} (ИНН {agent_inn})" if agent_inn else agent,
                "amount": f"{by_month[month]:.2f}",
                "period": f"{year}-{month:02d}",
            })

    return {"income": income,
            "meta": {"engine": "fns_income", "year": year, "agent": agent,
                     "agent_inn": agent_inn, "kpp": kpp,
                     "fio": " ".join(fio), "debtor_inn": debtor_inn,
                     "total_income": total, "months_found": len(by_month)}}
