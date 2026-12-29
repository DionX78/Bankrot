# -*- coding: utf-8 -*-
import uuid
import json
import os
import subprocess
import tempfile
import time
import ocr  # оставлен для совместимости; новый путь — через doc_reader
import doc_reader
import doc_chunker
from doc_reader import DocReaderError
from fastapi import FastAPI, Request, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
import uvicorn
import os

import config
import core
import leads
import stt
import llm
import vk_adapter

import hashlib
import re
from extractors.common import extract_is_empty as _extract_is_empty
from extractors import gateway

app = FastAPI(title="Web Widget Adapter")

# Выгрузка для суда: генерация документов по шаблонам
from routers.court_docs import router as court_docs_router
app.include_router(court_docs_router)

# Разрешаем CORS (чтобы виджет мог работать с любого домена)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

from fastapi import Response
from fastapi.responses import JSONResponse

# --- ЗАКРЫТИЕ АДМИН-ЭНДПОИНТОВ ---
# Сессия юриста: выдаётся при входе (cookie lawyer_session), проверяется на каждом
# /api/admin/* вызове. Лиды и документы дополнительно сверяются с владельцем.
ADMIN_PUBLIC = {"/api/admin/login", "/api/admin/logout", "/api/admin/me"}

@app.middleware("http")
async def admin_auth_middleware(request, call_next):
    path = request.url.path
    if path.startswith("/api/admin/"):
        token = request.headers.get("X-Session-Token") or request.cookies.get("lawyer_session") or ""
        sess = leads.get_lawyer_session(token)
        if sess:
            request.state.lawyer_session = sess
        if path not in ADMIN_PUBLIC and not sess:
            return JSONResponse(status_code=401, content={"detail": "Требуется вход"})
        # Разрешение на конкретные объекты: лид, документ, обращение
        if sess:
            m = re.match(r"^/api/admin/leads/(\d+)(?:/|$)", path)
            if m:
                lead = leads.get_lead_by_id(int(m.group(1)))
                if not lead:
                    return JSONResponse(status_code=404, content={"detail": "Лид не найден"})
                if not sess.get("is_admin") and lead.get("lawyer_id") != sess.get("lawyer_id"):
                    return JSONResponse(status_code=403, content={"detail": "Нет доступа к этому лиду"})
            m = re.match(r"^/api/admin/threads/(\d+)(?:/|$)", path)
            if m:
                thread = leads.get_thread_by_id(int(m.group(1)))
                if thread:
                    lead = leads.get_lead_by_id(thread["lead_id"])
                    if not sess.get("is_admin") and lead.get("lawyer_id") != sess.get("lawyer_id"):
                        return JSONResponse(status_code=403, content={"detail": "Нет доступа к этому обращению"})
            m = re.match(r"^/api/admin/documents/(\d+)", path)
            if m:
                doc = leads.get_document_by_id(int(m.group(1)))
                if doc:
                    lead = leads.get_lead_by_id(doc["lead_id"])
                    if not sess.get("is_admin") and lead.get("lawyer_id") != sess.get("lawyer_id"):
                        return JSONResponse(status_code=403, content={"detail": "Нет доступа к этому документу"})
    return await call_next(request)

@app.post("/api/chat")
async def chat_endpoint(request: Request):
    """Принимает текст от виджета, возвращает ответ бота."""
    try:
        data = await request.json()
        user_id = data.get("user_id") or "web_" + str(uuid.uuid4())
        text = data.get("text", "").strip()
        
        if not text:
            raise HTTPException(status_code=400, detail="Empty text")

        # Получаем или создаем сессию для веб-пользователя
        session = core.get_session(user_id)
        
        # Вызываем универсальное ядро
        messages, lead = core.respond(session, text, user_id=user_id)
        
        # Если собрали лид, отправляем его админу в ВК (пока так)
        if lead:
            if lead.get("route") == "внесудебное (МФЦ)":
                # Предварительная оценка МФЦ: в базу лидов и админку не пишем —
                # процедура бесплатная, до консультации лид не «зрелый».
                # Юристу — только уведомление в личку ВК.
                try:
                    vk = vk_adapter.make_vk()
                    vk_adapter.notify_admin_text(vk, leads.format_lead(
                        lead, user_id,
                        title="🧭 Предварительная оценка: внесудебное банкротство через МФЦ"))
                    print("Оценка МФЦ с сайта отправлена в ВК: %s" % lead.get("name"))
                except Exception as e:
                    print(f"Не удалось отправить оценку МФЦ в ВК: {e}")
            else:
                lead_id = leads.save_lead(user_id, lead, platform="web")
                # Выдаём клиенту magic-link на его личный кабинет
                client_link = None
                try:
                    raw = leads.create_client_token(lead_id, "web", user_id)
                    client_link = f"{config.SERVICE_URL}/bankrot_client/?token={raw}"
                except Exception as e:
                    print(f"Не удалось создать magic-link: {e}")
                # Используем существующую функцию отправки из vk_adapter
                try:
                    vk = vk_adapter.make_vk()
                    vk_adapter.notify_admin(vk, user_id, lead)
                    print(f"Лид с сайта отправлен в ВК: {lead.get('name')}")
                except Exception as e:
                    print(f"Не удалось отправить лид в ВК: {e}")
                if client_link:
                    messages.append({"text":
                        "Готово! Ваш личный кабинет открыт: " +
                        '<a href="' + client_link + '" target="_blank">открыть личный кабинет</a>' +
                        "\nТам можно следить за документами и общаться с юристом. Войдите хотя бы раз, после этого доступ сохраняется. " +
                        "Ссылка личная: по ней открываются ваши данные — никому её не пересылайте."})

        # Формируем ответ для виджета (передаем и текст, и клавиатуру)
        return {
            "user_id": user_id,
            "messages": [{"text": m["text"], "keyboard": m.get("keyboard")} for m in messages]
        }
    except Exception as e:
        print(f"Ошибка API чата: {e}")
        return {"messages": [{"text": "Произошла ошибка на сервере. Попробуйте позже."}]}


