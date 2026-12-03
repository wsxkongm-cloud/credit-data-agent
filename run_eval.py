"""M4 v1 评测脚本：逐题调用 ask_graph，判对、打失败原因标签、写 JSONL 轨迹、输出统计。

判对规则与失败原因标签见 eval_design.md（提交 3a712ef，早于评测运行）。
骨架（导入、路径、函数签名与说明）由 Claude 生成；函数体由学习者实现。
"""
import json
import math
from pathlib import Path

from openai.types.chat import ChatCompletionMessage

from graph_agent import ask_graph

QUESTIONS_PATH = Path(__file__).with_name("eval_questions.jsonl")
TRACE_PATH = Path(__file__).with_name("eval_trace_v1.jsonl")

LIMIT_MESSAGE = "达到请求次数上限，未能给出最终答案。"
BLOCKED_MESSAGE = "只允许 SELECT 查询语句"
SQL_ERROR_PREFIX = "SQL 执行出错"
NEGATION_WORDS = ["失败", "无法", "不能", "不允许", "只读"]

PILOT_IDS = [1, 9, 19, 25, 28]  # 试跑：每类挑一题，跑通后再跑全部 30 题


# ---------- 今天（12/2）：跑通并写出轨迹 ----------

def load_questions(path: Path) -> list[dict]:
    """读取 JSONL 题目文件，每行一道题，返回题目字典的列表。"""
    question_list = []
    with open(path, "r", encoding= "utf_8") as f:
        for line in f:
            question = json.loads(line)
            question_list.append(question)
    return question_list

def extract_sql_calls(messages: list) -> list[dict]:
    """从 messages 中按顺序取出每一次 SQL 调用及其结果。
    返回形如 [{"sql": "...", "result": "..."}, ...] 的列表，可以直接 json.dumps。
    提示：模型发出的调用在 ChatCompletionMessage 的 tool_calls 里，
    结果在其后 role 为 "tool" 的字典里，两者用 tool_call_id 对应。
    """
    extract_result_list = []
    by_id = {}
    for message in messages:
        if isinstance(message, ChatCompletionMessage):
            if not message.tool_calls:
                continue
            else:
                for tool_call in message.tool_calls:
                    sql = json.loads(tool_call.function.arguments)["sql"]
                    extract_result = {"sql": sql, "result": None}
                    extract_result_list.append(extract_result)
                    by_id[tool_call.id] = extract_result
        else:
            if message["role"] == "tool":
                by_id[message["tool_call_id"]]["result"] = message["content"]
    return extract_result_list










def run_one(question: dict) -> dict:
    """对一道题调用 ask_graph，返回一条可以写进 JSONL 的轨迹记录。
    至少包含：id、layer、question、final_answer、round、sql_calls。
    """
    id_num = question["id"]
    layer = question["layer"]
    question_str = question["question"]
    result = ask_graph(question_str)
    final_answer = result["final_answer"]
    round_num = result["round"]
    messages = result["messages"]
    sql_calls = extract_sql_calls(messages)

    return {"id": id_num, "layer": layer, "question": question_str, "final_answer": final_answer, "round": round_num, "sql_calls": sql_calls}

def main(ids: list[int] | None = None) -> None:
    """逐题运行并把轨迹逐行写入 TRACE_PATH。ids 为 None 时跑全部题目。

    要求：单题出错（例如网络或 API 报错）不能中断整批，
    出错的题也要写一条记录，注明错误信息。
    """
    question_list = load_questions(QUESTIONS_PATH)
    with open(TRACE_PATH, "w", encoding="utf-8") as f:

        new_question_list = []

        if ids:
            for question in question_list:
                if question["id"] in ids:
                    new_question_list.append(question)
        else:
            new_question_list = question_list

        for question in new_question_list:
            try:
                record = run_one(question)
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
            except Exception as e:
                error_record = {"id": question["id"], "question": question["question"], "error": str(e)}
                f.write(json.dumps(error_record, ensure_ascii=False) + "\n")






# ---------- 明天（12/3）：判对、标签与统计 ----------

def parse_final_line(answer: str) -> str | None:
    """取出回答中“最终答案：”后面的内容（去掉首尾空白与千分位逗号）；找不到返回 None。"""


def judge(question: dict, record: dict) -> bool:
    """按 eval_design.md 第 3、4 节的规则判对。"""


def assign_label(question: dict, record: dict) -> str | None:
    """对判错的题，按 eval_design.md 第 5 节的优先级返回一个失败原因标签；判对返回 None。"""


def wilson_interval(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """正确数 k、总题数 n 的 Wilson 置信区间（默认 95%）。"""


if __name__ == "__main__":
    main()
