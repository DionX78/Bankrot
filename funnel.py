# -*- coding: utf-8 -*-
"""
Сценарий воронки v2: квалификация клиента по закону о банкротстве,
три маршрута (внесудебное / судебное / «рано») и персональные сметы.

Все тексты — в секции TEXTS, редактируются без изменения логики.
Каждое сообщение отправляется отдельно; keyboard=None — без кнопок.
Ответ, который не распознался, уходит в LLM (см. core.py) с последующим
повтором текущего вопроса.
"""

import re

import config

# --------------------------------------------------------------------------
# Клавиатуры
# --------------------------------------------------------------------------

def kb(rows, one_time=False):
    return {
        "one_time": one_time,
        "buttons": [
            [{"action": {"type": "text", "label": label}, "color": color}
             for label, color in row]
            for row in rows
        ],
    }

WELCOME_KB = kb([
    [("Узнать цену банкротства", "primary")],
    [("Задать вопрос юристу", "secondary")],
])

STATUS_KB = kb([
    [("Наёмным работником", "secondary"), ("Самозанятый", "secondary")],
    [("ИП", "secondary"), ("Пенсионер", "secondary")],
    [("Получаю пособие", "secondary"), ("Не работаю", "secondary")],
])

DEBTS_KB = kb([
    [("Кредиты и МФО", "primary"), ("Налоги и штрафы", "secondary")],
    [("ЖКХ", "secondary"), ("Займы у людей", "secondary")],
    [("Всё понемногу", "secondary")],
])

YES_NO_KB = kb([[("Да", "positive"), ("Нет", "secondary")]])

AMOUNT_KB = kb([
    [("До 100 тыс. ₽", "secondary")],
    [("100–500 тыс. ₽", "secondary")],
    [("500 тыс. – 1 млн ₽", "secondary")],
    [("Больше 1 млн ₽", "primary")],
])

PRISTAVY_KB = kb([
    [("Да, производство идёт", "secondary")],
    [("Окончено: «взыскать нечего»", "primary")],
    [("У приставов ничего нет", "secondary"), ("Не знаю", "secondary")],
])

PROPERTY_KB = kb([
    [("Единственное жильё", "secondary"), ("Жильё в ипотеке", "secondary")],
    [("Авто / вторая недвижимость", "secondary")],
    [("Практически ничего", "primary")],
])

INCOME_KB = kb([
    [("Работаю официально", "positive"), ("Неофициально", "secondary")],
    [("Не работаю", "secondary")],
])

MAX_KB = kb([
    [("Да, пользуюсь МАКС", "primary")],
    [("Нет, не пользуюсь", "secondary"), ("Не знаю, что это", "secondary")],
])

RESUME_KB = kb([
    [("Продолжить", "primary")],
    [("Начать сначала", "secondary")],
])

DONE_KB = kb([
    [("Пройти заново", "secondary")],
])

CANCEL_KB = kb([
    [("Начать сначала", "secondary")],
])

# Спящий режим: пока клиент не нажмёт «Банкротство», бот молчит.
SLEEP_KB = kb([
    [("Банкротство", "primary")],
])

SLEEP_PANEL_TEXT = (
    "Здравствуйте! Я помощник {name}. "
    "Если интересует банкротство и списание долгов — нажмите кнопку «Банкротство», "
    "и начнём короткий опрос.\n\n"
    "По другим вопросам можете написать сообщение — {name} ответит вам лично."
)

SLEEP_START_TEXT = (
    "Отлично! За пару минут честно разберём вашу ситуацию: подходит ли вам "
    "банкротство, какой путь дешевле и сколько это будет стоить именно для вашей "
    "ситуации. Без обещаний «спишем всё и за неделю» — только то, что говорит закон."
)

SLEEP_BYE_TEXT = (
    "Хорошо, опрос завершён. Если решитесь — нажмите «Банкротство», и начнём заново. "
    "По другим вопросам пишите — {name} ответит вам лично."
)

CONFIRM_QUIT_TEXT = "Понимаю. Точно хотите завершить опрос?"


