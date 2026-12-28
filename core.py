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

def _start_survey(session, user_id):
    """Единая активация опроса: чистая сессия, сразу первый вопрос анкеты."""
    session.clear()
    session["state"] = "status"
    session["keys"] = {}
    session["lead"] = {}
    out = [{"text": funnel.SLEEP_START_TEXT, "keyboard": None},
           {"text": funnel.TEXTS["status_q"],
            "keyboard": funnel.with_quit(funnel.STATUS_KB)}]
    _save(user_id, session)
    return out, None


def _sleep_panel(session, user_id):
    """Панель спящего бота: приветствие + кнопка «Банкротство»."""
    session.clear()
    session["state"] = "sleep"
    _save(user_id, session)
    return [{"text": funnel.SLEEP_PANEL_TEXT.format(name=config.LAWYER_NAME),
             "keyboard": funnel.SLEEP_KB}], None


def respond(session, text, user_id=None, sleep_mode=False):
    """Возвращает (messages, lead): сообщения для отправки и лид, если собран.

    Один бот для ВК и сайта, различается только стартовое состояние:
    sleep_mode=True (ВК) — первый контакт даёт панель с кнопкой «Банкротство»,
    до нажатия бот молчит; sleep_mode=False (сайт) — бот активирован изначально,
    первый контакт сразу запускает опрос. Дальше логика одинаковая: выход из
    опроса — только кнопкой «Завершить опрос» (с подтверждением); после
    завершения опроса бот снова молчит (активация — «Пройти заново»).
    Спящие состояния: state нет, "sleep", "done", а также старые
    "ask_status"/"collect_topic" (клиенты, начавшие до этого обновления)."""
    old_state = session.get("state")
    low = text.strip().lower()

    history = session.setdefault("history", [])
    history.append({"role": "user", "content": text})
    history[:] = history[-10:]

    # 2. СПЯЩИЙ РЕЖИМ: неактивированный бот молчит, активация — кнопкой «Банкротство».
    if old_state in (None, "sleep", "done", "ask_status", "collect_topic"):
        if low in ("банкротство", "пройти заново"):
            return _start_survey(session, user_id)
        if old_state is None and not sleep_mode:
            # Сайт: бот активирован изначально — сразу опрос
            return _start_survey(session, user_id)
        if old_state is None or low in ("start", "начать"):
            if sleep_mode:
                # ВК: панель с кнопкой активации (в т.ч. по кнопке «Начать» сообщества)
                return _sleep_panel(session, user_id)
            return _start_survey(session, user_id)
        # Всё остальное — тишина: с клиентом общается юрист.
        return [], None

    # 4. Идет опрос. Спрашиваем нейросеть.
    current_state = session.get("state")
    question = funnel.TEXTS.get(current_state + "_q", "")
    choices = funnel.STATE_CHOICES.get(current_state, {})
    if current_state in ("name", "phone"):
        choices = {}

    # Кнопка «Завершить опрос» — машинная обработка, без нейросети.
    # Доступна на этапах опроса и ввода имени/телефона.
    if low == "завершить опрос" and (old_state in funnel.STEP_ORDER or old_state in ("name", "phone")):
        session["prev_quit_state"] = old_state
        session["state"] = "confirm_quit"
        _save(user_id, session)
        return [{"text": funnel.CONFIRM_QUIT_TEXT, "keyboard": funnel.YES_NO_KB}], None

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

    out = []
    lead = None
    reply = res.get("reply", "").strip()

    if reply:
        out.append({"text": reply, "keyboard": None})

    if res["action"] == "clarify":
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
        if lead is None and st not in (None, "done", "confirm_quit", "sleep"):
            prog = funnel.progress_text(session)
            if prog:
                out[-1]["text"] = out[-1]["text"] + "\n\n" + prog

        # ЖЕСТКАЯ ПРИВЯЗКА КНОПОК
        need_kb = None
        if st == "done":
            need_kb = funnel.DONE_KB
        elif st == "confirm_quit":
            need_kb = funnel.YES_NO_KB
        elif st == "sleep":
            need_kb = funnel.SLEEP_KB
        elif st == "ask_resume":
            need_kb = funnel.RESUME_KB
        elif st in ("name", "phone"):
            need_kb = funnel.EMPTY_KB
        elif st in funnel.KEYBOARDS:
            need_kb = funnel.KEYBOARDS[st]

        # На каждом этапе опроса доступна кнопка «Завершить опрос»
        if need_kb and (st in funnel.STEP_ORDER or st in ("name", "phone")):
            need_kb = funnel.with_quit(need_kb)

        if need_kb:
            out[-1]["keyboard"] = need_kb

        history.append({"role": "assistant", "content": out[-1]["text"]})
        history[:] = history[-10:]

    _save(user_id, session)
    return out, lead