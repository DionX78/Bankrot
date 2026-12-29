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
    """Базовое меню спящего бота: кнопки «Банкротство» и «Получить гайд»."""
    session.clear()
    session["state"] = "sleep"
    _save(user_id, session)
    return [{"text": funnel.SLEEP_PANEL_TEXT.format(name=config.LAWYER_NAME),
             "keyboard": funnel.SLEEP_KB}], None


def _guides(session, user_id):
    """Список бесплатных гайдов со ссылками на скачивание."""
    session.clear()
    session["state"] = "guides"
    _save(user_id, session)
    return [{"text": funnel.GUIDE_LIST_TEXT, "keyboard": funnel.GUIDE_KB}], None


# Короткие «вежливые» реплики в базовом меню — обращение юристу не создаём.
CHATTER_WORDS = ("привет", "здравств", "добрый день", "добрый вечер", "доброе утро",
                 "спасибо", "благодар", "ок", "окей", "пока", "до свидан")


def _is_chatter(low):
    """Приветствия, спасибо и прощания — отвечаем сами, без обращения юристу."""
    return len(low.split()) <= 2 and any(w in low for w in CHATTER_WORDS)


def respond(session, text, user_id=None, sleep_mode=False, check_member=None):
    """Возвращает (messages, lead): сообщения для отправки и лид, если собран.

    check_member — колбэк проверки подписки на сообщество (только ВК):
    возвращает True/False; на сайте None — гайды отдаются без проверки.

    Один бот для ВК и сайта, различается только стартовое состояние:
    sleep_mode=True (ВК) — первый контакт даёт панель с кнопками «Банкротство»
    и «Получить гайд»; sleep_mode=False (сайт) — бот активирован изначально,
    первый контакт сразу запускает опрос. Дальше логика одинаковая: выход из
    опроса — только кнопкой «Завершить опрос» (с подтверждением); сразу после
    завершения опроса бот возвращается в базовое меню (state "sleep"), опрос
    заново — кнопкой «Банкротство» или текстом «Пройти заново».
    Спящие состояния: state нет, "sleep", "done", "guides", "guide_deny",
    а также старые "ask_status"/"collect_topic" (клиенты, начавшие до
    этого обновления)."""
    old_state = session.get("state")
    low = text.strip().lower()

    history = session.setdefault("history", [])
    history.append({"role": "user", "content": text})
    history[:] = history[-10:]

    # 2. БАЗОВОЕ МЕНЮ: вне опроса на любое сообщение отвечает меню
    # («Банкротство», «Получить гайд») — меню не должно пропадать из диалога.
    if old_state in (None, "sleep", "done", "ask_status", "collect_topic", "guides", "guide_deny"):
        if low in ("банкротство", "пройти заново"):
            return _start_survey(session, user_id)
        if low in ("получить гайд", "я подписался"):
            if check_member is None:
                # Сайт: проверка подписки на сообщество ВК технически недоступна —
                # список гайдов отдаём сразу.
                return _guides(session, user_id)
            if check_member():
                return _guides(session, user_id)
            session.clear()
            session["state"] = "guide_deny"
            out = [{"text": funnel.GUIDE_DENY_TEXT.format(group_id=config.GROUP_ID),
                    "keyboard": funnel.GUIDE_DENY_KB}]
            _save(user_id, session)
            return out, None
        if old_state is None:
            if sleep_mode:
                # ВК: панель с кнопкой активации (в т.ч. по кнопке «Начать» сообщества)
                return _sleep_panel(session, user_id)
            # Сайт: бот активирован изначально — сразу опрос
            return _start_survey(session, user_id)
        # «Начать»/«старт» — те же команды, что и кнопка «Банкротство».
        if low in ("start", "начать", "старт"):
            return _start_survey(session, user_id)
        # Управление меню: «Отменить» — обратно в панель, «гайд/памятки» — в список.
        if low in ("отменить",):
            return _sleep_panel(session, user_id)
        if low in ("гайд", "гайды", "памятки"):
            return _guides(session, user_id)

        # Легаси-состояния старых клиентов — мягко возвращаем в меню.
        if old_state in ("ask_status", "collect_topic"):
            return _sleep_panel(session, user_id)

        # Договорённость: сообщения не про банкротство бот НЕ комментирует —
        # человек общается с юристом лично в диалоге сообщества. Но базовое
        # меню должно быть видно всегда: молча обновляем клавиатуру без текста
        # (в ВК отправляется невидимый символ, текст клиент не видит).
        # Исключение — веб-виджет: диалога сообщества у сайта нет, вопрос иначе
        # потеряется без ответа. Его передаём юристу как обращение.
        if not str(user_id).startswith("web_") or _is_chatter(low):
            return [{"text": "", "keyboard": funnel.SLEEP_KB}], None

        lead = dict(session.get("lead") or {})
        lead["route"] = "другой вопрос"
        lead["other_question"] = text[:500]
        session["state"] = "sleep"
        _save(user_id, session)
        return [{"text": funnel.TEXTS["other_q_reply"],
                 "keyboard": funnel.SLEEP_KB}], lead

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
        if st == "confirm_quit":
            need_kb = funnel.YES_NO_KB
        elif st == "sleep":
            need_kb = funnel.SLEEP_KB
        elif st in ("name", "phone"):
            need_kb = funnel.EMPTY_KB
        elif st in funnel.KEYBOARDS:
            need_kb = funnel.KEYBOARDS[st]

        # На каждом этапе опроса доступна кнопка «Завершить опрос»
        if need_kb and (st in funnel.STEP_ORDER or st in ("name", "phone")):
            need_kb = funnel.with_quit(need_kb)

        if need_kb:
            out[-1]["keyboard"] = need_kb

        if out[-1]["text"]:
            history.append({"role": "assistant", "content": out[-1]["text"]})
        history[:] = history[-10:]

    _save(user_id, session)
    return out, lead