def with_quit(keyboard):
    """Добавляет кнопку «Завершить опрос» в конец любой клавиатуры этапа.
    Копия — чтобы не мутировать общие константы."""
    import copy
    kb_copy = copy.deepcopy(keyboard)
    kb_copy["buttons"].append([{"action": {"type": "text", "label": "Завершить опрос"},
                                "color": "negative"}])
    kb_copy["one_time"] = False
    return kb_copy


EMPTY_KB = {"one_time": True, "buttons": []}

# --------------------------------------------------------------------------
# Варианты ответов (значение -> [подпись кнопки, ключевые слова])
# --------------------------------------------------------------------------

STATUS = {
    "hired":     (["наёмным работником"], ["наёмн", "наемн", "работаю", "работа", "сотрудник", "трудоустро", "по найму"]),
    "self":      (["самозанятый"], ["самозанят"]),
    "ip":        (["ИП"], ["ип", "предприниматель", "бизнес"]),
    "pension":   (["пенсионер"], ["пенсион", "на пенсии", "пенсия"]),
    "benefit":   (["получаю пособие"], ["пособие", "пособи", "детские", "детск"]),
    "unemployed": (["не работаю"], ["не работ", "безработ", "нет работы", "домохозяй", "не трудоустро"]),
}

DEBTS = {
    "credits":  (["кредиты и МФО"], ["кредит", "мфо", "займ", "микрозайм", "банк"]),
    "taxes":    (["налоги и штрафы"], ["налог", "штраф", "госдолг", "фнс"]),
    "utilities": (["ЖКХ"], ["жкх", "коммунал", "квартплат", "электроэнерг"]),
    "people":   (["займы у людей"], ["у людей", "физлиц", "расписк", "знаком", "родствен", "друз"]),
    "mixed":    (["всё понемногу"], ["понемногу", "разн", "всё вместе", "все вместе", "много всего"]),
}

PRISTAVY = {
    "ongoing":   (["да, производство идёт"], ["идёт", "идет", "есть пристав", "производство идёт", "открыт", "ведётся", "ведется"]),
    "ended46":   (["окончено: «взыскать нечего»"], ["взыскать нечего", "окончено", "окончен", "нечего взыск", "п 4", "ст 46", "закрыт", "прекращ"]),
    "none":      (["у приставов ничего нет"], ["нет", "ничего нет", "не обращал", "не было", "не открыва"]),
    "unknown":   (["не знаю"], ["не знаю", "не в курсе", "хз"]),
}

PROPERTY = {
    "sole_home":  (["единственное жильё"], ["единствен", "одно жильё", "только жильё", "только квартира", "одна квартира"]),
    "mortgage":   (["жильё в ипотеке"], ["ипотек"]),
    "assets":     (["авто / вторая недвижимость"], ["авто", "машин", "втора", "дача", "участок", "вклад", "гараж", "мотоцикл"]),
    "none":       (["практически ничего"], ["ничего", "нет имуществ", "нет", "пусто"]),
}

INCOME = {
    "official":    (["работаю официально"], ["официально", "трудовая", "белая", "по трудовой"]),
    "unofficial":  (["неофициально"], ["неофициально", "фриланс", "серая", "подработк", "на руки"]),
    "none":        (["не работаю"], ["не работ", "безработ", "нет дохода", "нет работы"]),
}

MAX_HINT = {
    "yes":   (["да, пользуюсь МАКС"], ["да", "есть макс", "пользуюсь"]),
    "no":    (["нет, не пользуюсь"], ["нет", "не пользуюсь", "нету"]),
    "unsure": (["не знаю, что это"], ["не знаю", "что это", "не понял", "не слышал"]),
}

YES_WORDS = ("да", "есть", "ага", "конечно", "yes")
NO_WORDS = ("нет", "нету", "неа", "отсутствует", "не было", "no")

RESTART_WORDS = ("старт", "начать", "start", "меню", "заново", "сначала", "давайте", "привет")

# --------------------------------------------------------------------------
# Тексты сценария
# --------------------------------------------------------------------------

