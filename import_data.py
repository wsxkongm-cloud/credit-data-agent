"""M1 数据导入，第 2 步：把信用数据 CSV 导入本目录的 credit.db，表名 borrowers。

整体流程：
  schema.sql（建表语句，已写好）──读取文本──> 本脚本 ──执行──> credit.db 中建出 borrowers 表
  cs-training.csv.xls（原始 CSV）──逐行读取，"NA" 转 None──> 写入 borrowers 的 id、age、monthly_income
  最后在 credit.db 上查询，核对结果与第 1 步从原文件数出的数字一致。

运行方式（两种位置结果应相同）：
  - PyCharm 中直接运行本文件；
  - 在 python学习 目录执行：.venv/bin/python 阶段3_数据分析Agent/import_data.py

验收要求（按 a—e 顺序推进，当前做哪一步以聊天为准）：
  a. 定位并读取与本文件同目录的 schema.sql，打印出的文本与文件内容一致；
     上面两种运行位置都能找到该文件。
  b. 连接本目录的 credit.db，执行读到的建表语句，运行后目录中出现 credit.db。
  c. 导入全部记录：数据库总行数 150000，monthly_income 为 NULL 的行数 29731，
     与第 1 步核对的原文件数字一致；1634 条真实零收入不能被算成缺失。
  d. 连续运行本脚本两次，第二次也能正常结束，总行数仍为 150000。
  e. 写一条按年龄分组计数的查询，打印结果，查看数据。

实现区之前的内容为题面，代码写在实现区。
"""

import csv
from pathlib import Path
import sqlite3

# 实现区
schema_path = Path(__file__).with_name("schema.sql")
print(schema_path)
schema_sql = schema_path.read_text(encoding="utf-8")
print(schema_sql)
csv_path = "/Users/kongming/作业/数据分析与统计建模/第一次作业/cs-training.csv.xls"

database_path = Path(__file__).with_name("credit.db")
conn_database = sqlite3.connect(database_path)
conn_database.execute("DROP TABLE IF EXISTS borrowers")
conn_database.execute(schema_sql)


with open(csv_path, encoding="utf-8-sig", newline="") as source:
    rows = csv.DictReader(source)
    sum_none = 0
    for number, row in enumerate(rows, start=1):
        raw_income = row["MonthlyIncome"]
        # TODO：把缺失标记转成 None
        if raw_income == "NA":
            raw_income = None
            sum_none+=1
        conn_database.execute(
            "INSERT INTO borrowers(id, age, monthly_income) VALUES (?,?,?)",
            (row[""],row["age"],raw_income)
        )
    conn_database.commit()
    print("总行数",conn_database.execute("SELECT COUNT(*) FROM borrowers").fetchone()[0])
    print("为空行数",conn_database.execute("SELECT COUNT(*) FROM borrowers WHERE monthly_income IS NULL").fetchone()[0])
    age_groups = conn_database.execute("SELECT age, COUNT(*) FROM borrowers GROUP BY age ORDER BY age").fetchall()
    for group in age_groups:
        print(group)
    conn_database.close()
    print(number,sum_none)
