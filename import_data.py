"""把 Give Me Some Credit 训练集（cs-training.csv）导入本目录的 SQLite 数据库 credit.db。

按 schema.sql 建表 borrowers(id, age, monthly_income)，原文件中的 "NA" 存为 NULL，
与真实的零收入区分开。每次运行先删除旧表再重建，可以重复执行；
结束时打印总行数和月收入缺失行数，供与原文件核对（150000 / 29731）。
"""

import csv
from pathlib import Path
import sqlite3

schema_path = Path(__file__).with_name("schema.sql")
schema_sql = schema_path.read_text(encoding="utf-8")
csv_path = Path(__file__).with_name("cs-training.csv")

database_path = Path(__file__).with_name("credit.db")


if __name__ == "__main__":
    conn_database = sqlite3.connect(database_path)
    conn_database.execute("DROP TABLE IF EXISTS borrowers")
    conn_database.execute(schema_sql)
    # utf-8-sig 会移除文件开头可能存在的 BOM，保留首列表头的空字符串。
    with open(csv_path, encoding="utf-8-sig", newline="") as source:
        rows = csv.DictReader(source)
        for number, row in enumerate(rows, start=1):
            raw_income = row["MonthlyIncome"]
            if raw_income == "NA":
                raw_income = None
            conn_database.execute(
                "INSERT INTO borrowers(id, age, monthly_income) VALUES (?,?,?)",
                # 原 CSV 的借款人编号列没有列名，DictReader 以空字符串为键。
                (row[""],row["age"],raw_income)
            )
        conn_database.commit()
        print("总行数",conn_database.execute("SELECT COUNT(*) FROM borrowers").fetchone()[0])
        print("为空行数",conn_database.execute("SELECT COUNT(*) FROM borrowers WHERE monthly_income IS NULL").fetchone()[0])
    conn_database.close()
