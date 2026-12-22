# -*- coding: utf-8 -*-
"""
Точка входа: запускает бот в ВКонтакте.
"""
import sys
import vk_adapter
import nurturing

if __name__ == "__main__":
    nurturing.start_nurturing()  # Запускаем дожим в фоне
    sys.exit(vk_adapter.run())