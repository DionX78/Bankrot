# -*- coding: utf-8 -*-
"""
Хранение лидов, сессий и настроек в SQLite.
Обновлено под мультитенантную архитектуру (юристы, лиды, площадки).
"""

import hashlib
import json
import secrets
import sqlite3
import time
from datetime import datetime, timedelta

import config

# Схема БД (для автоматического создания при старте)
DDL = """
CREATE TABLE IF NOT EXISTS lawyers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    name TEXT,
    role TEXT DEFAULT 'lawyer',
    subscription_until TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    lawyer_id INTEGER PRIMARY KEY,
    bot_name TEXT,
    prices_json TEXT,
    nurture_delay_hours INTEGER DEFAULT 24,
    nurture_discount_text TEXT,
    FOREIGN KEY (lawyer_id) REFERENCES lawyers(id)
);

CREATE TABLE IF NOT EXISTS integrations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lawyer_id INTEGER NOT NULL,
    platform TEXT NOT NULL,
    credentials TEXT NOT NULL,
    is_active INTEGER DEFAULT 1,
    FOREIGN KEY (lawyer_id) REFERENCES lawyers(id)
);

CREATE TABLE IF NOT EXISTS leads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lawyer_id INTEGER NOT NULL,
    integration_id INTEGER,
    platform_user_id TEXT,
    name TEXT,
    phone TEXT,
    status TEXT DEFAULT 'new',
    lead_data_json TEXT,
    created_at TEXT,
    FOREIGN KEY (lawyer_id) REFERENCES lawyers(id),
    FOREIGN KEY (integration_id) REFERENCES integrations(id)
);

CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id INTEGER NOT NULL,
    doc_type TEXT,
    block_type TEXT, -- К какому блоку опросника относится (creditors, property, income, deals)
    file_path TEXT NOT NULL,
    doc_title TEXT,  -- человеческое название из классификатора ("Справка о доходах (НДФЛ) — за 2022 год — АО «ТИНЬКОФФ БАНК»")
    created_at TEXT,
    FOREIGN KEY (lead_id) REFERENCES leads(id)
);

CREATE TABLE IF NOT EXISTS templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lawyer_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    doc_type TEXT NOT NULL,
    file_path TEXT NOT NULL,
    FOREIGN KEY (lawyer_id) REFERENCES lawyers(id)
);

CREATE TABLE IF NOT EXISTS support_tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lawyer_id INTEGER NOT NULL,
    message TEXT NOT NULL,
    status TEXT DEFAULT 'new',
    created_at TEXT,
    FOREIGN KEY (lawyer_id) REFERENCES lawyers(id)
);

CREATE TABLE IF NOT EXISTS sessions (
    user_id TEXT PRIMARY KEY,
    data    TEXT,
    ts      REAL
);
"""

# Обращения клиентов юристу с историей переписки (этап «клиентский сервис»).
# Отдельный скрипт, чтобы не менять DDL: выполняется сразу после него в init_db.
DDL_THREADS = """
CREATE TABLE IF NOT EXISTS threads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id INTEGER NOT NULL,
    topic TEXT NOT NULL DEFAULT 'service',
    status TEXT DEFAULT 'open',
    created_at TEXT DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS thread_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    thread_id INTEGER NOT NULL,
    author_role TEXT NOT NULL,
    text TEXT,
    file_path TEXT,
    file_name TEXT,
    created_at TEXT DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (thread_id) REFERENCES threads(id)
);
"""

# Magic-link токены клиентов: в БД хранится только хеш, чтобы утечка базы
# не раскрывала рабочие ссылки. Повторное прохождение опроса не создаёт дублей.
DDL_CLIENT_TOKENS = """
CREATE TABLE IF NOT EXISTS client_tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token_hash TEXT UNIQUE NOT NULL,
    lead_id INTEGER NOT NULL,
    platform TEXT,
    platform_user_id TEXT,
    used_at TEXT,
    expires_at TEXT NOT NULL,
    created_at TEXT DEFAULT (datetime('now', 'localtime'))
);
"""


