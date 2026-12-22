# -*- coding: utf-8 -*-
"""
doc_chunker.py — нарезка документа на чанки и сборка извлечённых записей.

Абсолютно универсален: не знает, что за документ. Работает с постраничным
текстом из doc_reader.ParsedDocument. Подходит и для кредитных отчётов,
и для справок о задолженности, и для описи имущества — для всего.
"""

import logging
import re
from dataclasses import dataclass
from typing import Callable, Dict, List, Tuple

log = logging.getLogger("doc_chunker")

CHUNK_MAX_CHARS = 30_000   # целевой размер чанка (страницы не рвём)
HEADER_MAX_CHARS = 2_000   # сколько символов «шапки» документа передавать в каждый чанк


@dataclass
class Chunk:
    index: int   # с 1
    total: int
    text: str


def split_by_pages(pages: List[Tuple[int, str]], max_chars: int = CHUNK_MAX_CHARS) -> List[Chunk]:
    """Режет документ на чанки строго по границам страниц — записи не рвутся посередине."""
    chunks: List[List[str]] = []
    buf: List[str] = []
    size = 0
    for _, text in pages:
        t = (text or "").strip()
        if not t:
            continue
        if buf and size + len(t) > max_chars:
            chunks.append(buf)
            buf, size = [], 0
        buf.append(t)
        size += len(t) + 1
    if buf:
        chunks.append(buf)
    total = len(chunks)
    return [Chunk(index=i + 1, total=total, text="\n\n".join(c)) for i, c in enumerate(chunks)]


def build_doc_header(pages: List[Tuple[int, str]], max_chars: int = HEADER_MAX_CHARS) -> str:
    """Шапка документа: начало первой непустой страницы. Даёт модели понимание,
    что за документ перед ней, в каждом чанке (справка ЖКХ, опись, КИ — неважно)."""
    for _, t in pages:
        t = (t or "").strip()
        if t:
            return t[:max_chars]
    return ""


CHUNK_RULES = """\
ВАЖНО: тебе передан фрагмент №{i} из {n} одного и того же документа, разбитого на части.
1. Извлекай ТОЛЬКО записи, которые полностью видны в этом фрагменте.
2. Ничего не додумывай и не переноси из общих знаний: нет данных в фрагменте — нет записи.
3. Если в фрагменте нет ни одной подходящей записи — верни пустой список, это нормальный ответ.
4. Таблицы в тексте представлены построчно. Восстанавливай структуру записи по строкам, а не по визуальной сетке."""


def build_user_message(header: str, chunk: Chunk, block_prompt: str) -> str:
    """Собирает сообщение для LLM: шапка документа + правила чанка + блочный промпт + текст."""
    parts = []
    if header:
        parts.append("НАЧАЛО ДОКУМЕНТА (шапка, только для контекста):\n" + header)
    parts.append(CHUNK_RULES.format(i=chunk.index, n=chunk.total))
    parts.append(block_prompt)
    parts.append("ТЕКСТ ФРАГМЕНТА:\n" + chunk.text)
    return "\n\n".join(parts)


def run_map_reduce(
    pages: List[Tuple[int, str]],
    block_prompts: Dict[str, str],
    extract_fn: Callable[[str, str], dict],
    max_chars: int = CHUNK_MAX_CHARS,
) -> Dict[str, dict]:
    """
    Универсальный проход по документу.

    pages         — [(номер, текст)] из doc_reader.ParsedDocument.pages
    block_prompts — {"creditors": "...", "property": "...", ...} — ваши BLOCK_PROMPTS
    extract_fn    — ваша функция вызова LLM: (block, user_message) -> parsed JSON
                    (например {"creditors": [...]}). При ошибке LLM бросает исключение.

    Возвращает {"creditors": {"creditors": [...]}, ...} — блок и объединённые записи.
    """
    chunks = split_by_pages(pages, max_chars)
    if not chunks:
        return {b: {b: []} for b in block_prompts}
    header = build_doc_header(pages)
    per_block: Dict[str, List[dict]] = {b: [] for b in block_prompts}

    total_calls = len(chunks) * len(block_prompts)
    call_no = 0
    for chunk in chunks:
        for block, prompt in block_prompts.items():
            call_no += 1
            log.info("map-reduce: блок %s, фрагмент %s/%s (вызов %s/%s)",
                     block, chunk.index, chunk.total, call_no, total_calls)
            out = extract_fn(block, build_user_message(header, chunk, prompt))
            per_block[block].append(out if isinstance(out, dict) else {})

    all_outputs = []
    for b in block_prompts:
        all_outputs.extend(per_block[b])
    return merge_chunk_results(all_outputs)


