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

run_sql_tool: QueryTool = QueryTool("run_sql",
                         # 列名经过缩写，完整含义只在这里交代给模型。末尾的口径说明来自 v2 评测 dev 集的错题。
                         "SQLite 数据库查询工具。表名 borrowers，每行是一位借款人，共 12 列："
                         "id 借款人编号；"
                         "serious_dlqin_2yrs 两年内是否出现过 90 天及以上的严重逾期（1 是，0 否）；"
                         "revolving_utilization 无抵押循环额度使用率，即信用卡和个人信用额度的已用余额除以总额度；"
                         "age 年龄；"
                         "past_due_30_59 近两年逾期 30—59 天且未更严重的次数；"
                         "debt_ratio 负债比，即每月债务支出、赡养费和生活开销之和除以月收入；"
                         "monthly_income 月收入；"
                         "open_credit_lines 未结清的贷款（如车贷、房贷）与信用额度（如信用卡）的总数；"
                         "past_due_90_plus 逾期 90 天及以上的次数；"
                         "real_estate_loans 房贷及房地产贷款数量，含房屋净值信用额度；"
                         "past_due_60_89 近两年逾期 60—89 天且未更严重的次数；"
                         "num_dependents 家中供养人数，不含本人。"
                         "monthly_income 和 num_dependents 的缺失值为 NULL。"
                         "口径说明："
                         "逾期次数只按 30—59 天、60—89 天、90 天及以上三档记录，档内无法再细分，"
                         "past_due_90_plus 包含正好 90 天；"
                         "serious_dlqin_2yrs 是 0/1 标记，只表示是否出现过，不记录次数；"
                         "past_due_30_59、past_due_60_89、past_due_90_plus 中的 96 和 98 是特殊编码，不是真实次数，统计时要排除；"
                         "age 为 0 是录入错误，涉及年龄的统计要排除。"
                         "工具接收 SQL 命令，返回 JSON 格式的查询结果；结果最多返回 50 行，超出时会被截断并在结果中标记 truncated 为 true",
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