def init_db(path=None):
    path = path or config.DB_PATH
    with sqlite3.connect(path) as con:
        con.executescript(DDL)
        con.executescript(DDL_THREADS)
        con.executescript(DDL_CLIENT_TOKENS)
        # Миграция: колонка doc_title добавлена позже, у существующей базы
        # её нет — CREATE TABLE IF NOT EXISTS её не добавит.
        cols = [r[1] for r in con.execute("PRAGMA table_info(documents)")]
        if "doc_title" not in cols:
            con.execute("ALTER TABLE documents ADD COLUMN doc_title TEXT")


def save_session(user_id, session):
    path = config.DB_PATH
    init_db(path)
    with sqlite3.connect(path) as con:
        con.execute(
            "INSERT OR REPLACE INTO sessions (user_id, data, ts) VALUES (?, ?, ?)",
            (str(user_id), json.dumps(session, ensure_ascii=False), time.time())
        )


def load_session(user_id):
    path = config.DB_PATH
    init_db(path)
    with sqlite3.connect(path) as con:
        con.row_factory = sqlite3.Row
        row = con.execute("SELECT data FROM sessions WHERE user_id = ?", (str(user_id),)).fetchone()
        if row:
            try:
                return json.loads(row["data"])
            except Exception:
                return None
        return None


def save_lead(vk_id, lead, lawyer_id=1, integration_id=None, path=None, platform=None):
    """Сохраняет заявку. Если у клиента уже есть активный magic-link (по платформе
    или телефону), лид не дублируется — обновляется существующий, и старая ссылка
    продолжает вести в тот же личный кабинет с его заполненными данными."""
    path = path or config.DB_PATH
    init_db(path)
    
    name = lead.get("name", "")
    phone = _norm_phone(lead.get("phone", ""))
    
    # Весь словарь лида (включая ответы на вопросы) упаковываем в JSON.
    # В lead_data телефон оставляем как ввёл клиент — нормализуется только поле phone.
    lead_data_json = json.dumps(lead, ensure_ascii=False)
    
    existing = find_active_client_lead(platform, str(vk_id), phone, path)
    if existing:
        with sqlite3.connect(path) as con:
            con.execute(
                "UPDATE leads SET name = ?, phone = ?, lead_data_json = ? WHERE id = ?",
                (name, phone, lead_data_json, existing))
        return existing
    
    with sqlite3.connect(path) as con:
        cur = con.execute(
            "INSERT INTO leads (lawyer_id, integration_id, platform_user_id, name, phone, status, lead_data_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, 'new', ?, ?)",
            (lawyer_id, integration_id, str(vk_id), name, phone, lead_data_json, time.strftime("%Y-%m-%d %H:%M:%S"))
        )
        return cur.lastrowid


def get_leads_by_lawyer(lawyer_id, path=None):
    """Возвращает все заявки конкретного юриста (свежие сверху)."""
    path = path or config.DB_PATH
    init_db(path)
    with sqlite3.connect(path) as con:
        con.row_factory = sqlite3.Row
        rows = con.execute("SELECT * FROM leads WHERE lawyer_id = ? ORDER BY id DESC", (lawyer_id,)).fetchall()
        return [dict(r) for r in rows]