TEXTS = {
    "other_question_q": (
        "Понял вас. Кратко опишите ваш вопрос — я передам его {name}, "
        "и он свяжется с вами лично.\n\n"
        "Если передумаете и захотите пройти анкету по банкротству — просто напишите «старт»."
    ),
    "confirm_quit_q": (
        "Понимаю. Точно хотите завершить опрос?\n\n"
        "Если нажмёте «Нет» — продолжим с того места, где остановились."
    ),
    "want_human_q": (
        "Конечно. Опишите, пожалуйста, ваш вопрос — {name} свяжется с вами лично "
        "в ближайшее время.\n\n"
        "А если захотите пройти анкету по банкротству — просто напишите «старт»."
    ),
    "other_topic_ack": (
        "Спасибо! Записал ваш вопрос. {name} свяжется с вами лично в ближайшее время. "
        "Если понадобится что-то ещё — напишите «старт» 🙂"
    ),
    "resume_q": (
        "С возвращением! Вы отвечали на вопросы анкеты некоторое время назад. "
        "Могли поменяться обстоятельства. Продолжим с того же места или начнём заново?"
    ),
    "welcome": (
        "Здравствуйте! 👋 Я помощник {name} и я помогу Вам за пару минут честно "
        "разобрать Вашу ситуацию: подходит ли Вам банкротство, какой путь дешевле "
        "и сколько это будет стоить именно для Вашей ситуации. Без обещаний "
        "«спишем всё и за неделю» — только то, что говорит закон.\n\n"
        "С чего начнем?"
    ),

    "status_q": (
        "Первый вопрос — и он важнее, чем кажется. Кем вы работаете сейчас? "
        "От этого зависят и доступные процедуры, и льготы."
    ),

    "status_wow_pension": (
        "Понял. И сразу хорошая новость: для пенсионеров есть льгота по внесудебному "
        "банкротству — достаточно, чтобы исполнительный документ не исполнялся больше "
        "года, ждать окончания производства у приставов не обязательно."
    ),
    "status_wow_benefit": (
        "Понял. И сразу хорошая новость: для получателей ежемесячного пособия есть льгота "
        "по внесудебному банкротству — достаточно, чтобы исполнительный документ не "
        "исполнялся больше года."
    ),
    "status_wow_ip": (
        "Понял. Небольшой нюанс: действующим ИП внесудебная процедура через МФЦ недоступна — "
        "но судебное банкротство подходит отлично, разберём и его."
    ),
    "status_wow_default": "Принято.",

    "debts_q": (
        "Теперь о долгах. Из чего они состоят в основном? "
        "(Если чего-то несколько — выберите главное или напишите текстом.)"
    ),

    "alimony_q": (
        "И тонкий, но важный вопрос. Есть ли среди долгов алименты или возмещение вреда "
        "здоровью? Спрашиваю не из любопытства: они входят в общую сумму долга, но по "
        "закону НЕ списываются — лучше знать это заранее, а не после процедуры."
    ),

    "alimony_note": (
        "⚠️ Учитывайте: алименты и возмещение вреда здоровью останутся даже после "
        "списания остальных долгов. Это не повод отказываться — остальные долги всё "
        "равно уйдут, просто честно фиксирую."
    ),

    "amount_q": "Сколько примерно долгов накопилось в сумме?",

    "amount_again": (
        "Не совсем понял цифру 🙈 Выберите кнопку ниже — или напишите сумму текстом, "
        "например «350 тысяч»."
    ),

    "overdue_q": "Есть ли просрочка по платежам больше трёх месяцев?",

    "wow_amount_lt100": (
        "🤯 Уже интересно: если долг от 25 тысяч до 1 млн, есть шанс списать его "
        "БЕСПЛАТНО — через внесудебное банкротство в МФЦ. Без суда, без управляющего. "
        "Проверим, подходите ли вы — это пара минут."
    ),
    "wow_amount_mid": (
        "🤯 Вот сюрприз: при долге до 1 млн списание иногда проходит вообще без суда — "
        "через внесудебное банкротство в МФЦ, бесплатно. Подходит не всем, но проверить стоит."
    ),
    "wow_amount_gt1m": (
        "🤯 И вот тут главное: даже с долгом больше миллиона списание — реальность. "
        "Это работает через суд: обычно 6–12 месяцев, и долги списываются по решению суда."
    ),

    "pristavy_q": (
        "Теперь про приставов — не пугайтесь, вопрос простой. Есть ли исполнительное "
        "производство? И если есть, чем закончилось или в какой оно стадии?"
    ),

    "wow_pristavy_ended": (
        "🎉 Это отличная новость, даже неожиданная: «взыскать нечего» — это ключ к "
        "бесплатному внесудебному банкротству. Именно с этого документа люди списывают "
        "долги без суда и без расходов."
    ),
    "wow_pristavy_ongoing": (
        "Это решаемо: производство не помешает процедуре — наоборот, после банкротства "
        "все удержания и блокировки снимаются."
    ),
    "wow_pristavy_none": (
        "Хорошо, что пока без приставов — значит, у нас есть выбор пути, а не один."
    ),

    "property_q": (
        "Дальше про имущество. Что из этого есть, оформленное на вас?"
    ),

    "wow_property": (
        "Спокойно: пугалка «заберут всё» — миф. Единственное жильё (не в ипотеке) и "
        "предметы обычной домашней обстановки по закону в конкурсную массу не попадают. "
        "Остальное решается индивидуально, но «забрали всё и ушли» так не бывает."
    ),

    "income_q": (
        "И о доходах. Как обстоят дела с работой? Это нужно, чтобы честно посчитать, "
        "какая процедура вам выгоднее и потянете ли вы рассрочку."
    ),

    "past_q": (
        "И почти последний вопрос. Обращались ли вы к банкротству за последние 5 лет? "
        "(Речь о любой процедуре — судебной или через МФЦ.)"
    ),

    "deals_q": (
        "И финальный вопрос анкеты. Были ли за последние три года дарения или продажи "
        "имущества близким? Спрашиваю потому, что такие сделки кредиторы иногда "
        "пытаются оспорить — юрист должен знать об этом до суда, а не во время."
    ),

    # --- Сметы ---

    "smeta_extra": (
        "Отличная новость: по вашим ответам вы подходите под внесудебное банкротство "
        "через МФЦ 🎉\n\n"
        "Что это значит:\n"
        "• процедура бесплатная — ни госпошлины, ни управляющего, ни публикаций;\n"
        "• длится ровно 6 месяцев, после чего долги списываются автоматически;\n"
        "• подать можно в любой МФЦ.\n\n"
        "Можете сделать всё сами — честно подскажу, какие документы собрать "
        "(консультация — {consult} ₽).\n\n"
        "А можете поручить мне целиком: проверим соответствие условиям ст. 223.2, "
        "соберём документы, составим полный список кредиторов (это главное место "
        "ошибок — ошибка, и долг не спишется), подадим в МФЦ и доведём до списания.\n"
        "Стоимость: {extra} ₽, консультация за {consult} ₽ зачитывается в счёт.\n\n"
        "Давайте оформим заявку. Я свяжусь лично и всё уточню."
    ),

    "smeta_judicial_1": (
        "📋 Держите вашу персональную смету — без звёздочек и мелкого шрифта.\n\n"
        "Услуги юриста (Денис Анатольевич): {judicial} ₽ фикс.\n"
        "— этапы и контрольные точки фиксируем в договоре;\n"
        "— краткие отчёты о проделанной работе по ходу всего дела;\n"
        "— рассрочка: {pay1} ₽ при заключении договора + {pay2} ₽ при подаче "
        "заявления в суд."
    ),
    "smeta_judicial_2": (
        "Обязательные расходы (оплачиваются не мне, а по закону):\n"
        "— депозит финансовому управляющему: 25 000 ₽;\n"
        "— публикации: примерно 16 000–17 000 ₽;\n"
        "— почтовые расходы: около 1 500 ₽.\n"
        "Госпошлина: 0 ₽ — за подачу заявления о собственном банкротстве она "
        "не взимается.\n\n"
        "Итого «под ключ»: примерно {total} ₽.\n"
        "Для сравнения: юридическое сопровождение на рынке стоит 90 000–150 000 ₽ и "
        "выше, и обязательные расходы у всех те же — разница в том, что у нас цена, "
        "этапы и отчёты зафиксированы договором, а не «заплатили и ждём».\n\n"
        "Срок: обычно 6–12 месяцев.\n\n"
        "Давайте оформим заявку. Я свяжусь лично, разберём детали — это бесплатно."
    ),

    "smeta_consult": (
        "Ваш случай — особый, и скажу честно: после банкротства повторная подача "
        "возможна не раньше чем через 5 лет, а кредиторская инициатива в этот срок "
        "опасна — долги могут не списаться. Поэтому давать поспешные советы в чате "
        "я не буду: здесь нужен личный разбор.\n\n"
        "Давайте оформим заявку. Я свяжусь лично и разберём ваши варианты — это бесплатно."
    ),

    "smeta_early": (
        "Скажу честно: пока на банкротство вы не тянете — и это хорошая новость.\n\n"
        "Долг небольшой, просрочки и приставов нет. Списывать пока нечего, и тратить "
        "на это деньги не нужно.\n\n"
        "Что имеет смысл сделать сейчас:\n"
        "1. Не наращивать новые долги: кредиты, МФО — под замок.\n"
        "2. Если появится просрочка — не прятаться от банков: всё фиксируйте письменно.\n"
        "3. Если долги начнут расти или придут приставы — возвращайтесь, пересчитаем.\n\n"
        "Сохранить ваш контакт, чтобы я вернулся к этому позже? Или спросите что угодно "
        "— я на связи."
    ),

    "name_q": (
        "Для оформления заявки мне нужно ваше имя. Как к вам обращаться?"
    ),

    "name_again": "Напишите имя (или имя и фамилию) — так юрист поймёт, к кому обращаться 🙂",

    "phone_q": (
        "Итак, теперь телефон — куда мне отправить бесплатный разбор вашей ситуации? "
        "Формат: +7 900 000-00-00"
    ),

    "phone_again": (
        "Хм, это не похоже на телефон 🙈 Напишите номер в формате +7 900 000-00-00 — "
        "11 цифр, начиная с 7 или 8."
    ),

    "max_q": (
        "И последнее: пользуетесь ли вы мессенджером МАКС? Там тоже можно держать связь, "
        "если ВК не всегда под рукой."
    ),

    "final": (
        "Готово! 🎉\n\n"
        "Заявка у меня. Свяжусь с вами в течение рабочего дня и уточню детали — всё, "
        "что вы здесь ответили, уже передо мной.\n\n"
        "⚠️ Важно: информация в боте — справочная, юридической консультацией она не "
        "является. Точные условия и перспективы — после личного разбора.\n\n"
        "Если появились вопросы — спрашивайте, я на связи 🙂"
    ),

    "done_hint": (
        "Заявка уже оформлена — скоро свяжусь с вами лично. "
        "Если хотите спросить что-то ещё — пишите, я на связи 🙂"
    ),

    # --- Фолбэк, если LLM недоступна ---
    "fallback_no_llm": (
        "Хороший вопрос — на него лучше отвечу лично, а не шаблоном 🙂 "
        "Давайте продолжим анкету, а в конце я всё подумаю и отвечу в деталях."
    ),
}

