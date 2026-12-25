# -*- coding: utf-8 -*-
"""
Настройки бота. Заполняйте значения перед первым запуском.

GROUP_ID — номер группы из адреса https://vk.com/club123456 (тут 123456), БЕЗ минуса.
ADMIN_ID — ваш личный VK ID (vk.com/foaf.php), сюда приходят уведомления о лидах.
"""

# --- ВКонтакте ---
GROUP_ID = 113471774
GROUP_TOKEN = "vk1.a.IIuMuvquemee0GZS5iAS6--NsheGWSUF56V_VchwAoOEll6KxhyrZGwK8jgCuABhzG09mJRsTKEqb5v7Kj6MXtjnKlPHlOwCWDHKv-AyWr0quYf6TWN-FIge8PGDx68-XV1007j_xWr4oTGRoM_kgoGNaShAPtYsUtmJP5_nA5MuSHl5kTao3PHCHXThQMADb-9siUJNmuyG_ehlsP_-mw"          # токен сообщества: права «Управление сообществом» + «Сообщения»
ADMIN_ID = 7943152              # ваш личный VK ID
DB_PATH = "leads.db"
SERVICE_URL = "https://boroda-bot.ru"   # адрес сервиса для magic-link клиентов

# --- Оплата консультации (СБП) ---
# Эти данные видит клиент в личном кабинете при оплате. Впиши свои реквизиты.
PAYMENT_SUM_RUB = 1500
PAYMENT_INFO = ("СБП, перевод по номеру телефона: +79950653111\n"
                "Банк получателя: «АЛЬФА-БАНК», получатель: Колокольцев Кирилл Денисович.\n"
                "В комментарии к переводу укажи номер обращения.")

# --- Лицо бота ---
LAWYER_NAME = "Денис Анатольевич"
LAWYER_GENDER = "мужской"  # или "женский" (нужно для согласования слов: "принял" / "приняла")

# --- Цены (₽) ---
PRICE_CONSULT = 1500            # консультация (ВК или мессенджер)
PRICE_EXTRAJUDICIAL = 10000     # внесудебное банкротство через МФЦ «под ключ»
PRICE_JUDICIAL = 60000          # судебное банкротство — гонорар юриста, фикс
JUDICIAL_PAYMENT_1 = 30000      # при заключении договора
JUDICIAL_PAYMENT_2 = 30000      # при подаче заявления в суд
COURT_MANDATORY = 41500         # обязательные расходы: депозит 25 000 + публикации ~16 000 + почта ~1 500
COURT_MANDATORY_NOTE = ("депозит финансовому управляющему — 25 000 ₽; "
                        "публикации — примерно 16 000–17 000 ₽; почта — около 1 500 ₽")

LLM_API_KEY = "AQVN0KUvRcTZ2qAUGq9v2wh0gB54syYaKrkrIaih"  # ваш ключ Yandex AI Studio
LLM_BASE_URL = "https://llm.api.cloud.yandex.net/v1"      # OpenAI-совместимый endpoint Yandex
LLM_MODEL = "yandexgpt"                                   # Для быстрых ответов в чате
LLM_MODEL_BLOCKS = {
    "creditors": "yandexgpt",       # сложные таблицы кредитного отчёта
    "property": "yandexgpt-lite",
    "income": "yandexgpt-lite",
    "deals": "yandexgpt-lite",
}                              # Для чтения документов (временно обычная)
YANDEX_FOLDER_ID = "b1gctjoeplk48saspf7a"   # вставьте ваш Folder ID из консоли

CHECKO_API_KEY = "cQ3NtarIu3AarIqW"

# --- Callback API (только для запуска на сервере; при Long Poll не нужно) ---
CALLBACK_CONFIRM = ""     # строка подтверждения из настроек Callback API (на скрине «79d00014»)
CALLBACK_SECRET = ""      # секретный ключ из настроек Callback API (та же страница)
CALLBACK_PORT = 8011      # внутренний порт для uvicorn; наружу отдаёт nginx

# --- Нурчуринг (дожим клиентов) ---
NURTURE_DELAY_HOURS = 24        # Через сколько часов бездействия писать клиенту
NURTURE_DISCOUNT_TEXT = "Кстати, сейчас для вас действует специальное предложение: скидка 10% на первую консультацию!" 
# Если хочешь два варианта, можно сделать список, но пока для простоты оставим одну строку. В ЛК потом вынесем.
