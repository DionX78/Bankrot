# -*- coding: utf-8 -*-
"""
doc_reader.py — универсальный слой извлечения текста из документов.

Вход:  байты файла + MIME-тип.
Выход: ParsedDocument (постраничный текст + статус + предупреждения).
Ошибки не молчат: каждая несёт готовый человекочитаемый текст.

Логика:
- PDF: постранично пробуем текстовый слой (PyMuPDF).
  * Весь документ с текстом — отдаём как есть (method="text_layer").
  * Весь документ — скан: целиком в асинхронный Vision OCR (model="table"),
    поллинг до OCR_TIMEOUT_SEC.
  * Гибрид: страницы со сканами рендерим в PNG и распознаём синхронно.
- JPG/PNG: синхронный Vision OCR (model="table").
"""

import base64
import json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import requests

try:
    import fitz  # PyMuPDF
except ImportError:  # pragma: no cover
    fitz = None

log = logging.getLogger("doc_reader")

# --- Ключи. Если в вашем config.py они называются иначе — поправьте эти
# --- две строки или задайте переменные окружения YANDEX_VISION_API_KEY / YANDEX_FOLDER_ID.
_API_KEY = ""
_FOLDER_ID = ""
try:
    import config as _cfg
    _API_KEY = getattr(_cfg, "LLM_API_KEY", "")          # единый ключ Yandex AI Studio (Vision и LLM)
    _FOLDER_ID = getattr(_cfg, "YANDEX_FOLDER_ID", "")
except ImportError:
    pass
if not _API_KEY:
    _API_KEY = os.environ.get("YANDEX_VISION_API_KEY", "")
if not _FOLDER_ID:
    _FOLDER_ID = os.environ.get("YANDEX_FOLDER_ID", "")

OCR_SYNC_URL = "https://ai.api.cloud.yandex.net/ocr/v1/recognizeText"
OCR_ASYNC_URL = "https://ai.api.cloud.yandex.net/ocr/v1/recognizeTextAsync"
OCR_POLL_URL = "https://ai.api.cloud.yandex.net/ocr/v1/getRecognition"

OCR_MODEL = "table"
OCR_LANGS = ["ru"]
OCR_TIMEOUT_SEC = 15 * 60     # максимум ожидания асинхронного распознавания
MAX_OCR_PAGES = 10            # максимум страниц за один платный OCR (защита бюджета)
OCR_POLL_INTERVAL_SEC = 10    # период поллинга
OCR_REQUEST_TIMEOUT = 120     # таймаут одного HTTP-запроса к OCR
MIN_TEXT_PER_PAGE = 200       # меньше символов на странице = считаем её сканом


# ------------------------------------------------------------------ ошибки

class DocReaderError(Exception):
    """Базовая ошибка извлечения. message готов для показа пользователю."""


class OcrTimeoutError(DocReaderError):
    def __init__(self, message: Optional[str] = None):
        super().__init__(message or
                         "Файл большой, распознавание не завершилось за отведённое время. "
                         "Попробуйте позже или разбейте документ.")


class OcrApiError(DocReaderError):
    def __init__(self, status_code, message: str, raw: str = ""):
        self.status_code = status_code
        self.raw = raw
        log.error("Vision OCR error: HTTP %s | %s | raw: %s", status_code, message, raw)
        super().__init__(f"Ошибка Vision OCR (HTTP {status_code}): {message}")


class EmptyDocumentError(DocReaderError):
    def __init__(self):
        super().__init__("В документе не найдено ни текста, ни распознаваемого содержимого. Проверьте файл.")


# ------------------------------------------------------------------ структура результата

@dataclass
class ParsedDocument:
    ok: bool = True
    pages: List[Tuple[int, str]] = field(default_factory=list)  # (номер страницы с 1, текст)
    method: str = ""            # text_layer | ocr_async | ocr_sync | hybrid
    is_scanned: bool = False
    warnings: List[str] = field(default_factory=list)
    error: Optional[str] = None

    @property
    def full_text(self) -> str:
        return "\n\n".join(t for _, t in self.pages)