@app.get("/api/history")
async def get_history(user_id: str):
    """Возвращает историю диалога для восстановления на странице."""
    session = core.get_session(user_id)
    history = session.get("history", [])
    # Преобразуем историю в формат, понятный виджету
    messages = []
    for msg in history:
        is_bot = msg["role"] == "assistant"
        messages.append({"text": msg["content"], "is_bot": is_bot})
    return {"messages": messages}

# --- API ДЛЯ ЛИЧНОГО КАБИНЕТА ---
from pydantic import BaseModel
import hashlib

class LoginData(BaseModel):
    email: str
    password: str

@app.post("/api/admin/login")
async def admin_login(data: LoginData, response: Response):
    lawyer = leads.get_lawyer_by_email(data.email)
    if not lawyer:
        raise HTTPException(status_code=401, detail="Неверный email или пароль")
    
    pwd_hash = hashlib.sha256(data.password.encode()).hexdigest()
    if lawyer["password_hash"] != pwd_hash:
        raise HTTPException(status_code=401, detail="Неверный email или пароль")
    
    token = leads.create_lawyer_session(lawyer["id"], is_admin=(lawyer["role"] == "super_admin"))
    response.set_cookie(
        "lawyer_session", token,
        max_age=leads.SESSION_TTL_DAYS * 86400, samesite="lax", httponly=True)
    return {"lawyer_id": lawyer["id"], "name": lawyer["name"]}


@app.post("/api/admin/logout")
async def admin_logout(request: Request, response: Response):
    token = request.headers.get("X-Session-Token") or request.cookies.get("lawyer_session") or ""
    leads.delete_session(token, "lawyer")
    response.delete_cookie("lawyer_session")
    return {"ok": True}


@app.get("/api/admin/me")
async def admin_me(request: Request):
    sess = getattr(request.state, "lawyer_session", None)
    if not sess:
        raise HTTPException(status_code=401, detail="Требуется вход")
    return {"lawyer_id": sess["lawyer_id"], "is_admin": sess.get("is_admin", False)}

@app.get("/api/admin/leads")
async def get_admin_leads(lawyer_id: int, request: Request, status: str = "all"):
    """Список лидов юриста. status: all | new | in_progress | callback |
    contract | rejected | unanswered (есть неотвеченные сообщения клиентов).
    В каждом лиде unread — число неотвеченных сообщений клиента."""
    sess = getattr(request.state, "lawyer_session", None)
    if sess and not sess.get("is_admin") and lawyer_id != sess.get("lawyer_id"):
        raise HTTPException(status_code=403, detail="Нет доступа к чужим лидам")
    if status == "unanswered":
        rows = leads.get_leads_by_lawyer(lawyer_id)
    else:
        rows = leads.get_leads_by_lawyer(lawyer_id, status)
    unread_map = leads.get_unanswered_map()
    if status == "unanswered":
        rows = [r for r in rows if unread_map.get(r["id"], 0) > 0]
    for r in rows:
        r["unread"] = unread_map.get(r["id"], 0)
    return {"leads": rows}


