"""把 Give Me Some Credit 训练集（cs-training.csv）导入本目录的 SQLite 数据库 credit.db。

按 schema.sql 建 12 列的 borrowers 表；月收入和供养人数中的 "NA" 存为 NULL，
与真实的 0 区分开。每次运行先删除旧表再重建，可以重复执行；
结束时打印总行数、月收入缺失行数和供养人数缺失行数，供与原文件核对（150000 / 29731 / 3924）。
"""

import csv
from pathlib import Path
import sqlite3

schema_path = Path(__file__).with_name("schema.sql")
schema_sql = schema_path.read_text(encoding="utf-8")
csv_path = Path(__file__).with_name("cs-training.csv")

database_path = Path(__file__).with_name("credit.db")
# CSV 原始列名，顺序与 schema.sql 的列一一对应；第一列是没有列名的借款人编号。
CSV_COLUMNS = [
    "",
    "SeriousDlqin2yrs",
    "RevolvingUtilizationOfUnsecuredLines",
    "age",
    "NumberOfTime30-59DaysPastDueNotWorse",
    "DebtRatio",
    "MonthlyIncome",
    "NumberOfOpenCreditLinesAndLoans",
    "NumberOfTimes90DaysLate",
    "NumberRealEstateLoansOrLines",
    "NumberOfTime60-89DaysPastDueNotWorse",
    "NumberOfDependents",
]

if __name__ == "__main__":
    conn_database = sqlite3.connect(database_path)
    conn_database.execute("DROP TABLE IF EXISTS borrowers")
    conn_database.execute(schema_sql)
    # utf-8-sig 会移除文件开头可能存在的 BOM，保留首列表头的空字符串。
    with open(csv_path, encoding="utf-8-sig", newline="") as source:
        rows_list = []
        rows = csv.DictReader(source)
        for row in rows:
            if row["MonthlyIncome"] == "NA":
                row["MonthlyIncome"] = None
            if row["NumberOfDependents"] == "NA":
                row["NumberOfDependents"] = None
            rows_list.append(tuple(row[i] for i in CSV_COLUMNS))

        conn_database.executemany("INSERT INTO borrowers(id, serious_dlqin_2yrs, revolving_utilization, age, past_due_30_59, debt_ratio, monthly_income, open_credit_lines, past_due_90_plus, real_estate_loans, past_due_60_89, num_dependents) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                                    rows_list)
        conn_database.commit()
        print("总行数",conn_database.execute("SELECT COUNT(*) FROM borrowers").fetchone()[0])
        print("月收入为空行数",conn_database.execute("SELECT COUNT(*) FROM borrowers WHERE monthly_income IS NULL").fetchone()[0])
        print("供养人为空行数",conn_database.execute("SELECT COUNT(*) FROM borrowers WHERE num_dependents IS NULL").fetchone()[0])
    conn_database.close()
