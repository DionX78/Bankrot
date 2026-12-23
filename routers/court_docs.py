# routers/court_docs.py
# -*- coding: utf-8 -*-
"""
Эндпоинты «Выгрузка для суда»: генерация документов по шаблонам.

Подключение в web_adapter.py:
    from routers.court_docs import router as court_docs_router
    app.include_router(court_docs_router)
"""
import os

from fastapi import APIRouter, HTTPException, Request

import court_docs.generator as generator
import court_docs.mapping as mapping
import court_docs.protocol as protocol
import leads

router = APIRouter(prefix="/api/admin/leads/{lead_id}/court_docs")

# Поля, без которых форма не заполнится корректно (в форме они «обязательно»).
# СНИЛС — тоже обязательное поле формы, но в КИ его нет: генерацию не
# блокируем, поле остаётся пустым (юрист впишет значение со СНИЛС клиента).
CRITICAL_FIELDS = ["fam", "im", "dob", "id_doc_type", "id_doc_number"]

# Необязательные, но обычно нужные поля — только предупреждение.
WARN_FIELDS = ["inn", "pob", "otch", "snils"]

_HUMAN = {
    "fam": "фамилия",
    "im": "имя",
    "otch": "отчество",
    "dob": "дата рождения",
    "pob": "место рождения",
    "snils": "СНИЛС",
    "inn": "ИНН",
    "id_doc_type": "вид документа, удостоверяющего личность",
    "id_doc_number": "серия и номер документа",
    "address": "адрес регистрации",
    "addr_region": "субъект РФ",
    "addr_district": "район",
    "addr_city": "город",
    "addr_settlement": "населенный пункт",
    "addr_street": "улица",
    "addr_house": "номер дома",
    "addr_building": "номер корпуса",
    "addr_apartment": "номер квартиры",
}


def checklist(doc_type, lead_data):
    """Чек-лист готовности с уровнями важности.

    issues — список {'level': 'error'|'warn'|'info', 'doc': тип или None,
    'text': ...}. error блокирует генерацию, warn — важное, но не блокирует,
    info — справочно (заполненность блоков данных).
    """
    info = mapping.personal(lead_data)
    issues = []

    missing = [f for f in CRITICAL_FIELDS if not info.get(f)]
    if not mapping.has_address(info):
        missing.append("address")
    for f in missing:
        issues.append({"level": "error", "doc": None,
                       "text": "Не заполнено обязательное поле: " + _HUMAN.get(f, f)})

    warn = [f for f in WARN_FIELDS if not info.get(f)]
    for f in warn:
        issues.append({"level": "warn", "doc": None,
                       "text": "Очень рекомендуется заполнить: " + _HUMAN.get(f, f)})

    loans = mapping.loans_nonip(lead_data)
    loans_ip = mapping.loans_ip(lead_data)
    taxes = mapping.taxes_nonip(lead_data)
    taxes_ip = mapping.taxes_ip(lead_data)
    n_cred = len(loans) + len(loans_ip) + len(taxes) + len(taxes_ip)
    if doc_type == "spisok_kreditorov":
        if n_cred == 0:
            issues.append({"level": "warn", "doc": "spisok_kreditorov",
                           "text": "Блок «Кредиторы» пуст — в форме будет пометка "
                                   "«отсутствуют». Если долги есть, заполните блок 1 "
                                   "на вкладке «Документы и Данные» и сохраните."})
        else:
            parts = []
            if loans:
                parts.append(f"кредиторов: {len(loans)}")
            if loans_ip:
                parts.append(f"предпринимательских: {len(loans_ip)}")
            if taxes:
                parts.append(f"обязательных платежей: {len(taxes)}")
            if taxes_ip:
                parts.append(f"обязательных платежей по ИП: {len(taxes_ip)}")
            issues.append({"level": "info", "doc": "spisok_kreditorov",
                           "text": "Данные блока 1: " + ", ".join(parts) + "."})

    if doc_type == "opis_imushchestva":
        n_re = len(mapping.real_estate(lead_data))
        n_mov = len(mapping.movable(lead_data))
        n_acc = len(mapping.accounts(lead_data))
        if n_re + n_mov + n_acc == 0:
            issues.append({"level": "warn", "doc": "opis_imushchestva",
                           "text": "Блок «Имущество» пуст — все разделы формы "
                                   "останутся пустыми. Если имущество есть, "
                                   "заполните блок 2 на вкладке «Документы и Данные» "
                                   "и сохраните."})
        else:
            parts = []
            if n_re:
                parts.append(f"недвижимости: {n_re}")
            if n_mov:
                parts.append(f"движимого имущества: {n_mov}")
            if n_acc:
                parts.append(f"счетов: {n_acc}")
            issues.append({"level": "info", "doc": "opis_imushchestva",
                           "text": "Данные блока 2: " + ", ".join(parts) + "."})

    return {
        "missing": missing,
        "missing_human": [_HUMAN.get(f, f) for f in missing],
        "warn_human": [_HUMAN.get(f, f) for f in warn],
        "complete": not missing,
        "issues": issues,
    }


