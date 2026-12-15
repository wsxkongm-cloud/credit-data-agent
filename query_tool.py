"""只读 SQL 查询工具：模型写 SQL，工具在 credit.db 上执行，把结果以 JSON 字符串返回。

安全边界：
- 只放行以 SELECT 开头和 WITH 开头的语句，一次只能执行一条；
- 以 SQLite 只读模式（mode=ro）连接，数据库层面也拒绝写入；
- 最多返回 MAX_ROWS 行，超出时截断并标记 "truncated": true。
SQL 出错或被拒绝时抛出 ToolError，错误说明会回传给模型，供它修正后重试。

直接运行本文件会执行一组本地边界测试，不请求模型。
"""

import sqlite3
from pathlib import Path
import json

database_path = Path(__file__).with_name("credit.db")
MAX_ROWS = 50
schema_validated = False


class ToolError(Exception):
    """可作为工具调用结果回传给模型的错误。"""
    pass


class Tool:
    """定义工具的名称、参数描述和执行接口。"""

    def __init__(self,name: str,description: str,parameters: dict):
        self.name = name
        self.description = description
        self.parameters = parameters

    def to_schema(self) -> dict:
        """生成模型接口所需的函数工具描述。"""
        return {"type":"function",
                "function":{"name":self.name,
                            "description":self.description,
                            "parameters":self.parameters,
                            }
                }


    def run(self, arguments: dict) -> str:
        raise NotImplementedError("具体工具需要实现 run")


class QueryTool(Tool):
    def run(self,arguments: dict) -> str:
        """执行只读查询，以 JSON 返回结果行和截断标记。"""
        sql = arguments["sql"]
        if type(sql) != str:
            raise ToolError("sql 需要字符串")
        if not sql.lower().lstrip().startswith("select") and not sql.lower().lstrip().startswith("with"):
            raise ToolError("SQL 执行出错：只允许 SELECT 查询或者 WITH 开头的语句")
        # mode=ro 让 SQLite 在连接层拒绝写入。
        database_path_uri = f"{database_path.as_uri()}?mode=ro"
        conn_database = sqlite3.connect(database_path_uri,uri=True)
        try:
            # 多取一行，用于区分结果恰好达到上限和需要截断的情况。
            query_result = conn_database.execute(sql).fetchmany(MAX_ROWS + 1)
            if len(query_result) > MAX_ROWS:
                query_result = query_result[:MAX_ROWS]
                return json.dumps({"rows": query_result, "truncated": True})
            else:
                return json.dumps({"rows": query_result, "truncated": False})
        except sqlite3.Error as e:
            raise ToolError(f"SQL 执行出错：{e}")
        finally:
            conn_database.close()


def validate_schema() -> None:
    """首次使用时核对字段名。校验通过后，本进程复用结果。"""
    global schema_validated
    if schema_validated:
        return

    table_name = table_info["name"]
    conn_database = sqlite3.connect(f"{database_path.as_uri()}?mode=ro", uri=True)
    try:
        rows = conn_database.execute(
            "SELECT name FROM pragma_table_info(?)", (table_name,)
        ).fetchall()
    finally:
        conn_database.close()

    if not rows:
        raise ValueError(f"数据库中找不到表 {table_name}")

    db_columns = {row[0] for row in rows}
    dict_columns = set(columns)
    only_in_db = db_columns - dict_columns
    only_in_dict = dict_columns - db_columns
    if only_in_db or only_in_dict:
        raise ValueError(
            f"数据字典与数据库表 {table_name} 的字段不一致\n"
            f"仅数据库存在：{'、'.join(sorted(only_in_db)) or '无'}\n"
            f"仅数据字典存在：{'、'.join(sorted(only_in_dict)) or '无'}"
        )

    schema_validated = True


def format_column(name: str, info: dict) -> str:
    """将一个字段的名称、类型、含义、统计规则和别名拼成工具描述。"""
    rules = "".join(info["rules"])
    aliases = "、".join(info["aliases"])
    return (
        f"{name}（{info['type']}）：{info['description']}。\n"
        f"统计规则：{rules}\n"
        f"别名：{aliases}。"
    )