@app.post("/api/admin/threads/{thread_id}/reply")
async def thread_reply(thread_id: int, request: Request):
    """Ответ юриста в треде: сохраняется как сообщение юриста, а для
    ВК-лидов сразу уходит клиенту сообщением от бота. Воронку не трогает."""
    data = await request.json()
    text = (data.get("text") or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Пустой ответ")
    thread = leads.get_thread_by_id(thread_id)
    if not thread:
        raise HTTPException(status_code=404, detail="Обращение не найдено")
    leads.add_thread_message(thread_id, "lawyer", text)
    lead = leads.get_lead_by_id(thread["lead_id"])
    sent = False
    if lead and str(lead.get("platform_user_id") or "").isdigit():
        try:
            vk = vk_adapter.make_vk()
            vk_adapter.send(vk, int(lead["platform_user_id"]), "Ответ юриста:\n" + text)
            sent = True
        except Exception as e:
            print(f"Не удалось отправить ответ клиенту в ВК: {e}")
    return {"ok": True, "vk_sent": sent}

@app.post("/api/admin/threads/{thread_id}/pay_confirm")
async def admin_thread_pay_confirm(thread_id: int, request: Request):
    """Юрист подтверждает оплату консультации: тред становится paid,
    клиенту в тред и в ВК уходит подтверждение."""
    thread = leads.get_thread_by_id(thread_id)
    if not thread:
        raise HTTPException(status_code=404, detail="Обращение не найдено")
    if thread["topic"] != "consult":
        raise HTTPException(status_code=400, detail="Оплата относится только к консультации")
    current = thread.get("pay_status") or "none"
    if current == "paid":
        raise HTTPException(status_code=400, detail="Оплата уже подтверждена")
    # Подтверждаем и когда клиент нажал «Я оплатил», и когда юрист получил
    # деньги напрямую (клиент не отметил оплату в кабинете).
    leads.set_thread_pay_status(thread_id, "paid")
    leads.add_thread_message(thread_id, "lawyer",
                             "Оплата консультации подтверждена. Приступаю к вашему вопросу.")
    lead = leads.get_lead_by_id(thread["lead_id"])
    if lead and str(lead.get("platform_user_id") or "").isdigit():
        try:
            vk = vk_adapter.make_vk()
            vk_adapter.send(vk, int(lead["platform_user_id"]),
                            "Оплата консультации подтверждена. Юрист приступил к вашему вопросу — "
                            "ответ будет в вашем личном кабинете и в этом диалоге.")
        except Exception as e:
            print(f"Не удалось уведомить клиента об оплате: {e}")
    return {"ok": True, "pay_status": "paid"}

@app.post("/api/admin/leads/{lead_id}/status")
async def set_lead_status(lead_id: int, request: Request):
    data = await request.json()
    new_status = data.get("status")
    if not new_status:
        raise HTTPException(status_code=400, detail="No status provided")
    leads.update_lead_status(lead_id, new_status)
    return {"ok": True}

@app.post("/api/admin/leads/{lead_id}/upload")
async def upload_document(lead_id: int, request: Request):
    """Загружает файл в папку лида. Файл классифицируется по содержимому:
    неопознанные отклоняются (415) с перечнем принимаемых типов, опознанные,
    загруженные не в свой блок, — отклоняются (409) с подсказкой, куда грузить."""
    try:
        form = await request.form()
        file = form.get("file")
        block_type = form.get("block_type", None)

        if not file:
            raise HTTPException(status_code=400, detail="No file provided")

        # Получаем лид, чтобы узнать lawyer_id
        lead_info = leads.get_lead_by_id(lead_id)
        if not lead_info:
            raise HTTPException(status_code=404, detail="Lead not found")

        lawyer_id = lead_info["lawyer_id"]

        # Создаем путь: storage/lawyer_X/leads/lead_Y/
        base_dir = os.path.join("storage", f"lawyer_{lawyer_id}", "leads", f"lead_{lead_id}")
        os.makedirs(base_dir, exist_ok=True)

        # Безопасное имя файла
        filename = f"{int(time.time())}_{file.filename}"
        file_path = os.path.join(base_dir, filename)

        # Сохраняем файл на диск — классификатору нужен путь
        content = await file.read()
        with open(file_path, "wb") as f:
            f.write(content)

        from extractors.doc_classifier import classify, ACCEPTED_TEXT
        info = classify(file_path)

        if not info.get("recognized"):
            os.remove(file_path)
            raise HTTPException(status_code=415, detail=ACCEPTED_TEXT)

        if block_type and info["block"] and info["block"] != block_type:
            os.remove(file_path)
            raise HTTPException(status_code=409, detail={
                "message": (f"Это «{info['title']}» — документ относится к блоку "
                            f"«{info['block_name']}». Загрузить его там?"),
                "target_block": info["block"],
            })

        # Сохраняем в БД: тип и название — от классификатора
        leads.save_document(lead_id, info["type_id"], file_path, block_type,
                            doc_title=info["title"])
        print(f"--- [DOC] Загружен: {info['title']} (тип {info['type_id']}, "
              f"блок {info['block'] or '—'})")

        return {"ok": True, "file_path": file_path,
                "title": info["title"], "type_id": info["type_id"]}
    except HTTPException:
        raise  # 415/409 не должны превращаться в 500 общим обработчиком
    except Exception as e:
        print(f"Ошибка загрузки файла: {e}")
        raise HTTPException(status_code=500, detail=str(e))

def _read_office_file(path):
    """Читает текст из Word (.docx) и Excel (.xlsx) бесплатно, без OCR."""
    ext = path.lower().rsplit(".", 1)[-1]
    if ext == "docx":
        import docx  # python-docx
        d = docx.Document(path)
        parts = [p.text for p in d.paragraphs if p.text.strip()]
        for table in d.tables:
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells]
                parts.append(" | ".join(cells))
        return "\n".join(parts)
    if ext == "xlsx":
        import openpyxl
        wb = openpyxl.load_workbook(path, data_only=True)
        parts = []
        for ws in wb.worksheets:
            parts.append(f"=== Лист: {ws.title} ===")
            for row in ws.iter_rows(values_only=True):
                vals = [("" if v is None else str(v)) for v in row]
                if any(vals):
                    parts.append(" | ".join(vals))
        return "\n".join(parts)
    return None
































