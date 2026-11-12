"""M1 第 3 步：查询工具 QueryTool——按一条 SQL 从 credit.db 取数，把结果变成字符串返回。

整体功能与流程：
  调用方（现在是本文件底部的测试代码，第 4 步换成 Agent 循环）
    ──传入 arguments 字典，例如 {"sql": "SELECT COUNT(*) FROM borrowers"}──> QueryTool.run
    ──连接本目录的 credit.db，执行这条 SQL，取回全部结果行──> 行列表，例如 [(150000,)]
    ──转成 JSON 字符串──> 返回值，例如 "[[150000]]"
  数据来源：import_data.py 生成的 credit.db，表 borrowers(id, age, monthly_income)，
  月收入缺失存为 NULL。本步不请求模型，全部在本地直接调用 run 验证。

为什么工具接收一条 SQL，而不是只回答“缺失多少人”：
  后面的问题各不相同（按年龄分组、平均收入……），每种问题写一个工具写不完；
  让模型写 SQL、工具负责执行，一个工具就能覆盖。代价是模型可能写错，也可能写出
  会改动数据的语句，所以 c、d 两步处理出错和只读。

已有代码与新增部分：
  实现区顶部带入了你在练习07写的 ToolError 和 Tool（类的内容原样，未改动）。
  本步新增 QueryTool（继承 Tool，覆盖 run）、一个工具对象和底部的测试调用。
  需要的 import 由你自己补在实现区顶部。

运行方式（两种位置结果应相同，数据库路径不能依赖工作目录）：
  - PyCharm 中直接运行本文件；
  - 在 python学习 目录执行：.venv/bin/python 阶段3_数据分析Agent/query_tool.py

验收要求（按 a—d 顺序推进，当前做哪一步以聊天为准）：
  a. 定义 QueryTool 继承 Tool，覆盖 run(self, arguments: dict) -> str：
     从 arguments 取 "sql"，连接 credit.db，执行，取回全部行，关闭连接，
     再把行列表转成 JSON 字符串返回。
     创建工具对象 run_sql_tool：工具名 "run_sql"；description 写清表名、三列的含义、
     月收入缺失用 NULL 表示（这段文字第 4 步会发给模型）；parameters 只有一个必填的
     字符串参数 sql。
     测试：用“统计月收入缺失人数”的 SQL 调用 run 并打印，输出应为 [[29731]]。
  b. 再用两条 SQL 调用并打印，先预测再运行：一条查不到任何行，一条查出的值是 NULL。
  c. SQL 写错时（例如表名拼错）程序不能崩溃退出：在 run 内捕获 sqlite3 的错误，
     改为抛出 ToolError，说明里带上原始错误信息；无论成功还是失败，连接都要关闭。
  d. 只读：不是 SELECT 开头的语句不执行，抛出 ToolError。
     测试：传入删除 borrowers 表的语句，被拒绝，之后总行数仍为 150000。

核心代码由你写；可以问概念和报错。新代码写在“本步新增”标记下方。
"""

# 实现区
import sqlite3
from pathlib import Path
import json

database_path = Path(__file__).with_name("credit.db")
# ===== 以下带入自练习07（你的代码） =====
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


# ===== 本步新增：QueryTool、工具对象、测试调用 =====
class QueryTool(Tool):
    def run(self,arguments: dict) -> str:
        sql = arguments["sql"]
        if not sql.lower().lstrip().startswith("select"):
            raise ToolError("SQL 执行出错：只允许 SELECT 查询语句")
        conn_database = sqlite3.connect(database_path)
        try:
            query_result = conn_database.execute(sql).fetchall()
            return json.dumps(query_result)
        except sqlite3.Error as e:
            raise ToolError(f"SQL 执行出错：{e}")
        finally:
            conn_database.close()

run_sql_tool: QueryTool = QueryTool("run_sql",
                         "一个数据库表的查询工具，表名是borrowers，共三列，分别是id, age, monthly_income,分别代表借款人编号、年龄、月收入，其中缺失的月收入表示为NULL。工具接收sql命令，返回json格式的查询结果",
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