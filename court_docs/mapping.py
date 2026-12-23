# -*- coding: utf-8 -*-
"""
Маппинг: данные лида (lead_data) → поля судебных документов.

Все функции «толерантны» к схеме: пробуют несколько вариантов ключей
(кириллица и латиница — так пишут разные конвейеры извлечения).
Если структура extracted когда-нибудь поменяется — правится только этот файл.

Фактическая схема блоков в админке (saveBlock → extracted.<block>):
- personal: fio, birth_date, birth_place, passport_num, passport_issuer,
  passport_date, passport_code, passport_full, address, phone, email,
  inn, citizenship, name_changed, prev_names
- creditors: loans[{content, name, inn, address, basis, total_amount,
  debt_amount, penalties, overdue_since}], taxes[{name, debt_amount,
  penalties, section, period}]
"""
import json
import re


# --- вспомогательные ---------------------------------------------------------

def _first(rec, keys, default=""):
    if not isinstance(rec, dict):
        return default
    for k in keys:
        if k in rec and rec[k] not in (None, "", []):
            return rec[k]
    return default


def _s(v):
    if v in (None, "", []):
        return ""
    if isinstance(v, (int, float)):
        return fmt_money(v)
    return str(v).strip()


def fmt_money(v):
    """Число → '1 234 567,89'. Нечисло возвращаем как есть."""
    if v in (None, ""):
        return ""
    s = str(v).strip().replace(" ", "").replace("\xa0", "").replace("₽", "")
    s = s.replace(",", ".")
    try:
        f = float(s)
    except ValueError:
        return str(v)
    if f == int(f):
        return f"{int(f):,}".replace(",", " ")
    return f"{f:,.2f}".replace(",", " ").replace(".", ",")


def _extracted(lead_data):
    ex = lead_data.get("extracted") if isinstance(lead_data, dict) else None
    return ex if isinstance(ex, dict) else {}


def _block(lead_data, block):
    b = _extracted(lead_data).get(block)
    return b if isinstance(b, dict) else {}


def _list(block, key, *alts):
    for k in (key, *alts):
        v = block.get(k)
        if isinstance(v, list):
            return [r for r in v if isinstance(r, dict)]
    return []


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


# --- кредиторы ---------------------------------------------------------------

def _is_ip_record(rec):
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


def loans_nonip(lead_data):
    return [r for r in _list(_creditors_block(lead_data), "loans") if not _is_ip_record(r)]


def loans_ip(lead_data):
    return [r for r in _list(_creditors_block(lead_data), "loans") if _is_ip_record(r)]


def _tax_is_ip(rec):
    """Поле «Раздел» из таблицы налогов блока 1: «ИП» — раздел II,
    иначе (личный/пустой) — раздел I."""
    section = str(_first(rec, ["section", "раздел"], default="")).strip().lower()
    return bool(section) and ("ип" in section or "предприниматель" in section)


def taxes_nonip(lead_data):
    return [r for r in _list(_creditors_block(lead_data), "taxes") if not _tax_is_ip(r)]


def taxes_ip(lead_data):
    return [r for r in _list(_creditors_block(lead_data), "taxes") if _tax_is_ip(r)]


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

# --- имущество (блок 2) ------------------------------------------------------

# Блок 2 в админке: property.real_estate[{type, location, area, cadastral_value,
# mortgage, pledge, only_home, ownership, share}], movable_property[{model, vin,
# value, mortgage, pledge}], accounts[{bank, type, account_number, opened, balance}].

def _property_block(lead_data):
    return _block(lead_data, "property")


def real_estate(lead_data):
    return _list(_property_block(lead_data), "real_estate", "недвижимость", "real_estate")


def movable(lead_data):
    return _list(_property_block(lead_data), "movable_property", "движимое", "vehicles")


def accounts(lead_data):
    return _list(_property_block(lead_data), "accounts", "счета", "bank_accounts")


# Группы раздела I формы: «Земельные участки», «Жилые дома, дачи», «Квартиры»,
# «Гаражи», «Иное недвижимое имущество». Классификация по видам из блока 2.
_RE_GROUPS = [
    ("1.1", r"участок|земельн"),
    ("1.2", r"\bдом\b|дач|\bжил"),
    ("1.3", r"квартир"),
    ("1.4", r"гараж|машиномест|машин\s*мест|парковочн"),
]

def re_group(rec):
    t = _s(_first(rec, ["type", "вид", "наименование"])).lower()
    for sec, pat in _RE_GROUPS:
        if re.search(pat, t):
            return sec
    return "1.5"  # иное недвижимое имущество