def _msg(text, keyboard=None):
    return {"text": text, "keyboard": keyboard}


def _fmt(n):
    """15000 -> '15 000'"""
    return "{:,}".format(n).replace(",", " ")


AMOUNT_LABEL = {
    "lt100": "До 100 тыс. ₽", "100-500": "100–500 тыс. ₽",
    "500k1m": "500 тыс. – 1 млн ₽", "gt1m": "Больше 1 млн ₽",
}
AMOUNT_WOW = {
    "lt100": "wow_amount_lt100", "100-500": "wow_amount_mid",
    "500k1m": "wow_amount_mid", "gt1m": "wow_amount_gt1m",
}
STATUS_LABEL = {
    "hired": "Наёмным работником", "self": "Самозанятый", "ip": "ИП",
    "pension": "Пенсионер", "benefit": "Получаю пособие", "unemployed": "Не работаю",
}
DEBTS_LABEL = {
    "credits": "Кредиты и МФО", "taxes": "Налоги и штрафы", "utilities": "ЖКХ",
    "people": "Займы у людей", "mixed": "Всё понемногу",
}
PRISTAVY_LABEL = {
    "ongoing": "Да, производство идёт", "ended46": "Окончено: «взыскать нечего»",
    "none": "У приставов ничего нет", "unknown": "Не знаю",
}
PROPERTY_LABEL = {
    "sole_home": "Единственное жильё", "mortgage": "Жильё в ипотеке",
    "assets": "Авто / вторая недвижимость", "none": "Практически ничего",
}
INCOME_LABEL = {
    "official": "Работаю официально", "unofficial": "Неофициально", "none": "Не работаю",
}
MAX_LABEL = {
    "yes": "Да, пользуюсь МАКС", "no": "Нет, не пользуюсь", "unsure": "Не знаю, что это",
}

