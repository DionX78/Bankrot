# -*- coding: utf-8 -*-
"""Протокол формирования судебного документа.

Протокол — текстовый файл, который кладётся рядом с каждым сгенерированным
документом и фиксирует: что вошло в форму, что не заполнено, что юристу
стоит проверить перед подачей. Формат — plain text, читается где угодно.

Уровни проблемы:
- error — обязательно исправить до подачи (в текущем виде файл может вызвать
  запрос суда или оставить кредитора без уведомления);
- warn  — стоит обратить внимание и желательно дополнить;
- info  — справочно, проблем нет.

Уровень протокола — худший из уровней: он задаёт цвет строки протокола
в админке (красный / жёлтый / зелёный).

Архитектура: по-строчные проверки хранятся в PROTOCOL_CHECKS — по одной
функции на документ; общие проверки шапки приходят из чек-листа роутера.
Новый документ = новая функция-проверка + строка в словаре: текст протокола,
уровни и файл формируются автоматически.
"""
import datetime
import os

import court_docs.mapping as mapping

_BLOCK_HUMANS = {
    "loans": "Кредиты и займы",
    "taxes": "Налоги и прочие обязательные платежи",
    "real_estate": "Недвижимость",
    "movable_property": "Движимое имущество",
    "accounts": "Счета в банках",
}

MARKS = {"error": "⛔", "warn": "🟡", "ok": "✅"}


def _add(issues, level, text):
    issues.append({"level": level, "text": text})


def _plural(n, one, few, many):
    n = abs(n) % 100
    d = n % 10
    if 11 <= n <= 14:
        return many
    if d == 1:
        return one
    if 2 <= d <= 4:
        return few
    return many


def _yes(v):
    return str(v or "").strip().lower().startswith("да")


def _clean(v):
    return (v or "").strip()


# --- «Список кредиторов и должников гражданина» ------------------------------

def check_creditors(lead_data):
    """По-строчные проверки блока 1. Обязательные графы формы (прил. 1
    к приказу МЭР № 530) и сведения по ст. 213.4 ЗоБ: наименование кредитора,
    место нахождения, основание и размер обязательства."""
    issues = []
    loans = mapping.loans(lead_data)
    taxes = mapping.taxes(lead_data)

    if not loans:
        _add(issues, "info",
             "Кредитов и займов в блоке 1 нет — разделы I формы получат пометку «отсутствуют».")
    else:
        for n, rec in enumerate(loans, 1):
            issues.extend(_check_loan(rec, _BLOCK_HUMANS["loans"], n))
        if not any(mapping.is_ip_record(r) for r in loans):
            _add(issues, "info",
                 "У кредитов и займов в админке нет колонки «Раздел»: все внесены в раздел I "
                 "(личные обязательства). Если есть обязательства по предпринимательской "
                 "деятельности — скажите, добавим колонку и разнос по разделам.")

    if not taxes:
        _add(issues, "info",
             "Обязательных платежей в блоке 1 нет — разделы II формы получат пометку «отсутствуют».")
    else:
        for n, rec in enumerate(taxes, 1):
            issues.extend(_check_tax(rec, _BLOCK_HUMANS["taxes"], n))

    return issues


def _check_loan(rec, block, n):
    issues = []
    name = _clean(mapping.creditor_name(rec))
    who = f"«{name}»" if name else "кредитор без наименования"
    where = f"{block}{mapping.is_ip_record(rec) and ' (ИП)' or ''}, строка {n} — {who}"
    if not name:
        _add(issues, "error", f"{where}: не указано наименование кредитора.")
    if not mapping.creditor_address(rec):
        _add(issues, "error",
             f"{where}: не указан адрес. Адрес кредитора — обязательная графа формы: "
             f"по нему суд направляет уведомления о возбуждении дела.")
    if not mapping.basis(rec):
        _add(issues, "error",
             f"{where}: не указано основание обязательства (договор займа/кредита и его реквизиты).")
    if not mapping.money_debt(rec):
        _add(issues, "error",
             f"{where}: не указан размер задолженности («в т.ч. долг») — сумма обязательна "
             f"по ст. 213.4 Закона о банкротстве.")
    if not mapping.money_total(rec):
        _add(issues, "warn", f"{where}: не указана общая сумма обязательства («сумма всего»).")
    if not mapping.money_sanctions(rec):
        _add(issues, "info", f"{where}: пени/штрафы не указаны — графа формы останется пустой.")
    if not rec.get("overdue_since"):
        _add(issues, "warn",
             f"{where}: не указана дата просрочки — важна для расчёта неустойки и процентов.")
    return issues


