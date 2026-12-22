# -*- coding: utf-8 -*-
"""extractors.gateway — универсальный шлюз обработки документов.

Определяет формат документа (через реестр движков base.REGISTRY), выбирает
нужный обработчик; если ни один не распознал — универсальный путь через LLM.
Импорты doc_chunker/llm ленивые, чтобы шлюз можно было использовать без LLM."""

MAX_LLM_CHARS = 50_000
DETECT_THRESHOLD = 0.5


def _detect(pages):
    from . import base
    return base.detect_best(pages)


def engine_name(pages):
    engine, score = _detect(pages)
    if engine and score >= DETECT_THRESHOLD:
        return f"{engine.name} (уверенность {score:.2f})"
    return f"generic (LLM; лучший движок: {engine.name if engine else 'нет'}, {score:.2f})"


def prefilter(pages, block_type):
    engine, score = _detect(pages)
    if engine and score >= DETECT_THRESHOLD:
        return engine.prefilter(pages, block_type)
    return pages


def extract_block(pages, block_type):
    """LLM-извлечение блока: выбор движка, защита бюджета, run_map_reduce.
    Возвращает (данные, truncated)."""
    engine, score = _detect(pages)
    if engine and score >= DETECT_THRESHOLD:
        pages = engine.prefilter(pages, block_type)
        print(f"--- [GATEWAY] Движок: {engine.name} (уверенность {score:.2f})")
    else:
        print("--- [GATEWAY] Формат не распознан, обрабатываю универсально через LLM.")
    total_chars = sum(len(t) for _, t in pages)
    truncated = False
    if total_chars > MAX_LLM_CHARS:
        budget = MAX_LLM_CHARS
        kept = []
        for n, t in pages:
            if budget <= 0:
                break
            kept.append((n, t[:budget]))
            budget -= len(t)
        pages = kept
        truncated = True
        print(f"--- [GATEWAY] Текст {total_chars} симв. превышает лимит {MAX_LLM_CHARS}. "
              f"В нейросеть уйдёт {sum(len(t) for _, t in pages)} симв.")
    import doc_chunker
    import llm
    data = doc_chunker.run_map_reduce(
        pages,
        {block_type: llm.BLOCK_PROMPTS[block_type]},
        llm.extract_chunk,
    )
    return data, truncated


def enrich_creditors(extracted_data, all_pages):
    engine, score = _detect(all_pages)
    if engine and score >= DETECT_THRESHOLD:
        return engine.enrich_creditors(extracted_data, all_pages)
    return extracted_data


def personal_from_pages(pages):
    engine, score = _detect(pages)
    if engine and score >= DETECT_THRESHOLD:
        return engine.personal_from_pages(pages)
    print("--- [GATEWAY] Формат КИ не распознан — персональные данные не извлечены.")
    return {}