@app.post("/api/admin/leads/{lead_id}/extract")
async def extract_data(lead_id: int, request: Request):
    """Читает документ (doc_reader), нарезает на чанки (doc_chunker),
    прогоняет каждый через нейросеть и возвращает объединённые данные."""
    data = await request.json()
    raw_text = data.get("text", "").strip()
    block_type = data.get("block_type")
    doc_id = data.get("doc_id")
    force = bool(data.get("force", False))

    if not block_type:
        raise HTTPException(status_code=400, detail="Не указан block_type")
    if block_type not in llm.BLOCK_PROMPTS:
        raise HTTPException(status_code=400, detail=f"Неизвестный блок: {block_type}")

    if raw_text:
        # Ручной ввод текста — одна «виртуальная страница»
        pages = [(1, raw_text)]
    else:
        if not doc_id:
            raise HTTPException(status_code=400, detail="Не передан ни текст, ни doc_id")
        doc = leads.get_document_by_id(doc_id)
        if not doc:
            raise HTTPException(status_code=404, detail="Документ не найден")
        file_path = os.path.abspath(doc["file_path"])
        if not os.path.exists(file_path):
            raise HTTPException(status_code=404, detail="Файл не найден на диске")

        # Выгрузка «Мои объекты» из ЛК Росреестра: без OCR и без нейросети,
        # разбор полностью детерминированный. Тип файла берём из базы —
        # классификатор опознал его по содержимому, расширение роли не играет
        # (csv, txt или файл вообще без расширения).
        # block_hint говорит фронту, в какой блок сложить данные, даже если
        # файл загрузили в другом блоке.
        if (doc.get("doc_type") or "") == "rosreestr_csv":
            from extractors.rosreestr_csv import process_csv
            try:
                result = process_csv(file_path)
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))
            real_estate = result.get("real_estate") or []
            if not real_estate:
                raise HTTPException(status_code=400,
                    detail="В выгрузке не найдено объектов. Проверьте, тот ли файл загружен.")
            print(f"--- [ROSREESTR] Выгрузка разобрана без ИИ: объектов {len(real_estate)}.")
            return {"data": {"real_estate": real_estate}, "block_hint": "property"}

        # Выгрузка из ЛК налогоплательщика (xlsx): без OCR и без нейросети,
        # разбор регэкспами и openpyxl — результат детерминированный.
        # block_hint говорит фронту, в какой блок сложить данные, даже если
        # файл загрузили в другом блоке.
        if file_path.lower().endswith(".xlsx"):
            from extractors.fns_export import process_xlsx
            try:
                result = process_xlsx(file_path)
            except Exception as e:
                raise HTTPException(status_code=500, detail=f"Не удалось разобрать выгрузку xlsx: {e}")
            taxes = result.get("taxes") or []
            if not taxes:
                raise HTTPException(status_code=400,
                    detail="В выгрузке не найдено задолженности. Проверьте, тот ли файл загружен.")
            print(f"--- [FNS] Выгрузка разобрана без ИИ: видов платежей {len(taxes)}, "
                  f"предстоящих платежей {len(result.get('upcoming') or [])}.")
            return {"data": {"taxes": taxes}, "block_hint": "creditors"}

        # Справка ФНС об открытых счетах (КНД 1120498, форма 9ф): PDF с текстовым
        # слоем, разбирается регэкспами без OCR и нейросети. Не наша справка —
        # тихо уходит в обычный конвейер ниже (КИ, сканы и т.д.).
        if file_path.lower().endswith(".pdf"):
            try:
                from extractors.fns_accounts import detect, process as process_acc
                if detect(file_path):
                    result = process_acc(file_path)
                    accounts = result.get("accounts") or []
                    if accounts:
                        print(f"--- [FNS] Справка о счетах разобрана без ИИ: счетов {len(accounts)}.")
                        return {"data": {"accounts": accounts}, "block_hint": "property"}
            except Exception as e:
                print(f"!!! [FNS] Справка о счетах не разобрана, уходим в общий конвейер: {e}")

        # Справка о доходах (КНД 1175018, бывшая 2-НДФЛ): PDF с текстовым слоем,
        # разбор регэкспами без OCR. Не наша справка — тихо уходит в общий конвейер.
        if file_path.lower().endswith(".pdf"):
            try:
                from extractors.fns_income import detect as detect_inc, process as process_inc
                if detect_inc(file_path):
                    result = process_inc(file_path)
                    income = result.get("income") or []
                    if income:
                        m = result["meta"]
                        print(f"--- [FNS] Справка о доходах разобрана без ИИ: агент "
                              f"{m.get('agent') or '?'} за {m.get('year') or '?'} год, месяцев {len(income)}.")
                        return {"data": {"income": income}, "block_hint": "income"}
                    return {"error": "В справке о доходах не найдено помесячных строк. "
                                     "Проверьте, тот ли файл загружен."}
            except Exception as e:
                print(f"!!! [FNS] Справка о доходах не разобрана, уходим в общий конвейер: {e}")

        pages = None
        cache_path = file_path + ".text.json"
        if os.path.exists(cache_path):
            try:
                with open(cache_path, "r", encoding="utf-8") as f:
                    cached = json.load(f)
                pages = [(p["n"], p["t"]) for p in cached.get("pages", [])]
                if pages:
                    print(f"--- [WEB] Текст документа взят из кэша ({len(pages)} стр.) — OCR не запускался, 0 ₽.")
            except Exception:
                pages = None

        if pages is None and file_path.lower().endswith((".docx", ".xlsx")):
            # Word и Excel: текст вынимается библиотеками, OCR не нужен — 0 ₽
            try:
                office_text = _read_office_file(file_path)
                if office_text and office_text.strip():
                    pages = [(1, office_text)]
                    try:
                        with open(cache_path, "w", encoding="utf-8") as f:
                            json.dump({"pages": [{"n": 1, "t": office_text}], "method": "office"},
                                      f, ensure_ascii=False)
                    except Exception as e:
                        print(f"!!! [WEB] Не удалось сохранить кэш текста: {e}")
                    print(f"--- [WEB] Файл Word/Excel прочитан бесплатно: {len(office_text)} символов.")
            except Exception as e:
                raise HTTPException(status_code=500, detail=f"Не удалось прочитать файл Word/Excel: {e}")

        if pages is None:
            try:
                with open(file_path, "rb") as f:
                    file_bytes = f.read()
            except OSError as e:
                raise HTTPException(status_code=500, detail=f"Не удалось прочитать файл: {e}")
            try:
                parsed = doc_reader.read_document(file_bytes)
            except DocReaderError as e:
                raise HTTPException(status_code=500, detail=str(e))
            except Exception as e:
                print(f"!!! [WEB] Неожиданная ошибка чтения файла: {e}")
                raise HTTPException(status_code=500, detail=f"Не удалось распознать файл: {e}")
            if parsed.warnings:
                print(f"--- [WEB] Предупреждения распознавания: {parsed.warnings}")
            print(f"--- [WEB] Файл прочитан. Метод: {parsed.method}, страниц с текстом: {len(parsed.pages)}")
            if not parsed.pages:
                raise HTTPException(status_code=400, detail="В документе не найдено текста. Возможно, документ пуст или повреждён.")
            pages = parsed.pages
            try:
                with open(cache_path, "w", encoding="utf-8") as f:
                    json.dump({"pages": [{"n": n, "t": t} for n, t in pages],
                               "method": parsed.method}, f, ensure_ascii=False)
            except Exception as e:
                print(f"!!! [WEB] Не удалось сохранить кэш текста: {e}")

    all_pages_for_inn = pages
    pages = gateway.prefilter(pages, block_type)
    print(f"--- [GATEWAY] Движок: {gateway.engine_name(all_pages_for_inn)}")

    # Ограничение объёма текста, уходящего в нейросеть (защита бюджета).
    # 80 000 символов ≈ 15–20 страниц. Хотите строже — уменьшите одно число.
    MAX_LLM_CHARS = 50_000
    truncated = False
    total_chars = sum(len(t) for _, t in pages)
    if total_chars > MAX_LLM_CHARS:
        budget = MAX_LLM_CHARS
        kept = []
        for n, t in pages:
            if budget <= 0:
                break
            kept.append((n, t[:budget]))
            budget -= len(t)
        pages = kept
        truncated = True
        print(f"--- [WEB] Текст {total_chars} симв. превышает лимит {MAX_LLM_CHARS}. "
              f"В нейросеть уйдёт {sum(len(t) for _, t in pages)} симв., лишние страницы пропущены.")

    # Кэш результата ИИ: ключ = промпт + текст документа. Поменяете промпт —
    # ключ изменится и кэш честно пересчитается.
    lcache = None
    if doc_id:
        section_text = "\n\n".join(t for _, t in pages)
        key = hashlib.md5(("v4\x00" + llm.BLOCK_PROMPTS[block_type] + "\n\x00\n" + section_text).encode("utf-8")).hexdigest()
        lcache = os.path.join(os.path.dirname(file_path), f".llm_{block_type}_{doc_id}_v4.json")
        # Кэш чтения отключён: «ИИ» теперь всегда пересчитывает блок заново
        # (бывшее поведение «Заново»). Запись результата в кэш оставлена —
        # она ничему не мешает, но читается нигде.

    try:
        extracted_data, truncated = gateway.extract_block(pages, block_type)
    except llm.LlmError as e:
        raise HTTPException(status_code=502, detail=str(e))

    if block_type == "creditors" and not _extract_is_empty(extracted_data):
        extracted_data = gateway.enrich_creditors(extracted_data, all_pages_for_inn)

    if _extract_is_empty(extracted_data):
        print(f"--- [WEB] ВНИМАНИЕ: ИИ вернул пустой результат для блока '{block_type}'. "
              f"В кэш НЕ сохранён. Смотрите строку LLM CHUNK ({block_type}) выше.")
    elif lcache:
        try:
            import glob as _glob
            for old in _glob.glob(os.path.join(os.path.dirname(file_path), f".llm_{block_type}_{doc_id}_*.json")):
                if os.path.abspath(old) != os.path.abspath(lcache):
                    os.remove(old)
            with open(lcache, "w", encoding="utf-8") as f:
                json.dump(extracted_data, f, ensure_ascii=False)
        except Exception:
            pass

    # Пустые списки — не ошибка (в документе могло не оказаться данных для блока)
    if truncated:
        return {"data": extracted_data,
                "warning": "Документ очень большой — обработана только его часть. "
                           "Проверьте итоговые данные: не потерялись ли записи."}
    return {"data": extracted_data}