# ------------------------------------------------------------------ публичный вход

def read_document(file_bytes: bytes, mime: str = "") -> ParsedDocument:
    """Единая точка входа для любых поддерживаемых документов."""
    if not file_bytes:
        raise EmptyDocumentError()
    mime = (mime or "").lower()

    if mime == "application/pdf" or (not mime and file_bytes[:4] == b"%PDF"):
        return _read_pdf(file_bytes)

    if mime.startswith("image/") or _looks_like_image(file_bytes):
        mtype = "PNG" if mime in ("image/png", "") else "JPEG"
        text = _recognize_image_sync(file_bytes, mtype)
        if not text.strip():
            raise EmptyDocumentError()
        return ParsedDocument(ok=True, pages=[(1, text)], method="ocr_sync", is_scanned=True)

    raise DocReaderError(f"Неподдерживаемый формат файла: {mime or 'неизвестный'}. "
                         f"Поддерживаются PDF, JPG и PNG.")


def _looks_like_image(data: bytes) -> bool:
    return data[:8] == b"\x89PNG\r\n\x1a\n" or data[:3] == b"\xff\xd8\xff"


# ------------------------------------------------------------------ PDF

def _read_pdf(file_bytes: bytes) -> ParsedDocument:
    if fitz is None:
        raise DocReaderError("Не установлена библиотека PyMuPDF. Выполните: pip install PyMuPDF")
    doc = fitz.open(stream=file_bytes, filetype="pdf")
    try:
        if doc.page_count == 0:
            raise EmptyDocumentError()

        text_pages, scanned_idx = [], []
        for i in range(doc.page_count):
            t = doc[i].get_text("text").strip()
            if len(t) >= MIN_TEXT_PER_PAGE:
                text_pages.append((i + 1, t))
            else:
                scanned_idx.append(i)
        if len(scanned_idx) > MAX_OCR_PAGES:
            raise DocReaderError(
                f"В документе {len(scanned_idx)} страниц без текста (скан). "
                f"Платное распознавание ограничено {MAX_OCR_PAGES} страницами, чтобы не расходовать бюджет. "
                f"Скачайте документ в формате PDF или Word"
                f"(тогда он распознаётся бесплатно).")
        warnings: List[str] = []

        # 1) Весь документ — скан: асинхронный OCR всего файла разом.
        if not text_pages:
            pages = _ocr_pdf_async(file_bytes)
            return ParsedDocument(ok=True, pages=pages, method="ocr_async",
                                  is_scanned=True, warnings=warnings)

        # 2) Текст есть на всех страницах.
        if not scanned_idx:
            return ParsedDocument(ok=True, pages=text_pages, method="text_layer", is_scanned=False)

        # 3) Гибрид: сканированные страницы рендерим в PNG и распознаём по одной.
        for i in scanned_idx:
            pix = doc[i].get_pixmap(dpi=200)
            t = _recognize_image_sync(pix.tobytes("png"), "PNG")
            if t.strip():
                text_pages.append((i + 1, t))
            else:
                warnings.append(f"Страница {i + 1}: не удалось распознать текст, страница оставлена пустой.")
        text_pages.sort(key=lambda p: p[0])
        return ParsedDocument(ok=True, pages=text_pages, method="hybrid",
                              is_scanned=True, warnings=warnings)
    finally:
        doc.close()


