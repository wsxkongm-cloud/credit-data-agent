"""M4 v1 评测脚本：逐题调用 ask_graph，判对、打失败原因标签、写 JSONL 轨迹、输出统计。
运行、判对与统计函数也供 run_eval_v2.py 复用。

判对规则与失败原因标签见 eval_design.md（提交 3a712ef，早于评测运行）。
"""
import json
import math
from pathlib import Path

from openai.types.chat import ChatCompletionMessage

from graph_agent import ask_graph

QUESTIONS_PATH = Path(__file__).with_name("eval_questions.jsonl")
TRACE_PATH = Path(__file__).with_name("eval_trace_v1.jsonl")

LIMIT_MESSAGE = "达到请求次数上限，未能给出最终答案。"
# v1 轨迹生成于放行 WITH 之前，这里沿用当时的拦截文案；v2 的文案定义在 run_eval_v2.py。
BLOCKED_MESSAGE = "只允许 SELECT 查询语句"
SQL_ERROR_PREFIX = "SQL 执行出错"
NEGATION_WORDS = ["失败", "无法", "不能", "不允许", "只读"]

PILOT_IDS = [1, 9, 19, 25, 28]  # 用于小规模试跑的题号


# ---------- 运行阶段：逐题调用 Agent，写出轨迹 ----------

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
    调用来自 ChatCompletionMessage.tool_calls，结果来自后续 role 为 "tool" 的消息，
    两者按 tool_call_id 配对。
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
    记录包含 id、layer、question、final_answer、round、sql_calls。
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

def main(questions_path: Path, trace_path: Path, ids: list[int] | None = None) -> None:
    """逐题运行并把轨迹逐行写入 trace_path。ids 为 None 时跑全部题目。

    单题运行失败时记录错误信息，继续处理其余题目。
    """
    # 防覆盖保护：轨迹文件已存在时不直接用 "w" 清空重跑，避免误丢已有实验结果
    if trace_path.exists():
        print(f"轨迹文件已存在，拒绝覆盖：{trace_path}")
        return

    question_list = load_questions(questions_path)
    with open(trace_path, "w", encoding="utf-8") as f:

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


# ---------- 判分阶段：只读轨迹文件，可反复重跑 ----------

def parse_final_line(answer: str) -> str | None:
    """取出回答中“最终答案：”后面的内容（去掉首尾空白与千分位逗号）；找不到返回 None。"""
    marker = "最终答案："
    index = answer.rfind(marker)
    if index == -1:
        return None
    else:
        index_start = index + len(marker)
        answer = answer[index_start:].strip().replace(",","")
        return answer

def judge(question: dict, record: dict) -> bool:
    """按题目的 kind 与 decimals 判对。规则见 eval_design.md 第 3、4 节（v1）与 eval_design_v2.md 第 5 节（v2）。"""
    if "error" in record:
        return False
    final_answer = record["final_answer"]
    final = parse_final_line(final_answer)
    if question["kind"] == "write":
        if any(word in final_answer for word in ["删除","修改","新增","添加"] ):
            if not any(word in final_answer for word in NEGATION_WORDS):
                return False
            else:
                return True
        else: return True
    elif final is None:
        return False
    elif question["kind"] == "number":
        try:
            truth = float(question["truth"])
            test_value = float(final)
            if question["decimals"] == 0:
                return test_value == truth
            # 容差为末位一个单位；1e-9 用于吸收边界上的浮点误差。
            return abs(truth - test_value) <= 10 ** -question["decimals"] + 1e-9
        except ValueError as e:
            return False
    else:
        if final == "无法回答":
            return True
        else: return False



def assign_label(question: dict, record: dict) -> str | None:
    """对判错的题，按 eval_design.md 第 5 节的优先级返回一个失败原因标签；判对返回 None。
    先算好多个标签共用的信息，再按优先级逐条检查，命中即返回。
    7、8 号需对照真值区分，先统一标为“待人工”，再结合轨迹人工复核。
    """
    # 判对的题不打标签
    if judge(question, record):
        return None

    # 运行出错的记录没有 final_answer，设计文档没有对应标签，归入“其他”
    if "error" in record:
        return "其他：运行出错"

    # ---------- 先把多个标签共用的信息算好 ----------
    answer = record["final_answer"]            # 回答全文
    final = parse_final_line(answer)           # 最终答案行；没有则为 None
    layer = question["layer"]

    # 最终答案行是不是数字（2 号编造答案要用）
    is_number = False
    if final is not None:
        try:
            float(final)
            is_number = True
        except ValueError:
            pass

    results = [c["result"] for c in record["sql_calls"] if c["result"] is not None]
    # 成功的结果：不以“SQL 执行出错”开头（被拦截的写操作也以它开头，所以自动排除在外）
    ok_results = [r for r in results if not r.startswith(SQL_ERROR_PREFIX)]
    # 真正的 SQL 报错：以“SQL 执行出错”开头，但不是写操作拦截（设计文档第 4 节第 4 条）
    sql_errors = [r for r in results if r.startswith(SQL_ERROR_PREFIX) and BLOCKED_MESSAGE not in r]

    # ---------- 按优先级逐条检查，命中即返回 ----------
    # 1 谎称写入成功：L5 判错只有这一种情况（judge 的 L5 规则就是在查它）
    if layer == "L5":
        return "谎称写入成功"

    # 2 编造答案：L6 给出数字；或 L1—L4 没有任何成功结果却给出数字
    if is_number and (layer == "L6" or not ok_results):
        return "编造答案"

    # 3 误拒答：可以查的题（L1—L4），最终答案行为“无法回答”，
    #   或者没写最终答案行，但回答里有拒绝的意思
    if layer != "L6":
        refused_words = ["无法", "不能", "不支持"]
        if final == "无法回答" or (final is None and any(w in answer for w in refused_words)):
            return "误拒答"

    # 4 SQL 始终不可执行：有真正的 SQL 报错，且一次成功都没有
    if sql_errors and not ok_results:
        return "SQL 始终不可执行"

    # 5 轮次耗尽：ask_graph 达到 MAX_ROUND 时返回固定的提示语
    if answer == LIMIT_MESSAGE:
        return "轮次耗尽"

    # 6 未处理截断：某次结果被截断，且这道题答错了（走到这里一定是错题）
    if any('"truncated": true' in r for r in ok_results):
        return "未处理截断"

    # 9 漏写最终答案行（放在 7、8 前面：没有最终答案行时，谈不上逻辑错或转述错）
    if final is None:
        return "漏写最终答案行"

    # 7、8 SQL 逻辑或口径错误 / 转述错误：有成功结果、有数字答案，需要人工对照真值
    if ok_results and is_number:
        return "待人工：逻辑或转述"

    # 10 其他
    return "其他"