@app.post("/api/admin/leads/{lead_id}/personal_from_ki")
async def personal_from_ki(lead_id: int):
    """Личные данные из кредитной истории: раздел «ПЕРСОНАЛЬНЫЕ ДАННЫЕ».
    Бесплатно, регэкспами по кэшированному тексту — нейросеть не нужна."""
    docs = leads.get_documents_by_lead(lead_id) or []
    ki_docs = [d for d in docs if (d.get("block_type") or "creditors") == "creditors"]
    if not ki_docs:
        raise HTTPException(
            status_code=400,
            detail="Сначала загрузите кредитную историю в разделе «Кредиторы и обязательные платежи» — там кнопка «Загрузить файл».")
    doc = ki_docs[-1]  # последняя загруженная КИ
    file_path = os.path.abspath(doc["file_path"])
    cache_path = file_path + ".text.json"
    pages = None
    if os.path.exists(cache_path):
        try:
            with open(cache_path, "r", encoding="utf-8") as f:
                cached = json.load(f)
            pages = [(p["n"], p["t"]) for p in cached.get("pages", [])]
        except Exception:
            pages = None
    if not pages:
        if not os.path.exists(file_path):
            raise HTTPException(status_code=404, detail="Файл кредитной истории не найден на диске")
        try:
            with open(file_path, "rb") as f:
                file_bytes = f.read()
            parsed = doc_reader.read_document(file_bytes)
            pages = parsed.pages
            try:
                with open(cache_path, "w", encoding="utf-8") as f:
                    json.dump({"pages": [{"n": n, "t": t} for n, t in pages],
                               "method": parsed.method}, f, ensure_ascii=False)
            except Exception:
                pass
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"Не удалось прочитать кредитную историю: {e}")
    personal = gateway.personal_from_pages(pages)
    if not personal:
        raise HTTPException(status_code=400,
                            detail="В кредитной истории не найден раздел «Персональные данные». Проверьте, тот ли файл загружен.")
    print(f"--- [WEB] Персональные данные извлечены по лиду {lead_id}: полей {len(personal)}.")
    return {"data": personal}


@app.post("/api/admin/leads/{lead_id}/save_data")
async def save_lead_custom_data(lead_id: int, request: Request):
    """Сохраняет проверенные юристом данные в БД."""
    data = await request.json()
    custom_data = data.get("data")
    
    lead = leads.get_lead_by_id(lead_id)
    if not lead:
        raise HTTPException(status_code=404, detail="Лид не найден")
        
    # Обновляем lead_data_json: данные каждого блока хранятся под своим ключом
    # внутри "extracted" — иначе сохранение блока 2 стирало сохранённый блок 1.
    # block_type берём из запроса; если фронт его не передал — определяем
    # по составу полей (loans/taxes -> кредиторы, и т.д.).
    lead_data = lead.get("lead_data", {})
    if not isinstance(lead_data.get("extracted"), dict):
        lead_data["extracted"] = {}
    block = data.get("block_type")
    if not block:
        keys = set(custom_data.keys()) if isinstance(custom_data, dict) else set()
        if keys & {"loans", "taxes"}:
            block = "creditors"
        elif keys & {"real_estate", "movable_property", "accounts"}:
            block = "property"
        elif "income" in keys:
            block = "income"
        elif "deals" in keys:
            block = "deals"
    if block:
        lead_data["extracted"][block] = custom_data
    else:
        lead_data["extracted"] = custom_data

    leads.update_lead_data(lead_id, json.dumps(lead_data, ensure_ascii=False))
    return {"ok": True}

