# -*- coding: utf-8 -*-
"""
Callback API ВКонтакте — опциональный вариант для запуска на сервере.

Запуск:
    venv/bin/uvicorn callback_adapter:app --host 127.0.0.1 --port 8011

См. deploy/: сниппет nginx и unit-файлы systemd.

Как это работает:
1. В настройках сообщества «Работа с API → Callback API» укажите адрес
   https://ваш-домен/vk_bot/callback/ и вписанную туда же CALLBACK_CONFIRM.
2. При включении ВК присылает POST {"type": "confirmation"} — сервер должен
   вернуть строку подтверждения. Дальше шлются события, ВК ждёт ответ «ok».
3. Если в настройках задан секретный ключ, он приходит в заголовке X-Vk-Secret —
   проверяем его, чужие запросы отбрасываем.
"""

import traceback

from fastapi import FastAPI, Request, Response, HTTPException

import config
import vk_adapter

app = FastAPI(title="Bankruptcy VK bot — Callback API")

_vk = None


def get_vk():
    """Лениво создаём сессию ВК, чтобы не падать при старте без токена."""
    global _vk
    if _vk is None:
        _vk = vk_adapter.make_vk()
    return _vk


def check_secret(request: Request):
    expected = (config.CALLBACK_SECRET or "").strip()
    if not expected:
        return  # секрет не настроен — пропускаем (не рекомендуется для продакшена)
    header = (request.headers.get("X-Vk-Secret")
              or request.headers.get("X-VK-Adapter-Secret") or "")
    if header != expected:
        raise HTTPException(status_code=403, detail="bad secret")


@app.post("/callback")
async def callback(request: Request):
    try:
        data = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="invalid json")

    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="invalid payload")

    # Первое включение: подтверждение адреса (заголовок-секрет на этом шаге не проверяем)
    if data.get("type") == "confirmation":
        if not config.CALLBACK_CONFIRM:
            raise HTTPException(status_code=400, detail="CALLBACK_CONFIRM не задан в config.py")
        return Response(content=config.CALLBACK_CONFIRM, media_type="text/plain")

    check_secret(request)

    if data.get("type") == "message_new":
        msg = vk_adapter.extract_message(data)
        if msg:
            try:
                vk_adapter.process_message(get_vk(), msg)
            except Exception:
                traceback.print_exc()
        return Response(content="ok", media_type="text/plain")

    # прочие события (message_reply, message_allow и т.п.) просто подтверждаем
    return Response(content="ok", media_type="text/plain")


@app.get("/")
async def root():
    return Response(content="ok", media_type="text/plain")
