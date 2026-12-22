# -*- coding: utf-8 -*-
"""
egrul.py — юридический адрес организации по ИНН.
Пути получения (по порядку):
  1) открытые данные ЕГРЮЛ (зеркало ФНС egrul.itsoft.ru) — один GET, быстро;
  2) официальная выписка ФНС (egrul.nalog.ru, PDF) — медленнее, как запасной.
Без нейросети. Загрузка идёт в фоновом потоке, чтобы основной запрос
админке не блокировать: адрес появляется в кэше и подхватывается следующим прогоном.
"""

import os
import re
import config
import sqlite3
import threading
import time
import requests

DB_PATH = os.path.join("storage", "egrul_cache.db")
SEARCH_URL = "https://egrul.nalog.ru/"
RESULT_URL = "https://egrul.nalog.ru/search-result/{token}"
VYP_URL = "https://egrul.nalog.ru/vyp-download/"
CACHE_TTL = 180 * 24 * 3600

_inflight = set()
_inflight_lock = threading.Lock()


def _db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""CREATE TABLE IF NOT EXISTS organizations (
        inn TEXT PRIMARY KEY,
        name TEXT,
        address TEXT,
        ogrn TEXT,
        updated_at INTEGER
    )""")
    return conn


def _extract_address(pdf_bytes):
    """Адрес юрлица из текста выписки ЕГРЮЛ."""
    try:
        import pymupdf as pdf_lib
    except ImportError:
        import fitz as pdf_lib
    doc = pdf_lib.open(stream=pdf_bytes, filetype="pdf")
    text = "\n".join(p.get_text() for p in doc)
    doc.close()
    m = re.search(r"Адрес\s+(юридического\s+лица|для\s+связи)[^\n]*\n", text)
    if not m:
        return ""
    block = text[m.end():m.end() + 800]
    lines = []
    for line in block.split("\n"):
        ln = line.strip()
        if not ln:
            break
        if re.match(r"^(Сведения|Наименование|ГРН|ОГРН|Дата присвоения|Способ формирования)", ln):
            break
        lines.append(ln)
    return " ".join(lines).strip()


def _find_addr_full(node):
    """Рекурсивно ищет в вложенном JSON открытых данных поле «АдресПолн»."""
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "АдресПолн" and isinstance(v, str) and v.strip():
                return v.strip()
        for v in node.values():
            r = _find_addr_full(v)
            if r:
                return r
    elif isinstance(node, list):
        for v in node:
            r = _find_addr_full(v)
            if r:
                return r
    return ""


def _from_checko_api(inn):
    """API checko.ru: юрлицо (ЕГРЮЛ) или ИП (ЕГРИП) одним запросом.
    Формат ответа — собственный формат Checko: данные в 'data',
    адрес юрлица в data.ЮрАдрес.АдресРФ."""
    key = getattr(config, "CHECKO_API_KEY", "")
    if not key:
        print("[Checko] Ключ CHECKO_API_KEY не задан в config.py.")
        return None
    try:
        r = requests.get("https://api.checko.ru/v2/company",
                         params={"key": key, "inn": inn}, timeout=20)
        if r.status_code != 200:
            print(f"[Checko] HTTP {r.status_code} по ИНН {inn}: {r.text[:150]}")
            return None
        data = (r.json() or {}).get("data") or {}
        name = data.get("НаимПолн") or data.get("НаимСокр") or ""
        ogrn = str(data.get("ОГРН") or "")
        # Юрлицо: ЮрАдрес.АдресРФ. Если пусто — пробуем вложенный
        # «полный» адрес в том же блоке (АдресПолн), затем ИП.
        addr = ((data.get("ЮрАдрес") or {}).get("АдресРФ") or "").strip()
        if not addr:
            addr = _find_addr_full(data.get("ЮрАдрес") or {})
        if not addr:
            addr = ((data.get("АдресИП") or {}).get("АдресРФ") or "").strip()
            if not addr:
                addr = _find_addr_full(data.get("АдресИП") or {})
        if not addr:
            print(f"[Checko] В ответе по ИНН {inn} адреса нет. "
                  f"Ключи data: {list(data.keys())[:20]}")
            return None
        return {"name": name, "address": addr, "ogrn": ogrn}
    except Exception as e:
        print(f"[Checko] Ошибка по ИНН {inn}: {e}")
        return None

def _from_fns(inn):
    """Официальная выписка ФНС: поиск -> выдача -> PDF выписки -> адрес."""
    try:
        s = requests.Session()
        s.headers.update({"User-Agent": "Mozilla/5.0", "Referer": SEARCH_URL})
        try:
            s.get(SEARCH_URL + "index.html", timeout=15)  # куки сессии
        except Exception:
            pass
        r = s.post(SEARCH_URL, data={
            "vyp3CaptchaToken": "", "page": "", "query": inn, "region": "",
            "PreventChromeAutocomplete": "",
        }, timeout=15)
        r.raise_for_status()
        token = r.json().get("t")
        if not token:
            print(f"[ЕГРЮЛ] ФНС: токен не получен по ИНН {inn}.")
            return None
        time.sleep(2)
        r2 = s.get(RESULT_URL.format(token=token), timeout=15)
        r2.raise_for_status()
        rows = r2.json().get("rows") or []
        if not rows:
            return None
        row = rows[0]
        res = {"name": row.get("n") or "", "address": "", "ogrn": str(row.get("o") or "")}
        row_t = row.get("t") or token
        pdf_bytes = b""
        last_info = ""
        for attempt in range(10):
            time.sleep(6)
            try:
                r3 = s.get(VYP_URL + row_t, timeout=60)
                if r3.content[:4] == b"%PDF":
                    pdf_bytes = r3.content
                    break
                last_info = f"HTTP {r3.status_code}, тело: {r3.text[:120]!r}"
            except Exception as e:
                last_info = repr(e)
        if not pdf_bytes:
            print(f"[ЕГРЮЛ] ФНС: выписка по ИНН {inn} не получена. {last_info}")
            return res
        addr = _extract_address(pdf_bytes)
        res["address"] = addr
        return res
    except Exception as e:
        print(f"[ЕГРЮЛ] ФНС: ошибка по ИНН {inn}: {e}")
        return None


def _request(inn):
    res = _from_checko_api(inn)
    if res:
        return res
    return _from_fns(inn)


def _fetch_and_cache(inn):
    result = _request(inn)
    if result and result.get("address"):
        conn = _db()
        conn.execute("INSERT OR REPLACE INTO organizations VALUES (?,?,?,?,?)",
                     (str(inn), result["name"], result["address"], result["ogrn"],
                      int(time.time())))
        conn.commit()
        conn.close()
        print(f"[ЕГРЮЛ] ФОН: адрес по ИНН {inn} сохранён: {result['address']}")
    else:
        print(f"[ЕГРЮЛ] ФОН: адрес по ИНН {inn} получить не удалось — повторим при следующем прогоне.")


def get_by_inn(inn):
    """Неблокирующий вызов: из кэша — мгновенно; нет в кэше — запуск фоновой
    загрузки и None. Адрес появится в кэше и подхватится следующим прогоном."""
    if not inn or not str(inn).isdigit():
        return None
    inn = str(inn)
    conn = _db()
    row = conn.execute("SELECT name, address, ogrn, updated_at FROM organizations WHERE inn=?",
                       (inn,)).fetchone()
    conn.close()
    if row and row[1] and row[3] and time.time() - row[3] < CACHE_TTL:
        return {"name": row[0] or "", "address": row[1] or "", "ogrn": row[2] or ""}
    with _inflight_lock:
        if inn in _inflight:
            return None
        _inflight.add(inn)

    def _worker():
        try:
            _fetch_and_cache(inn)
        finally:
            with _inflight_lock:
                _inflight.discard(inn)

    threading.Thread(target=_worker, daemon=True).start()
    return None
