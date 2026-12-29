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
import funnel
import leads
import stt


def log(message):
    print(time.strftime("[%H:%M:%S] ") + message, flush=True)


def make_vk():
    vk_session = VkApi(token=config.GROUP_TOKEN)
    return vk_session.get_api()


def send(vk, peer_id, text, keyboard=None):
    # Пустое сообщение ВК не принимает: если текста нет — отправляем невидимый
    # символ. Клиент не видит текст, но клавиатура меню обновляется.
    message = text.strip() if text else ""
    if not message:
        message = "\u200b"
    # Пересвет клавиатуры: ВК не разворачивает свёрнутую клавиатуру, если
    # пришла такая же. Поэтому при невидимом сообщении с полной клавиатурой
    # сначала отправляем пустую (у клиента клавиатура исчезает), затем саму
    # клавиатуру — она появляется заново, уже развёрнутой.
    if message == "\u200b" and keyboard and keyboard.get("buttons"):
        try:
            vk.messages.send(peer_id=peer_id, message=message[:4000],
                             random_id=random.getrandbits(31),
                             keyboard=json.dumps({"one_time": False, "buttons": []},
                                                 ensure_ascii=False))
            log("Пересвет: пустая клавиатура отправлена")
        except Exception:
            log("Пересвет: пустая клавиатура не ушла, продолжаем")
    payload = {
        "peer_id": peer_id,
        "message": message[:4000],
        "random_id": random.getrandbits(31),
    }
    if keyboard:
        # Делаем копию, чтобы не менять исходную клавиатуру
        kb_copy = json.loads(json.dumps(keyboard))
        if "buttons" not in kb_copy:
            kb_copy["buttons"] = []
        # Невидимую кнопку-разделитель больше не добавляем: клавиатура и так
        # воспринимается как новая после пустой (см. пересвет выше).
        need_hidden = False
            
        # Невидимая кнопка (zero-width space) со случайной длиной, 
        # чтобы ВК думал, что клавиатура каждый раз новая, и всегда её отрисовывал
        if need_hidden:
            # Невидимая кнопка (zero-width space) со случайной длиной —
            # чтобы ВК считал клавиатуру каждый раз новой и всегда её отрисовывал.
            hidden_char = "\u200b" * random.randint(1, 5)
            kb_copy["buttons"].append([{"action": {"type": "text", "label": hidden_char}, "color": "secondary"}])
        
        payload["keyboard"] = json.dumps(kb_copy, ensure_ascii=False)
        log("→ кнопки: %d рядов" % len(kb_copy.get("buttons", [])))
    else:
        # Если кнопок быть не должно — принудительно скрываем их
        payload["keyboard"] = json.dumps({"one_time": True, "buttons": []})
        
    try:
        vk.messages.send(**payload)
    except Exception:
        if message == "\u200b":
            # Страховка: если ВК не принял невидимый символ, пробуем одиночный
            # пробел — текста не видно, а клавиатура всё равно уходит.
            payload["message"] = " "
            vk.messages.send(**payload)
        else:
            raise


# ВК принимает фото в личку только через messages-сервер фото и
# сообщения-серверы документов (паттерн проекта zapis-online, там проверен).
# Wall-серверы (getWallUploadServer) для личных сообщений не подходят —
# вложение не доходит.
VK_IMAGE_MIME_EXT = {"image/jpeg": "jpg", "image/png": "png",
                     "image/gif": "gif", "image/webp": "webp"}


def upload_attachment(vk, file_path, mime=None):
    """Загрузка вложения для лички юристу: фото — photos.getMessagesUploadServer,
    остальное — docs.getMessagesUploadServer(type=doc, peer_id=...).
    Имя файла при POST — ASCII (VK upload.php на не-ASCII имени может
    молча вернуть ответ без поля вложения); красивое имя задаём в save.
    Возвращает строку-вложение («photo…» / «doc…») или None."""
    try:
        with open(file_path, "rb") as f:
            content = f.read()
        if mime == "image/jpg":  # браузеры иногда шлют «image/jpg» без «e»
            mime = "image/jpeg"
        if mime in VK_IMAGE_MIME_EXT:
            try:
                server = vk.photos.getMessagesUploadServer(peer_id=config.ADMIN_ID)
                with requests.post(server["upload_url"],
                                   files={"photo": (f"image.{VK_IMAGE_MIME_EXT[mime]}",
                                                    content, mime)},
                                   timeout=60) as r:
                    try:
                        up = r.json()
                    except Exception:
                        # Пустой/не-JSON ответ ВК (HTTP 429, 405 и т.п.): код и начало
                        # ответа идут в журнал, дальше пробуем загрузку как документ.
                        log("вложение: photo-сервер вернул не-JSON (HTTP %s): %s"
                            % (r.status_code, r.text[:200]))
                        up = None
                if up:
                    if up.get("error"):
                        log("вложение: фото не принято ВК (error): %s" % str(up["error"])[:300])
                    elif not up.get("photo"):
                        log("вложение: фото не принято ВК (photo пусто): %s" % str(up)[:300])
                    else:
                        item = vk.photos.saveMessagesPhoto(photo=up["photo"],
                                                           server=up.get("server"),
                                                           hash=up.get("hash"))[0]
                        att = f"photo{item['owner_id']}_{item['id']}_{item.get('access_key') or ''}"
                        log("вложение: загружено %s" % att)
                        return att
                # фото-путь не сработал — ниже попробуем загрузить как документ.
            except Exception as exc:
                log("вложение: фото-путь не удался (%s) — пробую как документ" % repr(exc))

        fname = os.path.basename(file_path)
        ext = os.path.splitext(fname)[1]
        safe = ("file" + ext) if (ext and ext.isascii()) else "file"
        server = vk.docs.getMessagesUploadServer(type="doc", peer_id=config.ADMIN_ID)
        with requests.post(server["upload_url"],
                           files={"file": (safe, content, "application/octet-stream")},
                           timeout=60) as r:
            try:
                up = r.json()
            except Exception:
                log("вложение: doc-сервер вернул не-JSON (HTTP %s): %s"
                    % (r.status_code, r.text[:200]))
                return None
        if not up.get("file"):
            log("вложение: ВК не вернул file в ответе загрузки: %s" % str(up)[:300])
            return None
        saved = vk.docs.save(file=up["file"], title=fname)
        doc = (saved or {}).get("doc") or (saved or [{}])[0]
        att = f"doc{doc['owner_id']}_{doc['id']}"
        log("вложение: загружено %s" % att)
        return att
    except Exception as exc:
        log("вложение: загрузка не удалась: %s" % repr(exc))
        return None