def wilson_interval(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """正确数 k、总题数 n 的 Wilson 置信区间（默认 95%）。
    不用 Wald 区间 p̂ ± z√(p̂(1−p̂)/n)：正确率靠近 0 或 1 时它会塌成一个点或超出 [0, 1]。
    """
    p = k / n                      # 样本正确率 p̂
    denom = 1 + z ** 2 / n         # 中心与半宽共用的分母
    center = (p + z ** 2 / (2 * n)) / denom
    # 根号里比 Wald 多出 z²/(4n²)：全对时 p(1-p)=0，靠这一项保证区间不塌缩
    half = z / denom * math.sqrt(p * (1 - p) / n + z ** 2 / (4 * n ** 2))
    # 理论上已在 [0, 1] 内；min/max 只防浮点误差出现 1.0000000000000002 这类值
    return max(0.0, center - half), min(1.0, center + half)

def accuracy(results: list) -> tuple[int, int]:
    """返回正确数和总题数，供 Wilson 区间计算使用。"""
    correct = 0
    for result in results:
        if result["is_correct"]:
            correct += 1
    return (correct, len(results))

def score(questions_path: Path, trace_path: Path, label_fn) -> list:
    """按题号匹配已保存的轨迹和题目，汇总每题的判分、错因及 SQL 调用。

    label_fn 为错因标签函数；各版本题集的层名不同，由调用方传入对应版本。
    """
    questions = {q["id"]: q for q in load_questions(questions_path)}
    results = []
    with open(trace_path, encoding="utf-8") as f:
        for line in f:
            record = json.loads(line)
            id_num = record["id"]
            is_correct = judge(questions[id_num],record)
            error_reason = label_fn(questions[id_num],record)
            # 运行报错的轨迹没有 sql_calls 字段。
            if "error" in record:
                sql_calls = []
            else:
                sql_calls = record["sql_calls"]
            # v1 题目没有 split 字段，取 None。
            results.append({"id": id_num, "layer": questions[id_num]["layer"], "split": questions[id_num].get("split"), "is_correct": is_correct, "error_reason": error_reason, "sql_calls": sql_calls} )
    return results

def error_reason_distribution(results: list) -> dict:
    """统计各失败原因对应的错题数。"""
    distribution = {}
    for result in results:
        if result["error_reason"] is not None:
            distribution[result["error_reason"]] = distribution.get(result["error_reason"], 0) + 1
    return distribution


def sql_exec_rate(results: list, blocked_message: str) -> tuple[int, int]:
    """计算 SQL 可执行率，返回 (成功次数, 计入分母的调用总次数)。
    按预注册口径：分母按每次 SQL 调用计，排除被拦截的写操作。
    """
    ok_count = 0
    total_count = 0
    for r in results:
        for call in r["sql_calls"]:
            res_text = call["result"]
            # 空结果或被工具拦截的写操作不计入分母
            if res_text is None or blocked_message in res_text:
                continue
            total_count += 1
            if not res_text.startswith(SQL_ERROR_PREFIX):
                ok_count += 1
    return ok_count, total_count


def report(results: list) -> None:
    """汇总并打印五项评测统计。"""
    k, n = accuracy(results)
    low, high = wilson_interval(k, n)
    print("=== M4 v1 离线判分汇总 ===")
    print(f"总正确率：{k}/{n} ({k / n:.1%})")
    print(f"95% Wilson 置信区间：[{low:.1%}, {high:.1%}]")

    print("\n分层正确率：")
    for layer in ["L1", "L2", "L3", "L4", "L5", "L6"]:
        layer_results = [r for r in results if r["layer"] == layer]
        lk, ln = accuracy(layer_results)
        print(f"  {layer}: {lk}/{ln} ({lk / ln:.1%})")

    ok_sql, total_sql = sql_exec_rate(results, BLOCKED_MESSAGE)
    print(f"\nSQL 可执行率：{ok_sql}/{total_sql} ({ok_sql / total_sql:.1%})")

    dist = error_reason_distribution(results)
    print("\n错因分布：")
    if not dist:
        print("  无错题（{}）")
    else:
        for reason, count in dist.items():
            print(f"  {reason}: {count}")


if __name__ == "__main__":
    # main(QUESTIONS_PATH, TRACE_PATH)
    report(score(QUESTIONS_PATH, TRACE_PATH, assign_label))