# --------------------------------------------------------------------------
# Логика маршрутов
# --------------------------------------------------------------------------

def decide_route(session):
    k = session.setdefault("keys", {})
    if k.get("past") == "yes":
        return "consult"
    status = k.get("status")
    ok_amount = k.get("amount") in ("lt100", "100-500", "500k1m")
    ok_property = k.get("property") in ("none", "sole_home")
    ok_pristavy = (
        k.get("pristavy") == "ended46"
        or (status in ("pension", "benefit")
            and k.get("pristavy") in ("ended46", "ongoing"))
    )
    ok_status = status != "ip"
    if ok_amount and ok_property and ok_pristavy and ok_status:
        return "extra"
    if k.get("amount") == "lt100" and k.get("overdue") == "no" \
            and k.get("pristavy") in ("none", "unknown"):
        return "early"
    return "judicial"


def build_smeta(session, route):
    lead = session["lead"]
    if route == "extra":
        text = TEXTS["smeta_extra"].format(
            consult=_fmt(config.PRICE_CONSULT), extra=_fmt(config.PRICE_EXTRAJUDICIAL))
        if lead.get("alimony") == "Да":
            text += "\n\n" + TEXTS["alimony_note"]
        return [_msg(text)]
    if route == "judicial":
        total = config.PRICE_JUDICIAL + config.COURT_MANDATORY
        msgs = [
            _msg(TEXTS["smeta_judicial_1"].format(
                judicial=_fmt(config.PRICE_JUDICIAL),
                pay1=_fmt(config.JUDICIAL_PAYMENT_1),
                pay2=_fmt(config.JUDICIAL_PAYMENT_2))),
            _msg(TEXTS["smeta_judicial_2"].format(total=_fmt(total))),
        ]
        if lead.get("alimony") == "Да":
            msgs.append(_msg(TEXTS["alimony_note"]))
        return msgs
    if route == "consult":
        return [_msg(TEXTS["smeta_consult"])]
    return [_msg(TEXTS["smeta_early"])]

