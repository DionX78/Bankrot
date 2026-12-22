# -*- coding: utf-8 -*-
import requests
import config

def transcribe(audio_bytes, audio_format="oggopus"):
    """
    Универсальная функция распознавания речи.
    Принимает бинарные данные аудио и возвращает текст.
    
    :param audio_bytes: bytes (сам файл)
    :param audio_format: str, формат аудио. Для ВК обычно "oggopus".
    :return: str (распознанный текст) или None при ошибке.
    """
    if not config.LLM_API_KEY or not getattr(config, "YANDEX_FOLDER_ID", ""):
        print("!!! STT: Не заданы ключи для Yandex")
        return None

    url = "https://stt.api.cloud.yandex.net/speech/v1/stt:recognize"
    params = {
        "folderId": config.YANDEX_FOLDER_ID,
        "lang": "ru-RU",
        "format": audio_format,
        "topic": "general"
    }
    headers = {
        "Authorization": f"Api-Key {config.LLM_API_KEY}"
    }

    try:
        resp = requests.post(url, params=params, headers=headers, data=audio_bytes, timeout=20)
        resp.raise_for_status()
        data = resp.json()
        text = data.get("result", "").strip()
        if text:
            print(f"--- STT RAW: {text}")
            return text
        return None
    except Exception as exc:
        print(f"!!! Ошибка STT: {exc}")
        if 'resp' in locals():
            print(f"!!! Ответ сервера STT: {resp.text}")
        return None