def notify_admin_text(vk, text, file_path=None, mime=None):
    """Универсальная отправка юристу в ВК из любого процесса (бот, веб-админка):
    лиды, обращения из карточки лида и любые другие уведомления.
    file_path — необязательное вложение (фото или документ ВК).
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
            att = upload_attachment(vk, file_path, mime)
            if att:
                payload["attachment"] = att
            else:
                log("вложение: приложить не удалось — уйдёт только текст (причина выше)")
                payload["message"] = (payload["message"][:3500]
                                      + f"\n\n(Файл «{os.path.basename(file_path)}» в ВК приложить не удалось — файл сохранён в папке лида на сервере.)")
        else:
            log("вложение: нет (файл не передан в обращении)")
        vk.messages.send(**payload)
        log("→ юристу отправлено сообщение, вложение: %s" % (payload.get("attachment") or "нет"))
        return True
    except Exception as exc:
        log("Не удалось отправить сообщение юристу: %s" % exc)
        return False


def notify_admin(vk, vk_id, lead):
    """Отправляет лид в личку юристу. Не критично, если не получилось: лид уже в базе."""
    notify_admin_text(vk, leads.format_lead(lead, vk_id))


def is_member(vk, user_id):
    """Состоит ли пользователь в сообществе (проверка перед выдачей гайдов).
    При сбое ВК-API считаем, что не подписан, — гайд не отдаём."""
    try:
        res = vk.groups.isMember(group_id=config.GROUP_ID, user_id=user_id)
        if isinstance(res, dict):
            return bool(res.get("member"))
        return bool(res)
    except Exception as exc:
        log("isMember не сработал (%s) — считаю, что не подписан" % repr(exc))
        return False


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
        # Спящий режим: бот, не активированный кнопкой «Банкротство», молчит —
        # голосовые в спячке не распознаём и не отвечаем «слушаю».
        if core.get_session(from_id).get("state") in (None, "sleep", "done", "ask_status", "collect_topic", "guides", "guide_deny"):
            return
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
        # Вложения без текста (фото, файлы): вне опроса молча показываем
        # inline-меню, чтобы кнопки «Банкротство»/«Получить гайд» были на виду.
        # Внутри опроса не реагируем — вложения к анкете не относятся.
        sess = core.get_session(from_id)
        if sess.get("state") in (None, "sleep", "done", "ask_status",
                                 "collect_topic", "guides", "guide_deny"):
            send(vk, peer_id, "", keyboard=funnel.SLEEP_KB)
        return

    log("Сообщение от пользователя %s: %r" % (from_id, text[:80]))

    session = core.get_session(from_id)
    # sleep_mode=True — ВК: вне опроса бот отвечает базовым меню;
    # check_member — проверка подписки перед выдачей гайдов
    messages, lead = core.respond(session, text, user_id=from_id, sleep_mode=True,
                                  check_member=lambda: is_member(vk, from_id))
    for item in messages:
        send(vk, peer_id, item["text"], item.get("keyboard"))

    if lead:
        if lead.get("route") == "внесудебное (МФЦ)":
            # Предварительная оценка МФЦ: в базу лидов и админку не пишем —
            # процедура бесплатная, до консультации лид не «зрелый».
            # Юристу — только уведомление в личку, дальше контактирует лично.
            log("Оценка МФЦ (в базу не пишем): %s, %s"
                % (lead.get("name"), lead.get("phone")))
            notify_admin_text(vk, leads.format_lead(
                lead, from_id,
                title="🧭 Предварительная оценка: внесудебное банкротство через МФЦ"))
        else:
            lead_id = leads.save_lead(from_id, lead, platform="vk")
            log("Лид: %s, %s, маршрут: %s" % (lead.get("name"), lead.get("phone"), lead.get("route")))
            notify_admin(vk, from_id, lead)
            # Выдаём клиенту magic-link: при повторном опросе save_lead обновит
            # существующий лид, поэтому ссылка всегда ведёт в один и тот же кабинет.
            try:
                raw = leads.create_client_token(lead_id, "vk", str(from_id))
                link = config.SERVICE_URL + "/bankrot_client/?token=" + raw
                send(vk, peer_id,
                     "Ваш личный кабинет: " + link +
                     "\nВход по ссылке — там можно следить за документами и писать юристу. "
                     "Войдите хотя бы раз, после этого доступ сохраняется. "
                     "Ссылка личная: по ней открываются ваши данные — никому её не пересылайте.")
            except Exception as exc:
                log("Не удалось выдать magic-link: %s" % exc)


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