# --------------------------------------------------------------------------
# Клавиатуры и состояния
# --------------------------------------------------------------------------

KEYBOARDS = {
    "ask_resume": RESUME_KB,
    "ask_status": WELCOME_KB,
    "confirm_restart": YES_NO_KB,
    "confirm_quit": YES_NO_KB,
    "status": STATUS_KB, "debts": DEBTS_KB, "alimony": YES_NO_KB,
    "amount": AMOUNT_KB, "overdue": YES_NO_KB, "pristavy": PRISTAVY_KB,
    "property": PROPERTY_KB, "income": INCOME_KB, "past": YES_NO_KB,
    "deals": YES_NO_KB, "max": MAX_KB,
}

STATE_CHOICES = {
    "ask_status": {"start": "Узнать цену банкротства", "ask": "Задать вопрос юристу"},
    "confirm_restart": {"yes": "Да", "no": "Нет"},
    "confirm_quit": {"yes": "Да", "no": "Нет"},
    "status": STATUS_LABEL,
    "debts": DEBTS_LABEL,
    "alimony": {"yes": "Да", "no": "Нет"},
    "amount": AMOUNT_LABEL,
    "overdue": {"yes": "Да", "no": "Нет"},
    "pristavy": PRISTAVY_LABEL,
    "property": PROPERTY_LABEL,
    "income": INCOME_LABEL,
    "past": {"yes": "Да", "no": "Нет"},
    "deals": {"yes": "Да", "no": "Нет"},
    "max": MAX_LABEL,
}