# Группы раздела II формы: «Автомобили легковые», «Автомобили грузовые»,
# «Мототранспортные средства», «Сельскохозяйственная техника», «Водный транспорт»,
# «Воздушный транспорт», «Иные транспортные средства». По умолчанию — легковые.
_MOV_GROUPS = [
    ("2.2", r"груз|газель|фургон|\bбус\b|тягач|камаз|\bзил\b|самосвал|автобус|прицеп"),
    ("2.3", r"мото|байк|скутер|квадро|мопед"),
    ("2.4", r"трактор|комбайн|сельхоз|культиватор"),
    ("2.5", r"катер|лодк|яхт|судно|теплоход"),
    ("2.6", r"самол[её]т|вертол[её]т"),
]

def mov_group(rec):
    model = _s(_first(rec, ["model", "вид", "марка", "тип"])).lower()
    for sec, pat in _MOV_GROUPS:
        if re.search(pat, model):
            return sec
    return "2.1"  # легковые — самый частый случай


def re_kind(rec):
    """«Вид и наименование имущества» в строке данных."""
    return _s(_first(rec, ["type", "вид", "наименование"]))


def re_ownership(rec):
    """«Индивидуальная» / «Долевая, 1/2» / «Совместная»."""
    own = _s(_first(rec, ["ownership", "вид собственности"]))
    share = _s(_first(rec, ["share", "доля"]))
    if own and share and own.lower().startswith("долев"):
        return f"{own}, {share}"
    return own


def re_area(rec):
    return _s(_first(rec, ["area", "площадь"]))


def re_location(rec):
    return _s(_first(rec, ["location", "address", "адрес", "местонахождение"]))


def re_basis_cost(rec):
    """Графа «Основание приобретения и стоимость». Основания в блоке 2 нет —
    пишем кадастровую стоимость; реквизиты документа-основания юрист впишет."""
    basis = _s(_first(rec, ["basis", "основание", "acquisition"]))
    cost = _s(_first(rec, ["cadastral_value", "cost", "value", "стоимость", "оценка"]))
    if basis and cost:
        return f"{basis}; стоимость: {fmt_money(cost)}"
    if basis:
        return basis
    if cost:
        return f"кадастровая стоимость: {fmt_money(cost)}"
    return ""


def pledge_text(rec):
    """Графа «Сведения о залоге и залогодержателе». Поле pledge в блоке 2 —
    JSON {type, holder, num, date} из модалки залога."""
    pledge = _first(rec, ["pledge", "залог"])
    if isinstance(pledge, str) and pledge.strip():
        try:
            p = json.loads(pledge)
        except ValueError:
            p = None
        if isinstance(p, dict) and (p.get("type") or p.get("holder")):
            typ = _s(p.get("type"))
            num, date = _s(p.get("num")), _s(p.get("date"))
            contract = ""
            if num or date:
                contract = ", договор" + (f" № {num}" if num else "") \
                    + (f" от {date}" if date else "")
            parts = [f"залог: {typ}{contract}"] if (typ or contract) else []
            if p.get("holder"):
                parts.append(f"залогодержатель: {p['holder']}")
            return "; ".join(parts)
        return "залог: " + str(pledge).strip()
    mort = _s(_first(rec, ["mortgage", "ипотека"])).strip().lower()
    return "залог (залогодержатель не указан)" if mort.startswith("да") else ""


def mov_model(rec):
    return _s(_first(rec, ["model", "марка", "модель", "вид"]))


def mov_vin(rec):
    return _s(_first(rec, ["vin", "идентификационный номер", "номер"]))


def mov_value(rec):
    return _s(_first(rec, ["value", "стоимость", "оценка"]))


def acc_bank(rec):
    return _s(_first(rec, ["bank", "банк", "наименование"]))


def acc_kind(rec):
    """«Вид и валюта счета»: тип + номер счёта (графы для номера в форме нет)."""
    kind = _s(_first(rec, ["type", "вид счета", "вид", "account_type"]))
    num = _s(_first(rec, ["account_number", "number", "номер счета", "счёт", "счет"]))
    if kind and num:
        return f"{kind}, счёт № {num}"
    return kind or num


def acc_opened(rec):
    return _s(_first(rec, ["opened", "дата открытия", "date", "open_date"]))


def acc_balance(rec):
    return _s(_first(rec, ["balance", "остаток", "остаток на счете", "amount"]))
