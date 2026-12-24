# -*- coding: utf-8 -*-
"""
Хранение лидов, сессий и настроек в SQLite.
Обновлено под мультитенантную архитектуру (юристы, лиды, площадки).
"""

import json
import sqlite3
import time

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


def init_db(path=None):
    path = path or config.DB_PATH
    with sqlite3.connect(path) as con:
        con.executescript(DDL)
        con.executescript(DDL_THREADS)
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


def save_lead(vk_id, lead, lawyer_id=1, integration_id=None, path=None):
    """Сохраняет заявку в новую структуру. Возвращает id записи."""
    path = path or config.DB_PATH
    init_db(path)
    
    name = lead.get("name", "")
    phone = lead.get("phone", "")
    
    # Весь словарь лида (включая ответы на вопросы) упаковываем в JSON
    lead_data_json = json.dumps(lead, ensure_ascii=False)
    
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
