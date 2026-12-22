# -*- coding: utf-8 -*-
import time
import sqlite3
import json
import threading
import config
import leads
import vk_adapter

def check_inactive_sessions():
    """Проходит по базе и находит тех, кто не закончил опрос."""
    path = config.DB_PATH
    now = time.time()
    delay_seconds = config.NURTURE_DELAY_HOURS * 3600

    try:
        with sqlite3.connect(path) as con:
            con.row_factory = sqlite3.Row
            rows = con.execute("SELECT user_id, data, ts FROM sessions").fetchall()
            
            for row in rows:
                try:
                    session = json.loads(row["data"])
                except:
                    continue
                
                # Пропускаем, если уже писали (флаг nurtured), или опрос завершен (done), или нет сессии
                if session.get("nurtured") or session.get("state") in ("done", None):
                    continue
                
                # Если прошло больше N часов с последнего сообщения
                if now - row["ts"] > delay_seconds:
                    user_id = row["user_id"]
                    
                    # Отправляем сообщение (только для ВК, для веба нужно будет отдельно продумывать)
                    if not str(user_id).startswith("web_"):
                        try:
                            vk = vk_adapter.make_vk()
                            text = f"Здравствуйте! Вы недавно интересовались банкротством. У вас остались вопросы? Могу передать их юристу.\n\n{config.NURTURE_DISCOUNT_TEXT}"
                            vk_adapter.send(vk, user_id, text)
                            print(f"[Нурчуринг] Отправлено сообщение ВК пользователю {user_id}")
                        except Exception as e:
                            print(f"[Нурчуринг] Ошибка отправки ВК: {e}")
                    
                    # Ставим флаг, чтобы не спамить
                    session["nurtured"] = True
                    leads.save_session(user_id, session)
                    
    except Exception as e:
        print(f"[Нурчуринг] Ошибка БД: {e}")

def run_nurturing_loop():
    """Фоновая задача, которая проверяет базу раз в час."""
    while True:
        print("[Нурчуринг] Проверка спящих клиентов...")
        check_inactive_sessions()
        # Спим 1 час (3600 секунд)
        time.sleep(3600)

def start_nurturing():
    """Запускает фоновый поток."""
    thread = threading.Thread(target=run_nurturing_loop, daemon=True)
    thread.start()