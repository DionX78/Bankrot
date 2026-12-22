# -*- coding: utf-8 -*-
"""
Маппинг: данные лида (lead_data) → поля судебных документов.

Все функции «толерантны» к схеме: пробуют несколько вариантов ключей
(кириллица и латиница — так пишут разные конвейеры извлечения).
Если структура extracted когда-нибудь поменяется — правится только этот файл.
"""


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
    "former_names":   ["прежние", "former_names", "previous_names", "прежние фамилии"],
    "dob":            ["дата рождения", "дата_рождения", "dob", "birth_date", "birthday"],
    "pob":            ["место рождения", "место_рождения", "pob", "birth_place", "place_of_birth"],
    "snils":          ["снилс", "snils", "snils_number"],
    "inn":            ["инн", "inn", "inn_fl", "tax_id"],
    "id_doc_type":    ["вид документа", "вид_документа", "doc_type", "id_type", "document_type", "документ удостоверяющий личность"],
    "id_doc_number":  ["серия и номер", "серия, номер", "doc_number", "passport_number", "id_number", "серия (при наличии) и номер", "паспорт"],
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
    # Если компонентов адреса нет, но есть полный адрес — кладём его целиком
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


def taxes_nonip(lead_data):
    return _list(_creditors_block(lead_data), "taxes")


def taxes_ip(lead_data):
    # Выгрузка ФНС не размечает предпринимательские платежи — оставляем
    # в разделе I; при необходимости юрист перенесёт вручную.
    return []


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
    return _s(_first(rec, ["total", "amount", "сумма", "total_debt", "sum_total"]))


def money_debt(rec):
    return _s(_first(rec, ["overdue", "overdue_amount", "задолженность", "debt", "просрочка"]))


def money_sanctions(rec):
    return _s(_first(rec, ["penalty", "penalties", "sanctions", "санкции", "штрафы", "fine", "peni"]))


def tax_name(rec):
    name = _s(_first(rec, ["name", "вид", "наименование", "tax", "type", "налог"]))
    period = _s(_first(rec, ["period", "период"]))
    if period and period not in name:
        name = f"{name} ({period})" if name else period
    return name


def tax_due(rec):
    return _s(_first(rec, ["amount", "недоимка", "сумма", "due", "total"]))


def tax_sanctions(rec):
    return _s(_first(rec, ["penalty", "penalties", "sanctions", "штрафы", "пени", "санкции", "fine"]))
