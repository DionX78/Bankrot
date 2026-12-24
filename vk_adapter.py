# -*- coding: utf-8 -*-
"""
Адаптер ВКонтакте: приём сообщений (Long Poll) и отправка ответов.
Знает только о ВК; вся логика диалога — в core.py и funnel.py.
"""

import json
import os
import random
import time
import traceback
import requests

from vk_api import VkApi
from vk_api.bot_longpoll import VkBotLongPoll, VkBotEventType

import config
import core
import leads
import stt


def log(message):
    print(time.strftime("[%H:%M:%S] ") + message, flush=True)


def make_vk():
    vk_session = VkApi(token=config.GROUP_TOKEN)
    return vk_session.get_api()


def send(vk, peer_id, text, keyboard=None):
    payload = {
        "peer_id": peer_id,
        "message": text[:4000],
        "random_id": random.getrandbits(31),
    }
    if keyboard:
        # Делаем копию, чтобы добавить невидимую кнопку-разделитель
        kb_copy = json.loads(json.dumps(keyboard))
        if "buttons" not in kb_copy:
            kb_copy["buttons"] = []
            
        # Невидимая кнопка (zero-width space) со случайной длиной, 
        # чтобы ВК думал, что клавиатура каждый раз новая, и всегда её отрисовывал
        hidden_char = "\u200b" * random.randint(1, 5)
        kb_copy["buttons"].append([{"action": {"type": "text", "label": hidden_char}, "color": "secondary"}])
        
        payload["keyboard"] = json.dumps(kb_copy, ensure_ascii=False)
        log("→ кнопки: %d рядов" % len(kb_copy.get("buttons", [])))
    else:
        # Если кнопок быть не должно — принудительно скрываем их
        payload["keyboard"] = json.dumps({"one_time": True, "buttons": []})
        
    vk.messages.send(**payload)


def upload_doc(vk, file_path):
    """Загружает файл в ВК как документ (подходит для любого формата) и
    возвращает attachment «doc{owner}_{id}». При ошибке — None: текст
    обращения всё равно уйдёт, юрист увидит подсказку в тексте сообщения."""
    try:
        server = vk.docs.getWallUploadServer(group_id=config.GROUP_ID)
        with open(file_path, "rb") as f:
            r = requests.post(server["upload_url"], files={"file": f})
        r.raise_for_status()
        saved = vk.docs.save(file=r.json()["file"], title=os.path.basename(file_path))
        doc = saved["doc"]
        return f"doc{doc['owner_id']}_{doc['id']}"
    except Exception as exc:
        log("Не удалось загрузить документ в ВК: %s" % exc)
        return None


def notify_admin_text(vk, text, file_path=None):
    """Универсальная отправка юристу в ВК из любого процесса (бот, веб-админка):
    лиды, обращения из карточки лида и любые другие уведомления.
    file_path — необязательное вложение (документ ВК).
    Возвращает True при успехе; исключения не бросает — отправка не критична."""
    if not config.ADMIN_ID:
        return False
    try:
        payload = {
            "user_id": config.ADMIN_ID,
            "message": text[:4000],
            "random_id": random.getrandbits(31),
        }
        if file_path:
            att = upload_doc(vk, file_path)
            if att:
                payload["attachment"] = att
            else:
                payload["message"] = (payload["message"][:3500]
                                      + f"\n\n(Файл «{os.path.basename(file_path)}» в ВК приложить не удалось — файл сохранён в папке лида на сервере.)")
        vk.messages.send(**payload)
        return True
    except Exception as exc:
        log("Не удалось отправить сообщение юристу: %s" % exc)
        return False


def notify_admin(vk, vk_id, lead):
    """Отправляет лид в личку юристу. Не критично, если не получилось: лид уже в базе."""
    notify_admin_text(vk, leads.format_lead(lead, vk_id))


def process_message(vk, obj):
    log("process_message: from_id=%r text=%r" % (obj.get("from_id"), obj.get("text")))
    text = (obj.get("text") or "").strip()
    peer_id = obj.get("peer_id")
    from_id = obj.get("from_id")

    if from_id is None or from_id < 0:  # сообщения других ботов игнорируем
        return
    
    # --- ОБРАБОТКА ГОЛОСОВЫХ СООБЩЕНИЙ ---
    attachments = obj.get("attachments", [])
    audio_msg = next((att.get("audio_message") for att in attachments if att.get("type") == "audio_message"), None)
    
    if audio_msg and not text:
        send(vk, peer_id, "🎧 Секунду, слушаю ваше сообщение...")
        link = audio_msg.get("link_ogg") or audio_msg.get("link_mp3")
        if link:
            try:
                # Скачиваем аудиофайл
                audio_resp = requests.get(link, timeout=15)
                audio_resp.raise_for_status()
                # Отправляем в SpeechKit (ВК отдает аудио в формате oggopus)
                recognized_text = stt.transcribe(audio_resp.content, audio_format="oggopus")
                if recognized_text:
                    text = recognized_text
                else:
                    send(vk, peer_id, "Не удалось распознать голосовое сообщение. Пожалуйста, напишите текстом.")
                    return
            except Exception as exc:
                log(f"Ошибка при скачивании/распознавании аудио: {exc}")
                send(vk, peer_id, "Произошла ошибка при обработке голосового сообщения. Напишите, пожалуйста, текстом.")
                return
    # -------------------------------------

    if obj.get("action"):
        # нажатие кнопки «Начать» или вход в диалог — служебное событие без текста:
        # запускаем воронку. Действие с текстом обрабатываем как обычное сообщение.
        if not text:
            text = "start"
    if not text:
        return  # вложения без текста пока не обрабатываем

    log("Сообщение от пользователя %s: %r" % (from_id, text[:80]))

    session = core.get_session(from_id)
    messages, lead = core.respond(session, text, user_id=from_id)
    for item in messages:
        send(vk, peer_id, item["text"], item.get("keyboard"))

    if lead:
        leads.save_lead(from_id, lead)
        log("Новый лид: %s, %s, маршрут: %s" % (lead.get("name"), lead.get("phone"), lead.get("route")))
        notify_admin(vk, from_id, lead)


def extract_message(raw):
    obj = raw.get("object") or {}
    if "message" in obj:  # новая структура API
        obj = obj["message"]
    return obj


def run():
    if not config.GROUP_ID or not config.GROUP_TOKEN:
        print("Заполните GROUP_ID и GROUP_TOKEN в файле config.py")
        return 1

    leads.init_db()
    vk = make_vk()
    longpoll = VkBotLongPoll(VkApi(token=config.GROUP_TOKEN), config.GROUP_ID, wait=5)

    log("Бот запущен. Ctrl+C — остановка.")
    try:
        while True:
            try:
                for event in longpoll.listen():
                    log("LongPoll event: type=%r" % (event.type,))
                    if event.type != VkBotEventType.MESSAGE_NEW:
                        continue
                    try:
                        process_message(vk, extract_message(event.raw))
                    except Exception:
                        log("Ошибка обработки сообщения:")
                        traceback.print_exc()
            except Exception:
                log("Ошибка соединения, переподключаюсь через 5 секунд:")
                traceback.print_exc()
                time.sleep(5)
    except KeyboardInterrupt:
        log("Остановлено.")