STEP_ORDER = ["status", "debts", "alimony", "amount", "overdue",
              "pristavy", "property", "income", "past", "deals"]


def progress_text(session):
    """Возвращает строку прогресс-бара для текущего шага или пустую строку."""
    state = session.get("state")
    if state not in STEP_ORDER:
        return ""
    total = len(STEP_ORDER)
    idx = STEP_ORDER.index(state) + 1
    pct = round(idx / total * 100)
    left = total - idx
    msg = "📊 Прогресс: %d%% • шаг %d из %d" % (pct, idx, total)
    
    keys = session.get("keys", {})
    # Бесплатное банкротство возможно только при оконченном исполнительном производстве (ст. 46)
    # ИЛИ если это пенсионер/пособие с идущим производством (что проверяется в decide_route).
    # Убираем "none", чтобы не давать ложных надежд.
    if keys.get("amount") in ("lt100", "100-500", "500k1m") and keys.get("pristavy") == "ended46":
        msg += "\n🔥 По вашим ответам видно: есть все шансы на бесплатный вариант списания. Проверим ещё пару деталей!"
    elif idx == 5:
        msg += "\n💪 Половина пройдена, отличный темп!"
    elif left == 1:
        msg += "\n🎯 Ещё один вопрос — и ваша персональная смета готова!"
    elif left == 0:
        msg += "\n🏁 Последний вопрос перед сметой!"
    return msg