@app.post("/api/admin/leads/{lead_id}/question")
async def lead_question(lead_id: int, request: Request):
    """Обращение клиента юристу из карточки лида: тема, текст и, при желании,
    файл уходят юристу в ВК через универсальную vk_adapter.notify_admin_text.
    Темы: service — вопрос по работе сервиса (бесплатно),
    consult — юридическая консультация (платная)."""
    form = await request.form()
    topic = (form.get("topic") or "").strip()
    text = (form.get("text") or "").strip()
    link = (form.get("link") or "").strip()
    file = form.get("file")

    if topic not in ("service", "consult"):
        raise HTTPException(status_code=400, detail="Неизвестная тема обращения")
    if not text:
        raise HTTPException(status_code=400, detail="Текст обращения не заполнен")

    lead_info = leads.get_lead_by_id(lead_id)
    if not lead_info:
        raise HTTPException(status_code=404, detail="Лид не найден")

    lead_name = lead_info.get("name") or (lead_info.get("lead_data") or {}).get("name") or "без имени"
    topic_hum = ("Вопрос по работе в сервисе (бесплатно)" if topic == "service"
                 else "Юридическая помощь — консультация (платная)")
    message = (f"Обращение от лида #{lead_id} ({lead_name})\n"
               f"Тема: {topic_hum}\n\n{text}")
    if link.startswith("http"):
        message += f"\n\nОткрыть лид в админке: {link}"

    file_path = None
    mime = None
    if file is not None and getattr(file, "filename", None):
        base_dir = os.path.join("storage", f"lawyer_{lead_info['lawyer_id']}",
                                "leads", f"lead_{lead_id}")
        os.makedirs(base_dir, exist_ok=True)
        filename = f"{int(time.time())}_{file.filename}"
        file_path = os.path.join(base_dir, filename)
        with open(file_path, "wb") as f:
            f.write(await file.read())
        mime = file.content_type

    # Обращение сохраняется в БД с историей переписки — база клиентского портала.
    file_name = (file.filename
                 if (file is not None and getattr(file, "filename", None)) else None)
    thread_id = leads.create_thread(lead_id, topic, text,
                                    file_path=file_path, file_name=file_name)

    try:
        vk = vk_adapter.make_vk()
        sent = vk_adapter.notify_admin_text(vk, message, file_path, mime)
    except Exception as e:
        print(f"Не удалось отправить обращение в ВК: {e}")
        sent = False

    # ok=True всегда: обращение сохранено; sent отражает только доставку в ВК.
    return {"ok": True, "thread_id": thread_id, "vk_sent": sent}

@app.get("/api/admin/leads/{lead_id}/threads")
async def get_lead_threads(lead_id: int):
    """Обращения лида с историей переписки."""
    return {"threads": leads.get_lead_threads(lead_id)}

@app.get("/api/admin/leads/{lead_id}/documents")
async def get_lead_documents(lead_id: int, block_type: str = None):
    """Возвращает список всех документов, прикрепленных к лиду."""
    docs = leads.get_documents_by_lead(lead_id, block_type)
    return {"documents": docs}

