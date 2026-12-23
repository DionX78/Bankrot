# -*- coding: utf-8 -*-
"""Персональные данные лида → поля шапок судебных форм.

Блок 0 админки (personal): fio одной строкой, birth_date, passport_full,
address одной строкой и т.д. — здесь разбираются на поля формы
(фамилия/имя/отчество, компоненты адреса, вид документа).
"""
import re

from .common import _first, _s, _extracted


# --- персональные данные -----------------------------------------------------

# Порядок источников: сначала узкие блоки персональных данных (КК и т.п.),
# в конце — сам lead_data (там name — это полное имя, для полей не годится).
PERSONAL_KEYS = {
    "fam":            ["фамилия", "fam", "last_name", "surname", "family_name", "last"],
    "im":             ["имя", "im", "first_name", "given_name", "firstname"],
    "otch":           ["отчество", "otch", "middle_name", "patronymic", "second_name"],
    "fio_full":       ["fio", "фио", "full_name", "name_full"],
    "passport_full":  ["passport_full", "паспорт полностью"],
    "former_names":   ["прежние", "former_names", "previous_names", "прежние фамилии", "prev_names"],
    "dob":            ["дата рождения", "дата_рождения", "birth_date", "dob", "birth_date", "birthday"],
    "pob":            ["место рождения", "место_рождения", "birth_place", "pob", "place_of_birth"],
    "snils":          ["снилс", "snils", "snils_number"],
    "inn":            ["инн", "inn", "inn_fl", "tax_id"],
    "id_doc_type":    ["вид документа", "вид_документа", "doc_type", "id_type", "document_type", "документ удостоверяющий личность"],
    "id_doc_number":  ["серия и номер", "серия, номер", "doc_number", "passport_number", "id_number", "серия (при наличии) и номер", "паспорт", "passport_num"],
    "addr_region":    ["субъект", "регион", "region", "addr_region"],
    "addr_district":  ["район", "district", "addr_district"],
    "addr_city":      ["город", "city", "addr_city"],
    "addr_settlement": ["населенный пункт", "населённый пункт", "settlement", "locality"],
    "addr_street":    ["улица", "street", "addr_street"],
    "addr_house":     ["номер дома", "дом", "house", "addr_house"],
    "addr_building":  ["корпус", "building", "addr_building"],
    "addr_apartment": ["квартира", "apartment", "flat", "addr_apartment"],
    "address_full":   ["адрес", "address", "addr", "адрес регистрации"],
}

_ADDR_COMPONENTS = ["addr_region", "addr_district", "addr_city", "addr_settlement",
                    "addr_street", "addr_house", "addr_building", "addr_apartment"]


def _personal_sources(lead_data):
    srcs = []

    def add(d):
        if isinstance(d, dict):
            srcs.append(d)

    ex = _extracted(lead_data)
    for b in ex.values():
        if isinstance(b, dict):
            for k in ("personal", "person", "personal_data"):
                add(b.get(k))
    if isinstance(lead_data, dict):
        add(lead_data.get("personal"))
    add(ex.get("personal"))
    add(lead_data)  # последним: имя целиком в lead_data["name"] нам не подходит
    return srcs


def _split_fio(fio):
    """'БАРИНОВА ИРИНА ЛЬВОВНА' → (фамилия, имя, отчество). Пусто, если слов < 2."""
    parts = str(fio or "").split()
    if len(parts) < 2:
        return "", "", ""
    fam, im = parts[0], parts[1]
    return fam, im, (parts[2] if len(parts) > 2 else "")


def _doc_type_from_full(passport_full):
    """'Паспорт гражданина РФ 4611 764390, выдан ...' → вид документа."""
    s = str(passport_full or "").strip()
    if not s:
        return ""
    head = re.split(r"[,\d]", s)[0].strip()
    return head or "Паспорт гражданина РФ"