@router.get("/checklist")
async def court_docs_checklist(lead_id: int):
    lead = leads.get_lead_by_id(lead_id)
    if not lead:
        raise HTTPException(status_code=404, detail="Лид не найден")
    lead_data = lead.get("lead_data", {})
    # Общие issues одинаковые для всех документов; doc-специфичные добавляем
    # для каждого документа, чтобы UI отрисовал карточку каждой кнопки.
    result = checklist("spisok_kreditorov", lead_data)
    extra = checklist("opis_imushchestva", lead_data)
    result["issues"] += [i for i in extra["issues"] if i["doc"] == "opis_imushchestva"]
    return result


@router.post("/generate")
async def generate_court_doc(lead_id: int, request: Request):
    """Генерирует документ по типу и складывает его в папку лида.

    Тело запроса: {"doc_type": "spisok_kreditorov"}.
    При нехватке обязательных полей отвечает 400 с их перечнем.
    """
    body = await request.json()
    doc_type = body.get("doc_type")
    if doc_type not in generator.DOC_TITLES:
        raise HTTPException(status_code=400,
                            detail=f"Неизвестный тип документа: {doc_type}")
    lead = leads.get_lead_by_id(lead_id)
    if not lead:
        raise HTTPException(status_code=404, detail="Лид не найден")
    lead_data = lead.get("lead_data", {})

    # Прежние версии этого же документа не множим: удаляем файл и запись в БД.
    replaced = False
    for d in (leads.get_documents_by_lead(lead_id) or []):
        # Прежний протокол того же документа тоже пересоздаём: числа страниц
        # в имени могут измениться, а старый протокол описывал старый файл.
        if (d.get("doc_type") in (doc_type, doc_type + "_protocol")
                and d.get("block_type") == "court"):
            try:
                if d.get("file_path") and os.path.exists(d["file_path"]):
                    os.remove(d["file_path"])
            except OSError:
                pass
            leads.delete_document_by_id(d["id"])
            replaced = True

    chk = checklist(doc_type, lead_data)
    if not chk["complete"]:
        raise HTTPException(status_code=400, detail={
            "message": "Не заполнены обязательные поля анкеты",
            "missing_human": chk["missing_human"],
        })

    base_dir = os.path.join("storage", f"lawyer_{lead['lawyer_id']}",
                            "leads", f"lead_{lead_id}")
    try:
        path = generator.generate(doc_type, lead_data, base_dir)
    except FileNotFoundError as e:
        raise HTTPException(status_code=500, detail=str(e))

    # doc_title = имя файла на диске (формат «Мой арбитр»: суть + N стр),
    # чтобы в БД и в админке названия совпадали с реальными файлами.
    leads.save_document(lead_id, doc_type, path, block_type="court",
                        doc_title=os.path.basename(path))

    # Протокол формирования: текстовый снимок рядом с документом. Уровень
    # (error/warn/ok) задаёт цвет строки протокола в админке.
    proto_text, proto_level = protocol.build(
        doc_type, generator.DOC_TITLES[doc_type], lead_data,
        base_issues=chk["issues"], docx_name=os.path.basename(path))
    proto_path = os.path.join(base_dir, protocol.protocol_name(path))
    with open(proto_path, "w", encoding="utf-8") as f:
        f.write(proto_text)
    # В doc_title — текстовый маркер, а не эмодзи: не во всех системах эмодзи
    # отрисовываются, а цвет строки протокола во фронте ищет именно этот текст.
    proto_word = {"error": "есть ошибки", "warn": "есть замечания", "ok": "без замечаний"}[proto_level]
    # В doc_title — имя файла на диске + маркер уровня: маркер нужен фронту
    # для цвета строки протокола и в списке файлов не отображается.
    proto_title = f"{os.path.basename(proto_path)} ({proto_word})"
    leads.save_document(lead_id, doc_type + "_protocol", proto_path,
                        block_type="court", doc_title=proto_title)

    return {"ok": True, "file": path, "protocol": proto_path,
            "protocol_level": proto_level, "warn_human": chk["warn_human"],
            "replaced": replaced}
