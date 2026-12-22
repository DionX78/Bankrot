# -*- coding: utf-8 -*-
"""Пакет обработчиков документов. Регистрация движков происходит здесь."""
from .base import Extractor, register, detect_best  # noqa: F401
from . import ki_okb  # noqa: F401  (регистрирует движок ki_okb)