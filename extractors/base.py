# -*- coding: utf-8 -*-
"""extractors.base — контракт обработчика документов и реестр движков."""

class Extractor:
    """Базовый класс движка. Каждый формат документа — свой наследник."""
    name = "base"

    def detect(self, pages):
        """Уверенность, что документ этого формата: число 0..1."""
        return 0.0

    def prefilter(self, pages, block_type):
        """Префильтр страниц перед LLM. По умолчанию — без изменений."""
        return pages

    def enrich_creditors(self, extracted_data, all_pages):
        """Бесплатное дообогащение блока «Кредиторы» (ИНН, основание, адреса)."""
        return extracted_data

    def personal_from_pages(self, pages):
        """Персональные данные из КИ. По умолчанию — пусто."""
        return {}


REGISTRY = []


def register(engine):
    """Регистрация движка. Принимает класс или экземпляр, годится и как декоратор."""
    cls = engine if isinstance(engine, type) else engine.__class__
    if cls not in REGISTRY:
        REGISTRY.append(cls)
    return cls


def detect_best(pages):
    """Возвращает (лучший движок или None, лучшую уверенность 0..1)."""
    best_cls, best_score = None, 0.0
    for cls in REGISTRY:
        try:
            score = float(cls().detect(pages) or 0.0)
        except Exception as e:
            print(f"--- [GATEWAY] detect() у {getattr(cls, 'name', '?')} упал: {e}")
            continue
        if score > best_score:
            best_cls, best_score = cls, score
    return (best_cls(), best_score) if best_cls else (None, 0.0)
