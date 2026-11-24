"""只读 SQL 查询工具：模型写 SQL，工具在 credit.db 上执行，把结果以 JSON 字符串返回。

安全边界：
- 只放行以 SELECT 开头的语句，一次只能执行一条；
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


class ToolError(Exception):
    pass


class Tool:
    def __init__(self,name: str,description: str,parameters: dict):
        self.name = name
        self.description = description
        self.parameters = parameters

    def to_schema(self) -> dict:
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
        sql = arguments["sql"]
        if type(sql) != str:
            raise ToolError("sql 需要字符串")
        if not sql.lower().lstrip().startswith("select"):
            raise ToolError("SQL 执行出错：只允许 SELECT 查询语句")
        database_path_uri = f"{database_path.as_uri()}?mode=ro"
        conn_database = sqlite3.connect(database_path_uri,uri=True)
        try:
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

run_sql_tool: QueryTool = QueryTool("run_sql",
                         "一个数据库表的查询工具，表名是borrowers，共三列，分别是id, age, monthly_income,分别代表借款人编号、年龄、月收入，其中缺失的月收入表示为NULL。工具接收sql命令，返回json格式的查询结果,结果最多返回 50 行，超出时会被截断并在结果中标记 truncated 为 true",
                         {
                             "type": "object",
                             "properties": {
                                 "sql": {
                                     "type": "string",
                                     "description": "sql指令，例如'SELECT COUNT(*) FROM borrowers'",
                                 },
                             },
                             "required": ["sql"],
                         }
                         )
if __name__ == '__main__':
    print(run_sql_tool.run({"sql":"SELECT COUNT(*) FROM borrowers WHERE monthly_income is NULL"}))
    print(run_sql_tool.run({"sql":"SELECT id FROM borrowers WHERE monthly_income = -1"}))
    print(run_sql_tool.run({"sql":"SELECT monthly_income FROM borrowers WHERE id = 7"}))
    print(run_sql_tool.run({"sql":"select avg(monthly_income) from borrowers where monthly_income is not NULL"}))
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

    database_path_uri = f"{database_path.as_uri()}?mode=ro"
    conn_database = sqlite3.connect(database_path_uri, uri=True)
    try:
        print(conn_database.execute("CREATE TABLE test_ro (x INT)"))

    except sqlite3.Error as e:
        print(e)

    finally:
        conn_database.close()

    result = json.loads(run_sql_tool.run({"sql":"SELECT * FROM borrowers LIMIT 50"}))
    print(len(result["rows"]),result["truncated"])
    result = json.loads(run_sql_tool.run({"sql": "SELECT * FROM borrowers LIMIT 51"}))
    print(len(result["rows"]), result["truncated"])
    result = json.loads(run_sql_tool.run({"sql": "SELECT * FROM borrowers"}))
    print(len(result["rows"]), result["truncated"])