@app.get("/api/admin/documents/{doc_id}/download")
async def download_document(doc_id: int):
    """Скачивает файл документа по его ID."""
    doc = leads.get_document_by_id(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Документ не найден в базе")
    
    # Делаем путь абсолютным для FileResponse
    abs_path = os.path.abspath(doc["file_path"])
    if os.path.exists(abs_path):
        return FileResponse(abs_path, filename=os.path.basename(abs_path))
    
    raise HTTPException(status_code=404, detail="Файл не найден на диске")

@app.delete("/api/admin/documents/{doc_id}")
async def delete_document(doc_id: int):
    """Удаляет документ с сервера и из базы.

    Протоколы формирования (doc_type «<тип>_protocol») живут вместе со своим
    судебным документом: удаляются вместе с ним и кнопки удаления в админке
    не имеют — правят их только переформирование документа."""
    doc = leads.get_document_by_id(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Документ не найден")

    if (doc.get("block_type") == "court"
            and not doc.get("doc_type", "").endswith("_protocol")):
        for p in (leads.get_documents_by_lead(doc["lead_id"]) or []):
            if (p.get("doc_type") == doc["doc_type"] + "_protocol"
                    and p.get("block_type") == "court"):
                try:
                    if p.get("file_path") and os.path.exists(p["file_path"]):
                        os.remove(p["file_path"])
                except OSError:
                    pass
                leads.delete_document_by_id(p["id"])

    # Удаляем файл с диска вместе с его кэш-файлами
    abs_path = os.path.abspath(doc["file_path"])
    folder = os.path.dirname(abs_path)
    if os.path.exists(abs_path):
        os.remove(abs_path)
    if os.path.exists(abs_path + ".text.json"):
        os.remove(abs_path + ".text.json")
    try:
        for name in os.listdir(folder):
            # Кэши ИИ в этой папке лидов; хеш считается от текста документа,
            # поэтому старые кэши не могут попасть в новый документ по ошибке
            if name.startswith(".llm_") and name.endswith(".json"):
                os.remove(os.path.join(folder, name))
    except OSError:
        pass
        
    # Удаляем из БД
    leads.delete_document_by_id(doc_id)
    return {"ok": True}
    
@app.post("/api/stt")
async def stt_endpoint(request: Request):
    """Принимает аудиофайл от виджета, конвертирует в oggopus и возвращает распознанный текст."""
    try:
        form = await request.form()
        audio_file = form.get("audio")
        if not audio_file:
            raise HTTPException(status_code=400, detail="No audio file")
        
        audio_bytes = await audio_file.read()
        
        # Создаем временные файлы: один для входящего (input), другой для конвертированного (output)
        with tempfile.NamedTemporaryFile(delete=False, suffix=".tmp") as tmp_in, \
             tempfile.NamedTemporaryFile(delete=False, suffix=".ogg") as tmp_out:
            tmp_in.write(audio_bytes)
            tmp_in_path = tmp_in.name
            tmp_out_path = tmp_out.name

        # Конвертируем в формат ogg (opus) с помощью ffmpeg
        # Это универсальное решение: браузер может отдать webm, mp4, wav — ffmpeg сделает из этого oggopus
        try:
            subprocess.run(
                ["ffmpeg", "-y", "-i", tmp_in_path, "-c:a", "libopus", "-b:a", "48000", tmp_out_path],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL
            )
            
            with open(tmp_out_path, "rb") as f:
                converted_audio = f.read()
        finally:
            # Удаляем временные файлы, чтобы не забивать диск сервера
            if os.path.exists(tmp_in_path):
                os.remove(tmp_in_path)
            if os.path.exists(tmp_out_path):
                os.remove(tmp_out_path)

        # Отправляем в SpeechKit уже готовый oggopus
        text = stt.transcribe(converted_audio, audio_format="oggopus")
        if text:
            return {"text": text}
        else:
            return {"error": "Не удалось распознать речь"}
    except Exception as e:
        print(f"Ошибка API STT: {e}")
        return {"error": "Ошибка сервера при распознавании"}

# --- РАЗДАЧА СТАТИЧЕСКИХ ФАЙЛОВ (HTML ЛЕНДИНГА) ---
@app.get("/")
@app.get("/lidhunter-landing.html")
def read_index():
    file_path = os.path.join("static", "lidhunter-landing.html")
    if os.path.exists(file_path):
        return FileResponse(file_path)
    return {"error": "Файл lidhunter-landing.html не найден в папке static"}

# ================= Личный кабинет клиента =================

def require_client_lead(request: Request):
    """Проверяет клиентскую сессию на КАЖДОМ клиентском эндпоинте.
    Возвращает lead_id или 401. Клиент никогда не передаёт lead_id в запросе —
    бэкенд сам знает его лид, поэтому чужие данные не получить."""
    raw = request.headers.get("X-Session-Token", "")
    lead_id = leads.get_client_session(raw)
    if not lead_id:
        raise HTTPException(status_code=401, detail="Сессия истекла — войдите по личной ссылке")
    return lead_id


@app.post("/api/client/login")
async def client_login(data: dict):
    """Вход по magic-link: токен одноразовый, дальше — долгосрочная сессия."""
    lead_id = leads.use_client_token(data.get("token"))
    if not lead_id:
        raise HTTPException(status_code=401, detail="Ссылка недействительна или срок её истёк")
    session = leads.create_client_session(lead_id)
    return {"ok": True, "lead_id": lead_id, "session": session}


@app.get("/api/client/me")
async def client_me(request: Request):
    """Полная карточка лида клиента: анкета, блоки данных, статус.
    Клиент получает только СВОЙ лид — lead_id берётся из сессии."""
    lead_id = require_client_lead(request)
    lead = leads.get_lead_by_id(lead_id)
    if not lead:
        raise HTTPException(status_code=404, detail="Лид не найден")
    lead.pop("lead_data_json", None)
    return {"ok": True, "lead": lead}


@app.get("/api/client/documents")
async def client_documents(request: Request):
    lead_id = require_client_lead(request)
    return {"documents": leads.get_documents_by_lead(lead_id)}


@app.get("/api/client/documents/{doc_id}/download")
async def client_download_document(doc_id: int, request: Request):
    lead_id = require_client_lead(request)
    doc = leads.get_document_by_id(doc_id)
    if not doc or doc.get("lead_id") != lead_id:
        raise HTTPException(status_code=404, detail="Документ не найден в базе")
    abs_path = os.path.abspath(doc["file_path"])
    if os.path.exists(abs_path):
        return FileResponse(abs_path, filename=os.path.basename(abs_path))
    raise HTTPException(status_code=404, detail="Файл не найден на диске")


@app.get("/api/client/threads")
async def client_threads(request: Request):
    lead_id = require_client_lead(request)
    return {"threads": leads.get_lead_threads(lead_id)}


@app.post("/api/client/question")
async def client_question(request: Request):
    """Новое обращение от клиента в его личном кабинете (тема, текст, файл)."""
    lead_id = require_client_lead(request)
    form = await request.form()
    topic = (form.get("topic") or "").strip()
    text = (form.get("text") or "").strip()
    file = form.get("file")
    if topic not in ("service", "consult"):
        raise HTTPException(status_code=400, detail="Неверная тема обращения")
    if not text:
        raise HTTPException(status_code=400, detail="Опишите ваш вопрос")
    lead_info = leads.get_lead_by_id(lead_id)
    message = (f"Новое обращение от клиента из личного кабинета\n"
               f"Лид: {lead_id} ({lead_info['name']})\n"
               f"Тема: {'Консультация' if topic == 'consult' else 'Вопрос по сервису'}\n"
               f"Текст: {text}")
    file_path = None
    mime = None
    if file is not None and getattr(file, "filename", None):
        base_dir = os.path.join("storage", f"lawyer_{lead_info['lawyer_id']}",
                                "leads", f"lead_{lead_id}")
        os.makedirs(base_dir, exist_ok=True)
        filename = f"{int(time.time())}_{file.filename}"
        file_path = os.path.join(base_dir, filename)
        with open(file_path, "wb") as f:
            f.write(await file.read())
        mime = file.content_type
    file_name = (file.filename
                 if (file is not None and getattr(file, "filename", None)) else None)
    thread_id = leads.create_thread(lead_id, topic, text,
                                    file_path=file_path, file_name=file_name)
    try:
        vk = vk_adapter.make_vk()
        sent = vk_adapter.notify_admin_text(vk, message, file_path, mime)
    except Exception as e:
        print(f"Не удалось отправить обращение в ВК: {e}")
        sent = False
    return {"ok": True, "thread_id": thread_id, "vk_sent": sent}


# Клиентские версии действий, которые раньше ходили через открытые админ-эндпоинты.
# Логика не дублируется — переиспользуются те же функции с lead_id из клиентской сессии.
@app.post("/api/client/upload")
async def client_upload(request: Request):
    lead_id = require_client_lead(request)
    return await upload_document(lead_id, request)


@app.post("/api/client/extract")
async def client_extract(request: Request):
    lead_id = require_client_lead(request)
    return await extract_data(lead_id, request)


@app.post("/api/client/personal_from_ki")
async def client_personal_from_ki(request: Request):
    lead_id = require_client_lead(request)
    return await personal_from_ki(lead_id)


@app.post("/api/client/save_data")
async def client_save_data(request: Request):
    lead_id = require_client_lead(request)
    return await save_lead_custom_data(lead_id, request)


@app.delete("/api/client/documents/{doc_id}")
async def client_delete_document(doc_id: int, request: Request):
    lead_id = require_client_lead(request)
    doc = leads.get_document_by_id(doc_id)
    if not doc or doc.get("lead_id") != lead_id:
        raise HTTPException(status_code=404, detail="Документ не найден")
    return await delete_document(doc_id)


@app.get("/api/client/pay_info")
async def client_pay_info(request: Request, thread_id: int = None):
    """Страховочный маршрут: реквизиты без привязки к обращению.
    Если передан thread_id — добавляется комментарий «Лид N-M»."""
    lead_id = require_client_lead(request)
    info = getattr(config, "PAYMENT_INFO", "Реквизиты уточнит юрист.")
    comment = None
    if thread_id:
        thread = leads.get_thread_by_id(thread_id)
        if thread and thread["lead_id"] == lead_id:
            comment = f"Лид {lead_id}-{thread_id}"
    return {"sum": getattr(config, "PAYMENT_SUM_RUB", 1500), "info": info, "comment": comment}


@app.get("/api/client/threads/{thread_id}/pay_info")
async def client_thread_pay_info(thread_id: int, request: Request):
    """Реквизиты оплаты консультации для конкретного обращения.
    Комментарий формируется автоматически: «Лид N-M» — юрист сверяет
    платёж без уточнений. Реквизиты берутся из config."""
    lead_id = require_client_lead(request)
    thread = leads.get_thread_by_id(thread_id)
    if not thread or thread["lead_id"] != lead_id:
        raise HTTPException(status_code=404, detail="Обращение не найдено")
    info = getattr(config, "PAYMENT_INFO", "Реквизиты уточнит юрист.")
    return {"sum": getattr(config, "PAYMENT_SUM_RUB", 1500), "info": info,
            "comment": f"Лид {lead_id}-{thread_id}"}


@app.post("/api/client/threads/{thread_id}/pay")
async def client_thread_pay(thread_id: int, request: Request):
    """Клиент отмечает оплату консультации: тред переходит в waiting,
    юристу уходит уведомление. Подтверждает юрист вручную."""
    lead_id = require_client_lead(request)
    thread = leads.get_thread_by_id(thread_id)
    if not thread or thread["lead_id"] != lead_id:
        raise HTTPException(status_code=404, detail="Обращение не найдено")
    if thread["topic"] != "consult":
        raise HTTPException(status_code=400, detail="Оплата относится только к консультации")
    current = thread.get("pay_status") or "none"
    if current == "paid":
        raise HTTPException(status_code=400, detail="Эта консультация уже оплачена")
    if current == "waiting":
        return {"ok": True, "pay_status": "waiting"}
    leads.set_thread_pay_status(thread_id, "waiting")
    leads.add_thread_message(thread_id, "client", "Я оплатил консультацию по СБП — жду подтверждения.")
    lead_info = leads.get_lead_by_id(lead_id)
    try:
        vk = vk_adapter.make_vk()
        vk_adapter.notify_admin_text(vk, "Клиент отметил оплату консультации "
                                     f"(лид {lead_id}, {lead_info['name'] if lead_info else '—'}). "
                                     "Подтвердите в админке — кнопка «Подтвердить оплату» в обращении.")
    except Exception as e:
        print(f"Не удалось уведомить юриста об оплате: {e}")
    return {"ok": True, "pay_status": "waiting"}


@app.get("/api/client/court_docs/checklist")
async def client_court_checklist(request: Request):
    """Чек-лист «Выгрузки для суда» — те же функции, что у юриста,
    но lead_id берётся из клиентской сессии."""
    lead_id = require_client_lead(request)
    return await court_docs_router.court_docs_checklist(lead_id)


@app.post("/api/client/court_docs/generate")
async def client_court_generate(request: Request):
    """Генерация документа выгрузки из клиентского кабинета."""
    lead_id = require_client_lead(request)
    return await court_docs_router.generate_court_doc(lead_id, request)


@app.get("/client")
@app.get("/client/")
def read_client():
    """Личный кабинет клиента — тот же admin.html, режим определяется на фронте."""
    file_path = os.path.join("static", "admin.html")
    if os.path.exists(file_path):
        return FileResponse(file_path)
    return {"error": "Файл admin.html не найден в папке static"}

@app.get("/admin")
@app.get("/admin/")
def read_admin():
    file_path = os.path.join("static", "admin.html")
    if os.path.exists(file_path):
        return FileResponse(file_path)
    return {"error": "Файл admin.html не найден в папке static"}

# Карта гайдов: slug -> (файл в guides/, имя при скачивании).
GUIDE_FILES = {
    "otkaz-kollektory": ("otkaz-kollektory.docx",
                         "Шаблон заявления об отказе от взаимодействия с коллекторами.docx"),
    "sudebny-prikaz": ("sudebny-prikaz.docx",
                       "Судебный приказ — как отменить за 10 дней.docx"),
    "mfc-spisanie": ("mfc-spisanie.docx",
                     "Списание долгов через МФЦ — пошаговая памятка.docx"),
    "pristavy-otvet": ("pristavy-otvet.docx",
                       "Как отвечать приставам — памятка должника.docx"),
    "edinstvennoe-zhilyo": ("edinstvennoe-zhilyo.docx",
                            "Сохранят ли единственное жильё — памятка.docx"),
    "kreditnaya-istoriya": ("kreditnaya-istoriya.docx",
                            "Как проверить кредитную историю — памятка.docx"),
}
GUIDE_MIME = ("application/vnd.openxmlformats-officedocument."
              "wordprocessingml.document")


@app.get("/guide/{slug}")
async def guide_file(slug: str):
    """Бесплатные гайды: готовые DOCX из каталога guides/ в репозитории.
    Ссылки в диалоге бота ведут сюда (через nginx /bankrot_api/)."""
    gdir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "guides")
    item = GUIDE_FILES.get(slug)
    if not item:
        raise HTTPException(status_code=404, detail="Гайд не найден")
    fname, download_name = item
    fpath = os.path.join(gdir, fname)
    if not os.path.exists(fpath):
        raise HTTPException(status_code=404, detail="Гайд не найден")
    return FileResponse(fpath, filename=download_name, media_type=GUIDE_MIME)


@app.get("/robots.txt")
def read_robots():
    file_path = os.path.join("static", "robots.txt")
    if os.path.exists(file_path):
        return FileResponse(file_path)
    return "User-agent: *\nDisallow: /"


if __name__ == "__main__":
    leads.init_db()
    uvicorn.run(app, host="0.0.0.0", port=8000)
