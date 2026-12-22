# -*- coding: utf-8 -*-
"""
Yandex Vision OCR — распознавание текста и таблиц из изображений и PDF.
Документация:
- Синхронный: https://yandex.cloud/ru/docs/vision/ocr/api-ref/TextRecognition/recognize
- Асинхронный: https://yandex.cloud/ru/docs/vision/ocr/api-ref/TextRecognitionAsync/recognize
- Получение результата: https://yandex.cloud/ru/docs/vision/ocr/api-ref/TextRecognitionAsync/getRecognition
"""

import base64
import time
import requests
import config

# Для синхронного распознавания используется один хост, для асинхронного — другой
OCR_SYNC_BASE = "https://ocr.api.cloud.yandex.net/ocr/v1"
OCR_ASYNC_BASE = "https://ai.api.cloud.yandex.net/ocr/v1"

def _headers():
    return {
        "Authorization": f"Api-Key {config.LLM_API_KEY}",
        "x-folder-id": config.YANDEX_FOLDER_ID,
        "Content-Type": "application/json"
    }

def recognize_image_sync(file_bytes, mime_type, model="table"):
    """
    Синхронное распознавание для изображений (JPEG/PNG) и одностраничных PDF.
    Возвращает распознанный текст или None.
    """
    content_b64 = base64.b64encode(file_bytes).decode("utf-8")
    payload = {
        "mimeType": mime_type,
        "languageCodes": ["ru"],
        "model": model,
        "content": content_b64
    }
    try:
        resp = requests.post(
            f"{OCR_SYNC_BASE}/recognizeText",
            headers=_headers(),
            json=payload,
            timeout=30
        )
        resp.raise_for_status()
        data = resp.json()
        full_text = data.get("result", {}).get("textAnnotation", {}).get("fullText", "")
        print(f"--- [OCR SYNC] Распознано {len(full_text)} символов.")
        return full_text if full_text.strip() else None
    except Exception as e:
        print(f"!!! [OCR SYNC] Ошибка: {e}")
        if 'resp' in locals():
            print(f"Ответ: {resp.text}")
        return None

def recognize_pdf_async(file_bytes, model="table", timeout_sec=30):
    """
    Асинхронное распознавание для PDF (любое количество страниц).
    Запускает операцию, затем опрашивает getRecognition до готовности или таймаута.
    Возвращает объединённый текст всех страниц или None.
    """
    content_b64 = base64.b64encode(file_bytes).decode("utf-8")
    payload = {
        "mimeType": "application/pdf",
        "languageCodes": ["*"],
        "model": "page",  # Для PDF используем 'page', 'table' может не поддерживаться в async
        "content": content_b64
    }

    # 1. Старт асинхронной операции
    try:
        resp = requests.post(
            "https://ocr.api.cloud.yandex.net/ocr/v1/recognizeTextAsync",
            headers=_headers(),
            json=payload,
            timeout=15
        )
        resp.raise_for_status()
        op_data = resp.json()
        print(f"--- [OCR ASYNC] Ответ на старт: {op_data}")
        operation_id = op_data.get("id")
        if not operation_id:
            print("!!! [OCR ASYNC] Не получен operationId.")
            return None
        print(f"--- [OCR ASYNC] Запущена операция {operation_id}")
    except Exception as e:
        print(f"!!! [OCR ASYNC] Ошибка запуска: {e}")
        if 'resp' in locals():
            print(f"Ответ: {resp.text}")
        return None

    # 2. Polling до готовности или таймаута
    start_time = time.time()
    while time.time() - start_time < timeout_sec:
        time.sleep(2)
        try:
            check_resp = requests.get(
                "https://ocr.api.cloud.yandex.net/ocr/v1/getRecognition",
                headers=_headers(),
                params={"operationId": operation_id},
                timeout=10
            )
            check_resp.raise_for_status()
            # Если сервер вернул не JSON (например, HTML с ошибкой), json() выбросит исключение.
            # Мы перехватываем его и продолжаем попытки, но логируем сырой ответ.
            try:
                result = check_resp.json()
            except Exception as json_err:
                print(f"!!! [OCR ASYNC] Ответ не является JSON. Тело: {check_resp.text[:300]}...")
                continue
            if result.get("done"):
                # Извлекаем текст. В ответе getRecognition поле textAnnotation лежит внутри response.
                response_data = result.get("response", {})
                text_annotation = response_data.get("textAnnotation", {})
                full_text = text_annotation.get("fullText", "")
                # Если страниц несколько, API может вернуть список pages
                pages = response_data.get("pages", [])
                if pages:
                    full_text = "\n\n".join(p.get("textAnnotation", {}).get("fullText", "") for p in pages)
                print(f"--- [OCR ASYNC] Готово. Символов: {len(full_text)}")
                return full_text if full_text.strip() else None
            # Если не done — продолжаем ждать
        except Exception as e:
            print(f"!!! [OCR ASYNC] Ошибка опроса: {e}")
            # Не прерываем цикл, пробуем ещё раз
            continue

    print(f"!!! [OCR ASYNC] Таймаут {timeout_sec} сек. Операция не завершилась.")
    return None