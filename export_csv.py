# -*- coding: utf-8 -*-
import csv
import sqlite3
import config

def export():
    with sqlite3.connect(config.DB_PATH) as con:
        con.row_factory = sqlite3.Row
        rows = con.execute("SELECT * FROM leads ORDER BY id DESC").fetchall()
        
    if not rows:
        print("База пуста. Нет данных для экспорта.")
        return

    with open("leads_export.csv", "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f, delimiter=";")
        writer.writerow(rows[0].keys())
        for row in rows:
            writer.writerow(list(row))
    print(f"Экспортировано {len(rows)} записей в файл leads_export.csv")

if __name__ == "__main__":
    export()