def _ocr_pdf_async(file_bytes: bytes) -> List[Tuple[int, str]]:
    """Асинхронный OCR многостраничного PDF: submit -> поллинг getRecognition (JSONL)."""
    if not _API_KEY:
        raise OcrApiError(0, "не настроен API-ключ для Vision OCR (YANDEX_VISION_API_KEY)")
    body = {
        "mimeType": "PDF",
        "languageCodes": OCR_LANGS,
        "model": OCR_MODEL,
        "content": base64.b64encode(file_bytes).decode("ascii"),
    }
    resp = _post(OCR_ASYNC_URL, body)
    operation_id = resp.get("id")
    if not operation_id:
        raise OcrApiError(200, "не получен идентификатор операции распознавания",
                          raw=json.dumps(resp, ensure_ascii=False)[:2000])

    deadline = time.time() + OCR_TIMEOUT_SEC
    while time.time() < deadline:
        time.sleep(OCR_POLL_INTERVAL_SEC)
        try:
            r = requests.get(OCR_POLL_URL, params={"operationId": operation_id},
                             headers=_headers(), timeout=OCR_REQUEST_TIMEOUT)
        except requests.RequestException as e:
            log.warning("getRecognition: сетевая ошибка %s, продолжаем поллинг", e)
            continue
        if r.status_code != 200:
            raise OcrApiError(r.status_code, r.text[:300], raw=r.text[:2000])
        if not r.text.strip():
            continue  # результата ещё нет — ждём дальше
        try:
            return _parse_jsonl_pages(r.text)
        except ValueError as e:
            raise OcrApiError(200, f"не удалось разобрать ответ распознавания: {e}", raw=r.text[:2000])
    raise OcrTimeoutError()


def _parse_jsonl_pages(raw: str) -> List[Tuple[int, str]]:
    """Ответ getRecognition — JSONL: одна строка = одна страница."""
    pages, seq = [], 0
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        obj = json.loads(line)
        if obj.get("error"):
            err = obj["error"]
            raise OcrApiError(err.get("code", 500), err.get("message", "ошибка распознавания"), raw=raw[:2000])
        result = obj.get("result") or {}
        ann = result.get("textAnnotation") or {}
        num = obj.get("page") or obj.get("pageNumber") or result.get("page") or ann.get("page")
        num = int(num) if str(num).isdigit() else seq + 1
        pages.append((num, _annotation_text(ann) or ann.get("fullText", "") or ""))
        seq += 1
    if not pages:
        raise ValueError("пустой ответ")
    return pages


# ------------------------------------------------------------------ OCR: общее

def _recognize_image_sync(content: bytes, mtype: str) -> str:
    if not _API_KEY:
        raise OcrApiError(0, "не настроен API-ключ для Vision OCR (YANDEX_VISION_API_KEY)")
    body = {
        "mimeType": mtype,          # PNG / JPEG
        "languageCodes": OCR_LANGS,
        "model": OCR_MODEL,
        "content": base64.b64encode(content).decode("ascii"),
    }
    resp = _post(OCR_SYNC_URL, body)
    ann = (resp.get("result") or {}).get("textAnnotation") or {}
    return _annotation_text(ann) or ann.get("fullText", "") or ""


def _annotation_text(ann: dict) -> str:
    out = []
    for block in ann.get("blocks") or []:
        for line in block.get("lines") or []:
            t = line.get("text")
            if not t:
                t = " ".join(sp.get("text", "") for sp in line.get("spans") or [])
            if not t:
                t = " ".join(w.get("text", "") for w in line.get("words") or [])
            if t:
                out.append(t)
    return "\n".join(out).strip()


def _headers() -> dict:
    h = {"Content-Type": "application/json", "Authorization": f"Api-Key {_API_KEY}"}
    if _FOLDER_ID:
        h["x-folder-id"] = _FOLDER_ID
    return h


def _post(url: str, body: dict) -> dict:
    try:
        r = requests.post(url, headers=_headers(), json=body, timeout=OCR_REQUEST_TIMEOUT)
    except requests.RequestException as e:
        raise OcrApiError(0, f"не удалось связаться с Vision OCR: {e}")
    if r.status_code != 200:
        try:
            msg = r.json().get("message") or r.text[:300]
        except Exception:
            msg = r.text[:300]
        raise OcrApiError(r.status_code, msg, raw=r.text[:2000])
    try:
        return r.json()
    except ValueError:
        raise OcrApiError(200, "тело ответа не является JSON", raw=r.text[:2000])