def _check_tax(rec, block, n):
    issues = []
    name = _clean(mapping.tax_name(rec))
    who = f"«{name}»" if name else "платёж без наименования"
    where = f"{block} ({mapping.is_tax_ip(rec) and 'ИП' or 'личные'}), строка {n} — {who}"
    if not name:
        _add(issues, "error", f"{where}: не указано наименование налога/платежа.")
    if not mapping.tax_due(rec):
        _add(issues, "error",
             f"{where}: не указана недоимка — сумма обязательна по ст. 213.4 Закона о банкротстве.")
    if not mapping.tax_sanctions(rec):
        _add(issues, "info", f"{where}: пени/штрафы не указаны — графа формы останется пустой.")
    if not rec.get("period"):
        _add(issues, "warn", f"{where}: не указан период задолженности.")
    if not _clean(rec.get("section")):
        _add(issues, "warn",
             f"{where}: раздел («Личные»/«ИП») не выбран — строка внесена в раздел I. "
             f"Если это обязательство по предпринимательской деятельности, выберите «ИП».")
    return issues


# --- «Опись имущества гражданина» --------------------------------------------

def check_property(lead_data):
    """По-строчные проверки блока 2. Обязательные графы формы (прил. 2
    к приказу МЭР № 530): местонахождение имущества, вид собственности,
    суммы. Сноски <3>/<8>/<18> допускают отсутствие стоимости, если документов
    о стоимости нет — поэтому отсутствие стоимости не критично."""
    issues = []
    re_list = mapping.real_estate(lead_data)
    mov = mapping.movable(lead_data)
    accs = mapping.accounts(lead_data)

    if not re_list and not mov and not accs:
        _add(issues, "info",
             "Имущества и счетов в блоке 2 нет — все разделы формы останутся пустым бланком.")
        return issues

    _add(issues, "info",
         f"Внесено в форму: недвижимости {len(re_list)}, транспортных средств {len(mov)}, "
         f"счетов {len(accs)}. Разделы IV (акции, доли участия) и V (ценные бумаги) "
         f"в бланке заполняются вручную — таких данных в блоке 2 нет.")

    for n, rec in enumerate(re_list, 1):
        kind = _clean(mapping.re_kind(rec)) or "объект без вида"
        where = f"{_BLOCK_HUMANS['real_estate']}, строка {n} — {kind}"
        if not mapping.re_location(rec):
            _add(issues, "error",
                 f"{where}: не указано местонахождение (адрес) — обязательная графа формы.")
        if not mapping.re_area(rec):
            _add(issues, "warn", f"{where}: не указана площадь.")
        if not _clean(rec.get("cadastral_value")):
            _add(issues, "warn",
                 f"{where}: не указана стоимость (кадастровая/по документам). Если документов "
                 f"о стоимости нет, можно оставить как есть — это допускает сноска <3> формы.")
        if not _clean(rec.get("ownership")):
            _add(issues, "warn",
                 f"{where}: не указан вид собственности (индивидуальная/долевая/общая).")
        if not _clean(rec.get("only_home")):
            _add(issues, "warn",
                 f"{where}: не заполнен признак «единственное жильё» (да/нет) — важен для "
                 f"исключения объекта из конкурсной массы (ст. 213.28 Закона о банкротстве).")
        if _yes(rec.get("mortgage")) and not _clean(rec.get("pledge")):
            _add(issues, "warn",
                 f"{where}: отмечена ипотека, но залогодержатель и реквизиты не заполнены — "
                 f"в форме будет «залог (залогодержатель не указан)».")

    for n, rec in enumerate(mov, 1):
        kind = _clean(mapping.mov_model(rec)) or "транспортное средство"
        where = f"{_BLOCK_HUMANS['movable_property']}, строка {n} — {kind}"
        if not mapping.mov_vin(rec):
            _add(issues, "warn",
                 f"{where}: не указан идентификационный номер (VIN и т.п.) — сноска <6> "
                 f"формы допускает отсутствие, но по возможности заполните.")
        if not mapping.mov_value(rec):
            _add(issues, "warn", f"{where}: не указана стоимость.")
        if _yes(rec.get("mortgage")) and not _clean(rec.get("pledge")):
            _add(issues, "warn",
                 f"{where}: отмечен залог, но залогодержатель и реквизиты не заполнены.")

    for n, rec in enumerate(accs, 1):
        bank = _clean(mapping.acc_bank(rec)) or "банк без наименования"
        where = f"{_BLOCK_HUMANS['accounts']}, строка {n} — {bank}"
        if not _clean(rec.get("bank")):
            _add(issues, "error", f"{where}: не указан банк/кредитная организация.")
        if not _clean(rec.get("account_number")):
            _add(issues, "error", f"{where}: не указан номер счёта.")
        if not mapping.acc_balance(rec):
            _add(issues, "warn", f"{where}: не указан остаток — графа «Остаток» останется пустой.")

    return issues