def format_lead(lead, vk_id):
    """Человекочитаемый текст уведомления для юриста."""
    if lead.get("route") in ("другой вопрос", "запрос к юристу"):
        lines = [
            "💬 Новое обращение (не банкротство)",
            "",
            "Тип: " + lead.get("route", "—"),
            "Вопрос: " + lead.get("other_question", "—"),
        ]
        if lead.get("name") or lead.get("phone"):
            lines.append("")
            lines.append("Контакты клиента:")
            if lead.get("name"): lines.append("Имя: " + lead.get("name"))
            if lead.get("phone"): lines.append("Телефон: " + lead.get("phone"))
            if lead.get("max"): lines.append("МАКС: " + lead.get("max"))
            
        if str(vk_id).startswith("web_"):
            lines.extend([
                "",
                "Источник: Сайт (Web Widget)",
                "Время: " + time.strftime("%Y-%m-%d %H:%M:%S"),
            ])
        else:
            lines.extend([
                "",
                "VK: https://vk.com/id" + str(vk_id),
                "Время: " + time.strftime("%Y-%m-%d %H:%M:%S"),
            ])
        return "\n".join(lines)

    lines = [
        "🔥 Новый лид по банкротству!",
        "",
        "Имя: " + lead.get("name", "—"),
        "Телефон: " + lead.get("phone", "—"),
        "МАКС: " + lead.get("max", "—"),
        "Маршрут: " + lead.get("route", "—"),
        "",
        "Квалификация:",
        "Статус: " + lead.get("status", "—"),
        "Долги: " + lead.get("debts", "—") + ", сумма: " + lead.get("debt", "—"),
        "Алименты/вред: " + lead.get("alimony", "—")
        + ", просрочка 3+ мес.: " + lead.get("overdue", "—"),
        "Приставы: " + lead.get("pristavy", "—"),
        "Имущество: " + lead.get("property", "—"),
        "Доход: " + lead.get("income", "—"),
        "Прошлое банкротство: " + lead.get("past_bankruptcy", "—")
        + ", сделки за 3 года: " + lead.get("recent_deals", "—"),
        "",
        "VK: https://vk.com/id" + str(vk_id),
        "Время: " + time.strftime("%Y-%m-%d %H:%M:%S"),
    ]
    return "\n".join(lines)

# --- Вспомогательные функции для ЛК ---
def get_settings(lawyer_id):
    with sqlite3.connect(config.DB_PATH) as con:
        con.row_factory = sqlite3.Row
        row = con.execute("SELECT * FROM settings WHERE lawyer_id = ?", (lawyer_id,)).fetchone()
        return dict(row) if row else None

def get_lawyer_by_email(email):
    with sqlite3.connect(config.DB_PATH) as con:
        con.row_factory = sqlite3.Row
        return con.execute("SELECT * FROM lawyers WHERE email = ?", (email,)).fetchone()

def get_leads_by_lawyer(lawyer_id, status_filter=None):
    with sqlite3.connect(config.DB_PATH) as con:
        con.row_factory = sqlite3.Row
        query = "SELECT * FROM leads WHERE lawyer_id = ?"
        params = [lawyer_id]
        if status_filter and status_filter != "all":
            query += " AND status = ?"
            params.append(status_filter)
        query += " ORDER BY id DESC"
        
        rows = con.execute(query, params).fetchall()
        result = []
        for row in rows:
            r = dict(row)
            try:
                r["lead_data"] = json.loads(r["lead_data_json"])
            except:
                r["lead_data"] = {}
            result.append(r)
        return result

def update_lead_status(lead_id, new_status):
    with sqlite3.connect(config.DB_PATH) as con:
        con.execute("UPDATE leads SET status = ? WHERE id = ?", (new_status, lead_id))
        con.commit()

# --- ФУНКЦИИ ДЛЯ ЛИЧНОГО КАБИНЕТА ---

def get_lawyer_by_email(email):
    with sqlite3.connect(config.DB_PATH) as con:
        con.row_factory = sqlite3.Row
        return con.execute("SELECT * FROM lawyers WHERE email = ?", (email,)).fetchone()

def get_leads_by_lawyer(lawyer_id, status_filter=None):
    with sqlite3.connect(config.DB_PATH) as con:
        con.row_factory = sqlite3.Row
        query = "SELECT * FROM leads WHERE lawyer_id = ?"
        params = [lawyer_id]
        if status_filter and status_filter != "all":
            query += " AND status = ?"
            params.append(status_filter)
        query += " ORDER BY id DESC"
        
        rows = con.execute(query, params).fetchall()
        # Распаковываем JSON с данными лида для удобства фронтенда
        result = []
        for row in rows:
            r = dict(row)
            try:
                r["lead_data"] = json.loads(r["lead_data_json"])
            except:
                r["lead_data"] = {}
            result.append(r)
        return result

def update_lead_status(lead_id, new_status):
    with sqlite3.connect(config.DB_PATH) as con:
        con.execute("UPDATE leads SET status = ? WHERE id = ?", (new_status, lead_id))
        con.commit()

def save_document(lead_id, doc_type, file_path, block_type=None, doc_title=None):
    with sqlite3.connect(config.DB_PATH) as con:
        con.execute(
            "INSERT INTO documents (lead_id, doc_type, block_type, file_path, doc_title, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (lead_id, doc_type, block_type, file_path, doc_title, time.strftime("%Y-%m-%d %H:%M:%S"))
        )
        con.commit()

