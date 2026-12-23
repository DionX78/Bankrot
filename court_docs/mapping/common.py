# -*- coding: utf-8 -*-
"""Общие хелперы маппинга: доступ к данным лида и базовые форматтеры.

Используются модулями personal / creditors / property и через реэкспорт
в court_docs.mapping доступны всем остальным.
"""

def _first(rec, keys, default=""):
    if not isinstance(rec, dict):
        return default
    for k in keys:
        if k in rec and rec[k] not in (None, "", []):
            return rec[k]
    return default


def _s(v):
    if v in (None, "", []):
        return ""
    if isinstance(v, (int, float)):
        return fmt_money(v)
    return str(v).strip()


def fmt_money(v):
    """Число → '1 234 567,89'. Нечисло возвращаем как есть."""
    if v in (None, ""):
        return ""
    s = str(v).strip().replace(" ", "").replace("\xa0", "").replace("₽", "")
    s = s.replace(",", ".")
    try:
        f = float(s)
    except ValueError:
        return str(v)
    if f == int(f):
        return f"{int(f):,}".replace(",", " ")
    return f"{f:,.2f}".replace(",", " ").replace(".", ",")


def _extracted(lead_data):
    ex = lead_data.get("extracted") if isinstance(lead_data, dict) else None
    return ex if isinstance(ex, dict) else {}


def _block(lead_data, block):
    b = _extracted(lead_data).get(block)
    return b if isinstance(b, dict) else {}


def _list(block, key, *alts):
    for k in (key, *alts):
        v = block.get(k)
        if isinstance(v, list):
            return [r for r in v if isinstance(r, dict)]
    return []