def handle_step(session, state, value):
    """Принимает уже распознанное нейросетью значение (ключ) и двигает воронку."""
    
    # ЖЕСТКАЯ ИНИЦИАЛИЗАЦИЯ СЛОВАРЕЙ (даже если они None или удалены)
    if not isinstance(session.get("keys"), dict):
        session["keys"] = {}
    if not isinstance(session.get("lead"), dict):
        session["lead"] = {}
    
    if state == "confirm_quit":
        if value == "yes":
            session.clear()
            session["state"] = "sleep"
            return [_msg(SLEEP_BYE_TEXT.format(name=config.LAWYER_NAME), SLEEP_KB)], None
        prev = session.get("prev_quit_state", "status")
        session["state"] = prev
        return [_msg(TEXTS.get(prev + "_q", TEXTS["status_q"]))], None

    if state == "confirm_restart":
        if value == "yes":
            session.clear()
            session["state"] = "status"  # СРАЗУ переходим к первому вопросу
            return [
                _msg("Отлично, давайте начнем! Я помогу вам разобраться, подходит ли вам банкротство.", None),
                _msg(TEXTS["status_q"], STATUS_KB)
            ], None
        else:
            prev = session.get("prev_state", "status")
            session["state"] = prev
            question = TEXTS.get(prev + "_q", TEXTS["status_q"])
            kb = KEYBOARDS.get(prev, STATUS_KB)
            return [_msg("Хорошо, давайте продолжим с того же места.", None), _msg(question, kb)], None

    if state == "ask_status":
        if value == "ask":
            session["state"] = "collect_topic"
            return [_msg(TEXTS["other_question_q"].format(name=config.LAWYER_NAME), CANCEL_KB)], None
        else:
            session["state"] = "status"
            return [_msg(TEXTS["status_q"], STATUS_KB)], None

    if state == "ask_status":
        if value == "ask":
            session["state"] = "collect_topic"
            return [_msg(TEXTS["other_question_q"].format(name=config.LAWYER_NAME), CANCEL_KB)], None
        else:
            session["state"] = "status"
            return [_msg(TEXTS["status_q"], STATUS_KB)], None
        
    elif state == "status":
        session["keys"]["status"] = value
        session["lead"]["status"] = STATUS_LABEL.get(value, value)
        wow = {"pension": "status_wow_pension", "benefit": "status_wow_benefit", "ip": "status_wow_ip"}.get(value, "status_wow_default")
        msgs = [_msg(TEXTS[wow])] if wow else []
        session["state"] = "debts"
        msgs.append(_msg(TEXTS["debts_q"], DEBTS_KB))
        return msgs, None
        
    elif state == "debts":
        session["keys"]["debts"] = value
        session["lead"]["debts"] = DEBTS_LABEL.get(value, value)
        session["state"] = "alimony"
        return [_msg(TEXTS["alimony_q"], YES_NO_KB)], None
        
    elif state == "alimony":
        session["keys"]["alimony"] = value
        session["lead"]["alimony"] = "Да" if value == "yes" else "Нет"
        session["state"] = "amount"
        return [_msg(TEXTS["amount_q"], AMOUNT_KB)], None
        
    elif state == "amount":
        session["keys"]["amount"] = value
        session["lead"]["debt"] = AMOUNT_LABEL.get(value, value)
        session["state"] = "overdue"
        return [_msg(TEXTS[AMOUNT_WOW.get(value, "wow_amount_mid")]), _msg(TEXTS["overdue_q"], YES_NO_KB)], None

    elif state == "overdue":
        session["keys"]["overdue"] = value
        session["lead"]["overdue"] = "Да" if value == "yes" else "Нет"
        session["state"] = "pristavy"
        return [_msg(TEXTS["pristavy_q"], PRISTAVY_KB)], None

    elif state == "pristavy":
        session["keys"]["pristavy"] = value
        session["lead"]["pristavy"] = PRISTAVY_LABEL.get(value, value)
        wow = {"ended46": "wow_pristavy_ended", "ongoing": "wow_pristavy_ongoing", "none": "wow_pristavy_none"}.get(value)
        msgs = [_msg(TEXTS[wow])] if wow else []
        session["state"] = "property"
        msgs.append(_msg(TEXTS["property_q"], PROPERTY_KB))
        return msgs, None

    elif state == "property":
        session["keys"]["property"] = value
        session["lead"]["property"] = PROPERTY_LABEL.get(value, value)
        session["state"] = "income"
        return [_msg(TEXTS["wow_property"]), _msg(TEXTS["income_q"], INCOME_KB)], None

    elif state == "income":
        session["keys"]["income"] = value
        session["lead"]["income"] = INCOME_LABEL.get(value, value)
        session["state"] = "past"
        return [_msg(TEXTS["past_q"], YES_NO_KB)], None

    elif state == "past":
        session["keys"]["past"] = value
        session["lead"]["past_bankruptcy"] = "Да" if value == "yes" else "Нет"
        if value == "yes":
            session["state"] = "name"
            session["keys"]["route"] = "consult"
            session["lead"]["route"] = "личный разбор"
            return [_msg(TEXTS["smeta_consult"]), _msg(TEXTS["name_q"])], None
        session["state"] = "deals"
        return [_msg(TEXTS["deals_q"], YES_NO_KB)], None

    elif state == "deals":
        session["keys"]["deals"] = value
        session["lead"]["recent_deals"] = "Да" if value == "yes" else "Нет"
        route = decide_route(session)
        session["keys"]["route"] = route
        session["lead"]["route"] = {"extra": "внесудебное (МФЦ)", "judicial": "судебное", "early": "пока рано", "consult": "личный разбор"}[route]
        session["state"] = "name"
        return build_smeta(session, route) + [_msg(TEXTS["name_q"])], None

    elif state == "name":
        session["lead"]["name"] = value[:60]
        if session.get("is_other_question"):
            session["state"] = "phone_other"
        else:
            session["state"] = "phone"
        return [_msg(TEXTS["phone_q"].format(name=value), EMPTY_KB)], None

    elif state == "phone":
        session["lead"]["phone"] = value
        session["state"] = "max"
        return [_msg(TEXTS["max_q"], MAX_KB)], None

    elif state == "phone_other":
        session["lead"]["phone"] = value
        session["state"] = "done"
        return [_msg(TEXTS["other_topic_ack"].format(name=config.LAWYER_NAME), DONE_KB)], dict(session["lead"])

    elif state == "max":
        session["lead"]["max"] = MAX_LABEL.get(value, value)
        session["state"] = "done"
        return [_msg(TEXTS["final"], DONE_KB)], dict(session["lead"])

    return [], None