def get_lead_by_id(lead_id):
    with sqlite3.connect(config.DB_PATH) as con:
        con.row_factory = sqlite3.Row
        row = con.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
        if row:
            r = dict(row)
            try:
                r["lead_data"] = json.loads(r["lead_data_json"])
            except:
                r["lead_data"] = {}
            return r
        return None

def get_documents_by_lead(lead_id, block_type=None):
    with sqlite3.connect(config.DB_PATH) as con:
        con.row_factory = sqlite3.Row
        if block_type:
            rows = con.execute("SELECT * FROM documents WHERE lead_id = ? AND block_type = ? ORDER BY id DESC", (lead_id, block_type)).fetchall()
        else:
            rows = con.execute("SELECT * FROM documents WHERE lead_id = ? ORDER BY id DESC", (lead_id,)).fetchall()
        return [dict(r) for r in rows]

def update_lead_data(lead_id, new_data_json):
    with sqlite3.connect(config.DB_PATH) as con:
        con.execute("UPDATE leads SET lead_data_json = ? WHERE id = ?", (new_data_json, lead_id))
        con.commit()

def get_document_by_id(doc_id):
    with sqlite3.connect(config.DB_PATH) as con:
        con.row_factory = sqlite3.Row
        row = con.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
        return dict(row) if row else None

def delete_document_by_id(doc_id):
    with sqlite3.connect(config.DB_PATH) as con:
        con.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
        con.commit()


# ================= Обращения клиентов (треды) =================

def create_thread(lead_id, topic, text, file_path=None, file_name=None, author_role="client"):
    """Создаёт обращение с первым сообщением. Возвращает id обращения."""
    with sqlite3.connect(config.DB_PATH) as con:
        cur = con.execute(
            "INSERT INTO threads (lead_id, topic) VALUES (?, ?)", (lead_id, topic))
        thread_id = cur.lastrowid
        con.execute(
            "INSERT INTO thread_messages (thread_id, author_role, text, file_path, file_name) "
            "VALUES (?, ?, ?, ?, ?)",
            (thread_id, author_role, text, file_path, file_name))
        con.commit()
        return thread_id


def add_thread_message(thread_id, author_role, text, file_path=None, file_name=None):
    """Добавляет сообщение в существующее обращение."""
    with sqlite3.connect(config.DB_PATH) as con:
        con.execute(
            "INSERT INTO thread_messages (thread_id, author_role, text, file_path, file_name) "
            "VALUES (?, ?, ?, ?, ?)",
            (thread_id, author_role, text, file_path, file_name))
        con.commit()


def get_lead_threads(lead_id):
    """Все обращения лида с полной историей сообщений. Новые обращения сверху."""
    with sqlite3.connect(config.DB_PATH) as con:
        con.row_factory = sqlite3.Row
        rows = con.execute(
            "SELECT * FROM threads WHERE lead_id = ? ORDER BY id DESC", (lead_id,)).fetchall()
        threads = []
        for r in rows:
            msgs = con.execute(
                "SELECT * FROM thread_messages WHERE thread_id = ? ORDER BY id",
                (r["id"],)).fetchall()
            threads.append({"id": r["id"], "topic": r["topic"], "status": r["status"],
                            "created_at": r["created_at"],
                            "messages": [dict(m) for m in msgs]})
        return threads

# ================= Личный кабинет клиента (magic-link) =================

TOKEN_TTL_DAYS = 14
SESSION_TTL_DAYS = 90


def _token_hash(raw_token):
    return hashlib.sha256(raw_token.encode()).hexdigest()


def _digits(s):
    return "".join(ch for ch in (s or "") if ch.isdigit())


def _norm_phone(s):
    """Приводит телефон к единому виду +7XXXXXXXXXX — для записи в БД
    и для поиска, чтобы «+7 923 ...» и «8923...» не делали разных лидов."""
    d = _digits(s)
    if len(d) == 11 and d[0] in "78":
        return "+7" + d[1:]
    if len(d) == 10:
        return "+7" + d
    return s or ""


