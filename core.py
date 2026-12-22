# -*- coding: utf-8 -*-
import time
import config
import funnel
import llm
import leads

sessions = {}

def get_session(user_id):
    if user_id not in sessions:
        loaded = leads.load_session(user_id)
        sessions[user_id] = loaded or {}
    session = sessions[user_id]
    session["ts"] = time.time()
    return session

def _save(user_id, session):
    if user_id is None: return
    session["ts"] = time.time()
    leads.save_session(user_id, session)

def respond(session, text, user_id=None):
    """Возвращает (messages, lead): сообщения для отправки и лид, если собран."""
    old_state = session.get("state")

    # ПЕРВЫЙ КОНТАКТ: нейросеть сама сгенерирует приветствие и предложит опрос
    if not old_state:
        session["state"] = "ask_status"

    history = session.setdefault("history", [])
    history.append({"role": "user", "content": text})
    history[:] = history[-10:]

    # 2. Если опрос уже завершен (done) — начинаем диалог заново
    if old_state == "done":
        session.clear()
        session["state"] = "ask_status"
        old_state = None  # Сбрасываем, чтобы диалог пошел как при первом контакте

    # 3. Если мы собираем свободный вопрос (collect_topic)
    if old_state == "collect_topic":
        res = llm.analyze_topic(session, text)
        out = []
        lead = None
        reply = res.get("reply", "").strip()
        if reply:
            out.append({"text": reply, "keyboard": None})

        if res["action"] == "resume":
            session["state"] = "status"
            out.append({"text": funnel.TEXTS["status_q"], "keyboard": funnel.STATUS_KB})
        elif res["action"] == "clarify":
            if not reply:
                out.append({"text": "Извините, я не совсем понял. Вы хотите задать вопрос или пройти опрос?", "keyboard": None})
            out[-1]["keyboard"] = funnel.CANCEL_KB
        else:
            lead = session.setdefault("lead", {})
            lead["route"] = "другой вопрос"
            lead["other_question"] = res.get("question", text)[:500]
            session["is_other_question"] = True
            
            # Собираем контакты, если их еще нет
            if not lead.get("name"):
                session["state"] = "name"
                out.append({"text": funnel.TEXTS["name_q"], "keyboard": funnel.EMPTY_KB})
            elif not lead.get("phone"):
                session["state"] = "phone_other"
                out.append({"text": funnel.TEXTS["phone_q"].format(name=lead["name"]), "keyboard": funnel.EMPTY_KB})
            else:
                session["state"] = "done"
                if not reply:
                    out.append({"text": funnel.TEXTS["other_topic_ack"].format(name=config.LAWYER_NAME), "keyboard": None})
                out[-1]["keyboard"] = funnel.DONE_KB
        _save(user_id, session)
        return out, lead

    # 4. Идет опрос. Спрашиваем нейросеть.
    current_state = session.get("state")
    question = funnel.TEXTS.get(current_state + "_q", "")
    if current_state == "ask_status":
        question = funnel.TEXTS["welcome"].format(name=config.LAWYER_NAME)
    choices = funnel.STATE_CHOICES.get(current_state, {})
    if current_state in ("name", "phone"):
        choices = {}

    # ПОДСТРАХОВКА: если текст полностью совпадает с текстом кнопки, не дергаем нейросеть
    matched_key = None
    if choices:
        for k, v in choices.items():
            if v.strip().lower() == text.strip().lower():
                matched_key = k
                break

    if matched_key:
        # Искусственно создаем ответ, как будто нейросеть все поняла
        res = {"action": "save", "value": matched_key, "reply": ""}
    else:
        res = llm.analyze(session, text, question, choices, history)

    # ЗАЩИТА ОТ ТУПНЯКА НА ПЕРВОМ ШАГЕ
    # Если это первый шаг, мы запрещаем нейросети сбрасывать диалог. Только начинаем опрос.
    if current_state == "ask_status" and res.get("action") in ("restart", "confirm_restart"):
        res["action"] = "save"
        res["value"] = "start"

    out = []
    lead = None
    reply = res.get("reply", "").strip()

    # Выводим текст от нейросети, только если это НЕ interrupt.
    # При interrupt мы выведем нашу четкую заготовку из funnel.py, чтобы не дублировать смысл.
    if reply and res.get("action") != "interrupt":
        out.append({"text": reply, "keyboard": None})

    if res["action"] == "restart":
            session.clear()
            session["state"] = "status"  # Переводим сразу на первый вопрос
            if not reply:
              out.append({"text": "Хорошо, давайте начнем заново.", "keyboard": None})
            # Сразу задаем первый вопрос, не показывая экран "С чего начнем?"
            out.append({"text": funnel.TEXTS["status_q"], "keyboard": funnel.STATUS_KB})
    elif res["action"] == "interrupt":
        session["state"] = "collect_topic"
        # Переводим в режим сбора вопроса и выдаем понятную инструкцию
        out.append({"text": funnel.TEXTS["other_question_q"].format(name=config.LAWYER_NAME), "keyboard": funnel.CANCEL_KB})
    elif res["action"] == "confirm_restart":
        session["prev_state"] = current_state
        session["state"] = "confirm_restart"
        if not reply:
            # Если нейросеть не написала текст, добавляем свой
            out.append({"text": "Похоже, вы хотите начать диалог заново. Сбросить текущий опрос?", "keyboard": None})
        # Если reply уже есть, он был добавлен выше. Кнопки прикрепятся в самом конце функции.
        
    elif res["action"] == "clarify":
        if not reply:
            out.append({"text": "Пожалуйста, выберите вариант на кнопках.", "keyboard": None})
        out[-1]["keyboard"] = funnel.KEYBOARDS.get(current_state)
    elif res["action"] == "save":
        val = res.get("value", text)
        messages, lead = funnel.handle_step(session, current_state, val)
        for m in messages:
            out.append({"text": m["text"], "keyboard": m.get("keyboard")})

        new_state = session.get("state")
        if new_state and new_state in funnel.KEYBOARDS:
            if not out[-1].get("keyboard"):
                out[-1]["keyboard"] = funnel.KEYBOARDS[new_state]

    if out:
        st = session.get("state")
        
        # ВОЗВРАЩАЕМ ПРОГРЕСС-БАР
        if lead is None and st not in (None, "done", "collect_topic", "ask_status", "ask_resume", "confirm_restart"):
            prog = funnel.progress_text(session)
            if prog:
                out[-1]["text"] = out[-1]["text"] + "\n\n" + prog

        # ЖЕСТКАЯ ПРИВЯЗКА КНОПОК
        need_kb = None
        if st == "done":
            need_kb = funnel.DONE_KB
        elif st == "collect_topic":
            need_kb = funnel.CANCEL_KB
        elif st == "ask_status":
            need_kb = funnel.WELCOME_KB
        elif st == "ask_resume":
            need_kb = funnel.RESUME_KB
        elif st == "confirm_restart":
            need_kb = funnel.YES_NO_KB
        elif st in ("name", "phone"):
            need_kb = funnel.EMPTY_KB
        elif st in funnel.KEYBOARDS:
            need_kb = funnel.KEYBOARDS[st]

        if need_kb:
            out[-1]["keyboard"] = need_kb

        history.append({"role": "assistant", "content": out[-1]["text"]})
        history[:] = history[-10:]

    _save(user_id, session)
    return out, lead