# ------------------------------------------------------------------ merge

_NAME_HINTS = ("кредитор", "наименование", "название", "организация", "имя",
               "контрагент", "должник", "плательщик", "получатель", "кем", "кому", "банк",
               "name", "source", "bank", "model", "counterparty")
_ID_HINTS = ("номер", "договор", "счёт", "счет", "реквизит")
_NOISE_RE = re.compile(r"[\"'«»()\[\]—–-]+|\b(ооо|оао|пао|зао|ао|пко|нао)\b", re.IGNORECASE)


def _norm(value) -> str:
    """Нормализация для сравнения: регистр, ё/е, пунктуация, форма организации."""
    s = str(value or "").upper().replace("Ё", "Е")
    s = _NOISE_RE.sub(" ", s)
    return re.sub(r"[^\w]+", " ", s).strip()


def _first_field(rec: dict, hints) -> str:
    for k, v in rec.items():
        if any(h in str(k).lower() for h in hints) and v:
            return str(v)
    return ""


def _ids_of(rec: dict) -> List[str]:
    return sorted({_norm(v) for k, v in rec.items()
                   if any(h in str(k).lower() for h in _ID_HINTS) and v})


def _record_key(rec: dict) -> str:
    """Ключ дедупликации: имя + все найденные номера/счета.
    Два разных договора одного банка НЕ склеятся (разные номера)."""
    return f"{_norm(_first_field(rec, _NAME_HINTS))}#{'|'.join(_ids_of(rec))}"


def _has_conflicts(a: dict, b: dict) -> List[str]:
    conflicts = []
    for k, v in b.items():
        if k.startswith("_"):
            continue
        va = a.get(k)
        if va and v and _norm(va) != _norm(v):
            conflicts.append(k)
    return conflicts


def _absorb(target: dict, extra: dict) -> bool:
    """Дополняет target полями из extra. Возвращает True, если записи объединились."""
    conflicts = _has_conflicts(target, extra)
    if conflicts:
        return False
    for k, v in extra.items():
        if k.startswith("_"):
            continue
        if not target.get(k) and v:
            target[k] = v
    return True


def _merge_records(records: List[dict]) -> List[dict]:
    """Дедупликация и слияние записей одного списка."""
    merged: List[dict] = []
    for rec in records:
        rec = {k: v for k, v in rec.items() if not str(k).startswith("_")}
        key = _record_key(rec)
        for m in merged:
            if m.get("_key") == key:
                if not _absorb(m, rec):
                    # Данные противоречат друг другу — запись нельзя терять,
                    # пусть юрист разберётся (она попадёт в список с пометкой).
                    merged.append({**rec, "_key": key})
                break
        else:
            merged.append({**rec, "_key": key})

    # Второй проход: склейка «переехавших» через границу страниц записей
    # с одинаковым именем, если номера совместимы и данные не противоречат.
    changed = True
    while changed:
        changed = False
        for i in range(len(merged)):
            for j in range(i + 1, len(merged)):
                a, b = merged[i], merged[j]
                na, nb = _norm(_first_field(a, _NAME_HINTS)), _norm(_first_field(b, _NAME_HINTS))
                if not na or na != nb:
                    continue
                ids_a, ids_b = _ids_of(a), _ids_of(b)
                if ids_a and ids_b and ids_a != ids_b:      # два разных договора — не склеиваем
                    continue
                if _absorb(a, b):
                    del merged[j]
                    changed = True
                    break

    for m in merged:
        m.pop("_key", None)
    # Пометка повторяющихся имён (данные разошлись — решение за юристом)
    for m in merged:
        dup = [x for x in merged if x is not m and
               _norm(_first_field(x, _NAME_HINTS)) == _norm(_first_field(m, _NAME_HINTS))]
        if dup:
            m.setdefault("требует_проверки", True)
    return merged


def merge_chunk_results(chunk_outputs: List[dict]) -> Dict[str, List[dict]]:
    """Объединяет ответы LLM по всем чанкам. Форма результата повторяет форму
    ответа модели (например {"loans": [...], "taxes": [...]}), слияние
    выполняется независимо для каждого списка. Это сохраняет совместимость
    с фронтендом, который ждёт ключи loans/taxes/real_estate/..."""
    keys = []
    for out in chunk_outputs:
        if isinstance(out, dict):
            for k, v in out.items():
                if isinstance(v, list) and k not in keys:
                    keys.append(k)
    result: Dict[str, List[dict]] = {}
    for k in keys:
        records = [r for out in chunk_outputs if isinstance(out, dict)
                   for r in (out.get(k) or []) if isinstance(r, dict)]
        result[k] = _merge_records(records)
    return result