def create_client_token(lead_id, platform=None, platform_user_id=None, path=None):
    """Создаёт magic-link токен клиента. Возвращает СЫРОЙ токен (один раз);
    в БД хранится только хеш. Ссылка: <домен>/bankrot_client/?token=<raw>."""
    path = path or config.DB_PATH
    init_db(path)
    raw = secrets.token_urlsafe(32)
    expires = (datetime.now() + timedelta(days=TOKEN_TTL_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
    with sqlite3.connect(path) as con:
        con.execute(
            "INSERT INTO client_tokens (token_hash, lead_id, platform, platform_user_id, expires_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (_token_hash(raw), lead_id, platform, None if platform_user_id is None else str(platform_user_id), expires))
        con.commit()
    return raw


def use_client_token(raw_token, path=None):
    """Валидирует magic-link при входе: срок, существование. Ссылка действует
    весь срок жизни токена: клиент может открыть её повторно (например,
    с другого устройства). used_at — отметка первого входа.
    Возвращает lead_id или None."""
    if not raw_token:
        return None
    path = path or config.DB_PATH
    init_db(path)
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    with sqlite3.connect(path) as con:
        con.row_factory = sqlite3.Row
        row = con.execute(
            "SELECT * FROM client_tokens WHERE token_hash = ?",
            (_token_hash(raw_token),)).fetchone()
        if not row or row["expires_at"] < now:
            return None
        if row["used_at"] is None:
            con.execute("UPDATE client_tokens SET used_at = ? WHERE id = ?", (now, row["id"]))
            con.commit()
        return row["lead_id"]


def create_client_session(lead_id, path=None):
    """Долгосрочная клиентская сессия после первого входа по magic-link.
    Возвращает СЫРОЙ токен сессии (хранится в localStorage клиента)."""
    path = path or config.DB_PATH
    init_db(path)
    raw = secrets.token_urlsafe(32)
    save_session("client:" + _token_hash(raw), {"role": "client", "lead_id": lead_id})
    return raw


def get_client_session(raw_session, path=None):
    """Проверяет сессию клиента. Возвращает lead_id или None."""
    if not raw_session:
        return None
    path = path or config.DB_PATH
    init_db(path)
    key = "client:" + _token_hash(raw_session)
    with sqlite3.connect(path) as con:
        con.row_factory = sqlite3.Row
        row = con.execute("SELECT data, ts FROM sessions WHERE user_id = ?", (key,)).fetchone()
        if not row:
            return None
        if time.time() - float(row["ts"] or 0) > SESSION_TTL_DAYS * 86400:
            return None
        try:
            data = json.loads(row["data"])
        except Exception:
            return None
        if data.get("role") != "client":
            return None
        # Продлеваем сессию при каждом использовании: активный клиент не теряет
        # доступ к кабинету, пока пользуется им (90 дней от последнего визита)
        con.execute("UPDATE sessions SET ts = ? WHERE user_id = ?", (time.time(), key))
        con.commit()
        return data.get("lead_id")


def find_active_client_lead(platform=None, platform_user_id=None, phone=None, path=None):
    """Ищет лид клиента с действующим magic-link. Сначала по платформе,
    затем по совпадению цифр телефона. Возвращает lead_id или None."""
    path = path or config.DB_PATH
    init_db(path)
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    with sqlite3.connect(path) as con:
        con.row_factory = sqlite3.Row
        rows = con.execute(
            "SELECT DISTINCT lead_id FROM client_tokens WHERE expires_at > ?",
            (now,)).fetchall()
        if not rows:
            return None
        ids = [r["lead_id"] for r in rows]
        marks = ",".join("?" * len(ids))
        if platform and platform_user_id:
            row = con.execute(
                f"SELECT id FROM leads WHERE id IN ({marks}) AND platform_user_id = ? LIMIT 1",
                ids + [str(platform_user_id)]).fetchone()
            if row:
                return row["id"]
        if phone:
            want = _norm_phone(phone)
            if want:
                for row in con.execute(
                        f"SELECT id, phone FROM leads WHERE id IN ({marks}) AND phone IS NOT NULL",
                        ids).fetchall():
                    if _norm_phone(row["phone"]) == want:
                        return row["id"]
        return None