# 注册工具时生成一次描述，后续每轮请求复用。
dictionary_path = Path(__file__).with_name("data_dictionary.json")
with open(dictionary_path, encoding="utf-8") as file:
    data_dict = json.load(file)

table_info = data_dict["table_info"]
columns = data_dict["columns"]
description_parts = [
    f"SQLite 数据库查询工具。表名 {table_info['name']}，共 {len(columns)} 列。",
    table_info["description"],
]
for column_name, column_info in columns.items():
    description_parts.append(format_column(column_name, column_info))

description_parts.append(
    f"工具接收 SQL，返回 JSON 格式的查询结果。最多返回 {MAX_ROWS} 行，超出时标记 truncated 为 true。"
    "统计量应在 SQL 中计算，避免用截断的结果代表全部数据。"
)
tool_description = "\n".join(description_parts)

run_sql_tool = QueryTool(
    "run_sql",
    tool_description,
    {
        "type": "object",
        "properties": {
            "sql": {
                "type": "string",
                "description": "sql指令，例如'SELECT COUNT(*) FROM borrowers'",
            },
        },
        "required": ["sql"],
    },
)


if __name__ == '__main__':
    # 正常查询
    print(run_sql_tool.run({"sql":"SELECT COUNT(*) FROM borrowers WHERE monthly_income is NULL"}))
    print(run_sql_tool.run({"sql":"SELECT id FROM borrowers WHERE monthly_income = -1"}))
    print(run_sql_tool.run({"sql":"SELECT monthly_income FROM borrowers WHERE id = 7"}))
    print(run_sql_tool.run({"sql":"select avg(monthly_income) from borrowers where monthly_income is not NULL"}))

    # SQL 异常：表名写错、多语句、写操作，应报错
    try:
        print(run_sql_tool.run({"sql":"SELECT COUNT(*) FROM borrower WHERE monthly_income is NULL"}))
    except ToolError as e:
        print(e)

    try:
        print(run_sql_tool.run({"sql":"SELECT 1; SELECT 2"}))
    except ToolError as e:
        print(e)

    try:
        print(run_sql_tool.run({"sql":"DROP TABLE borrowers"}))
    except ToolError as e:
        print(e)

    # 输入边界：前导空格、小写、不查表的 SELECT，应正常返回
    try:
        print(run_sql_tool.run({"sql":"  select COUNT(*) FROM borrowers"}))
    except ToolError as e:
        print(e)

    try:
        print(run_sql_tool.run({"sql":"SELECT COUNT(*) FROM borrowers"}))
    except ToolError as e:
        print(e)

    try:
        print(run_sql_tool.run({"sql":"SELECT 1"}))
    except ToolError as e:
        print(f"已捕获ToolError：{e}")

    # WITH 开头：只读查询放行；写操作通过前缀校验，由只读连接拒绝
    try:
        print(run_sql_tool.run({"sql":"WITH high_income AS (SELECT * FROM borrowers WHERE monthly_income > 10000)SELECT COUNT(*) FROM high_income"}))
    except ToolError as e:
        print(e)

    try:
        print(run_sql_tool.run({"sql":"WITH high_income AS (SELECT * FROM borrowers WHERE monthly_income > 10000)DELETE FROM borrowers WHERE id IN (SELECT id FROM high_income)"}))
    except ToolError as e:
        print(e)
    # 只读连接
    database_path_uri = f"{database_path.as_uri()}?mode=ro"
    conn_database = sqlite3.connect(database_path_uri, uri=True)
    try:
        print(conn_database.execute("CREATE TABLE test_ro (x INT)"))

    except sqlite3.Error as e:
        print(e)

    finally:
        conn_database.close()

    # 截断边界
    result = json.loads(run_sql_tool.run({"sql":"SELECT * FROM borrowers LIMIT 50"}))
    print(len(result["rows"]),result["truncated"])
    result = json.loads(run_sql_tool.run({"sql": "SELECT * FROM borrowers LIMIT 51"}))
    print(len(result["rows"]), result["truncated"])
    result = json.loads(run_sql_tool.run({"sql": "SELECT * FROM borrowers"}))
    print(len(result["rows"]), result["truncated"])