def parse_address(full):
    """Полная строка адреса → компоненты формы.

    '142110, РОССИЯ, Московская область, Подольск, КИРОВА УЛ, д. 25, кв. 4'
    → субъект/город/улица/дом/квартира. Нестрогая эвристика: индекс и страну
    пропускаем, нераспознанные токены идут в город, затем в населённый пункт.
    """
    comps = {"addr_region": "", "addr_district": "", "addr_city": "",
             "addr_settlement": "", "addr_street": "", "addr_house": "",
             "addr_building": "", "addr_apartment": ""}
    if not full:
        return comps
    tokens = [t.strip() for t in str(full).split(",") if t.strip()]
    for t in tokens:
        tl = t.lower()
        if re.fullmatch(r"\d{4,6}", t) or tl in ("россия", "российская федерация", "рф"):
            continue
        if not comps["addr_house"] and re.match(r"^(д\.|дом)\s*", tl):
            comps["addr_house"] = re.sub(r"^(д\.|дом)\s*", "", t, flags=re.I).strip()
            continue
        if not comps["addr_building"] and re.match(r"^(корп\.|к\.|стр\.)\s*", tl):
            comps["addr_building"] = re.sub(r"^(корп\.|к\.|стр\.)\s*", "", t, flags=re.I).strip()
            continue
        if not comps["addr_apartment"] and re.match(r"^(кв\.|квартира)\s*", tl):
            comps["addr_apartment"] = re.sub(r"^(кв\.|квартира)\s*", "", t, flags=re.I).strip()
            continue
        if not comps["addr_district"] and re.search(r"(район|р-н)", tl):
            comps["addr_district"] = t
            continue
        if not comps["addr_region"] and re.search(r"(область|обл\.|обл\b|край|республика|автономн|ао\b|москва|санкт-петербург|севастополь|югра|ханты|ямало|кузбасс)", tl):
            comps["addr_region"] = t
            continue
        if re.match(r"^(г\.|город)\s*", tl):
            comps["addr_city"] = re.sub(r"^(г\.|город)\s*", "", t, flags=re.I).strip()
            continue
        if re.match(r"^(с\.|п\.|пгт|ст\.\s*|пос\.)", tl):
            comps["addr_settlement"] = re.sub(r"^(с\.|п\.|пгт|ст\.|пос\.)\s*", "", t, flags=re.I).strip()
            continue
        # «ул. Советская», «просп. Ленина» — тип улицы в начале токена.
        if not comps["addr_street"] and re.search(r"(ул\b|улица|просп\b|проспект|пр-т|пр\b|пер\b|переулок|проезд|бул\b|бульвар|шоссе|наб\b|набережная|дорога)", tl):
            comps["addr_street"] = t
            continue
        # «КИРОВА УЛ», «КИРОВА ПРОСП» — тип улицы в конце заглавного токена
        # (типичный формат выгрузок КИ).
        if not comps["addr_street"] and t == t.upper() and re.search(r"\b(ул|просп|пр|пер|бул|наб|шоссе|проезд)\b\.?\s*$", tl):
            comps["addr_street"] = t
            continue
        if not comps["addr_city"]:
            comps["addr_city"] = t
        elif not comps["addr_settlement"]:
            comps["addr_settlement"] = t
    return comps


def personal(lead_data):
    """Собирает персональные данные лида в плоский словарь."""
    srcs = _personal_sources(lead_data)
    out = {}
    for field, keys in PERSONAL_KEYS.items():
        for s in srcs:
            v = _first(s, keys)
            if v not in (None, "", []):
                out[field] = _s(v)
                break
        out.setdefault(field, "")

    # ФИО в блоке 0 хранится одной строкой (fio) — разбираем на части.
    if not (out.get("fam") and out.get("im")):
        fam, im, otch = _split_fio(out.get("fio_full"))
        out["fam"] = out["fam"] or fam
        out["im"] = out["im"] or im
        out["otch"] = out["otch"] or otch

    # Паспорт: серия/номер отдельным полем, вид документа — из полной строки.
    if out.get("passport_full") and not out.get("id_doc_type"):
        out["id_doc_type"] = _doc_type_from_full(out.get("passport_full"))
    if out.get("id_doc_number") and not out.get("id_doc_type"):
        out["id_doc_type"] = "Паспорт гражданина РФ"

    # Адрес: полный строкой — разбираем на компоненты формы.
    if out.get("address_full"):
        comps = parse_address(out["address_full"])
        for k, v in comps.items():
            if v:
                out[k] = out.get(k) or v
    # Если компонентов так и нет, но есть полный адрес — кладём целиком
    # в «субъект РФ» как запасной вариант; юрист поправит руками.
    if not any(out.get(c) for c in _ADDR_COMPONENTS) and out.get("address_full"):
        out["addr_region"] = out["address_full"]
    return out


def has_address(info):
    if any(info.get(c) for c in _ADDR_COMPONENTS):
        return True
    return bool(info.get("address_full"))