# --- реестр проверок: новый документ = новая функция + строка здесь ----------

PROTOCOL_CHECKS = {
    "spisok_kreditorov": check_creditors,
    "opis_imushchestva": check_property,
}


# --- сборка текста -----------------------------------------------------------

def build(doc_type, doc_title, lead_data, base_issues=None, docx_name="", now=None):
    """Собирает текст протокола. Возвращает (text, level), level: error|warn|ok.

    doc_title — человекочитаемое название документа (из generator.DOC_TITLES);
    base_issues — общие issues из чек-листа роутера (шапка, пустые блоки);
    docx_name — имя файла документа, рядом с которым лежит протокол.
    """
    issues = list(base_issues or [])
    check = PROTOCOL_CHECKS.get(doc_type)
    if check:
        issues.extend(check(lead_data))

    errors = [i["text"] for i in issues if i["level"] == "error"]
    warns = [i["text"] for i in issues if i["level"] == "warn"]
    infos = [i["text"] for i in issues if i["level"] == "info"]
    level = "error" if errors else ("warn" if warns else "ok")

    stamp = (now or datetime.datetime.now()).strftime("%d.%m.%Y %H:%M")
    verdict = {
        "error": f"{MARKS['error']} Есть {len(errors)} "
                 f"{_plural(len(errors), 'обязательная проблема', 'обязательные проблемы', 'обязательных проблем')} — "
                 f"файл в текущем виде к подаче не готов. Исправьте данные и сгенерируйте "
                 f"документ заново.",
        "warn": f"{MARKS['warn']} Есть замечания: файл можно подать, но рекомендуется "
                f"дополнить данные.",
        "ok": f"{MARKS['ok']} Существенных проблем нет — данные вошли в форму корректно.",
    }[level]

    lines = [
        "ПРОТОКОЛ ФОРМИРОВАНИЯ ДОКУМЕНТА",
        "=" * 31,
        "",
        f"Документ:     {doc_title}",
        f"Файл:         {docx_name}",
        f"Сформирован:  {stamp}",
        "",
        "ИТОГ",
        f"  {verdict}",
        "",
    ]

    def section(title, items):
        if not items:
            return
        lines.append(title)
        lines.append("-" * len(title))
        for k, t in enumerate(items, 1):
            lines.append(f"{k}. {t}")
            lines.append("")
        lines.append("")

    section(f"{MARKS['error']} КРИТИЧНО — ОБЯЗАТЕЛЬНО ИСПРАВИТЬ ДО ПОДАЧИ", errors)
    section(f"{MARKS['warn']} ОБРАТИТЬ ВНИМАНИЕ — ЖЕЛАТЕЛЬНО ДОПОЛНИТЬ", warns)
    section("СПРАВОЧНО", infos)
    lines.append("Пометки: ⛔ — обязательно исправить (суд проверяет эти данные и запросит "
                 "уточнения); 🟡 — желательно дополнить. Данные берутся из блоков 1 и 2 на "
                 "вкладке «Документы и данные» — исправляйте там и генерируйте файл заново.")
    return "\n".join(lines), level


def protocol_name(docx_path):
    """Имя файла протокола для документа: «Название 6 стр - протокол.txt»."""
    base = os.path.basename(docx_path) if os.sep in docx_path or "/" in docx_path else docx_path
    stem = base.rsplit(".", 1)[0]
    return f"{stem} - протокол.txt"
