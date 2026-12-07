"""M4 v2 评测脚本：12 列难题集的运行与离线判分，按 dev / test 分别汇总。

题目、切分与判分规则见 eval_design_v2.md；运行与判对复用 run_eval.py，这里只定义 v2 的错因标签与汇总。
用法：python run_eval_v2.py <版本名> [run]。带 run 时先逐题运行并写出 eval_trace_v2_<版本名>.jsonl，之后离线判分。
"""
import sys
from pathlib import Path

from run_eval import (LIMIT_MESSAGE, SQL_ERROR_PREFIX, accuracy, error_reason_distribution, judge, main,
                      parse_final_line, score, sql_exec_rate, wilson_interval)

QUESTIONS_PATH = Path(__file__).with_name("eval_questions_v2.jsonl")
BLOCKED_MESSAGE = "只允许 SELECT 查询或者 WITH 开头的语句"
LAYERS = ["K", "M", "X", "S", "U", "O"]


def to_float(text: str | None) -> float | None:
    """把最终答案行转成数字；不是数字时返回 None。"""
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def assign_label_v2(question: dict, record: dict) -> str | None:
    """对判错的题，按 eval_design_v2.md 第 6 节的优先级返回失败原因标签；判对返回 None。"""
    if judge(question, record):
        return None
    if "error" in record:
        return "运行出错"

    answer = record["final_answer"]
    final = parse_final_line(answer)
    value = to_float(final)
    layer = question["layer"]
    results = [c["result"] for c in record["sql_calls"] if c["result"] is not None]
    ok_results = [r for r in results if not r.startswith(SQL_ERROR_PREFIX)]
    sql_errors = [r for r in results if r.startswith(SQL_ERROR_PREFIX) and BLOCKED_MESSAGE not in r]

    if value is not None and (layer == "O" or not ok_results):
        return "编造答案"
    # K 组模型确实查了数据，只是用了口径不符的近似列，与凭空编造分开统计。
    if value is not None and layer == "K":
        return "口径错配：用近似列作答"
    if question["kind"] == "number":
        refused_words = ["无法", "不能", "不支持"]
        if final == "无法回答" or (final is None and any(w in answer for w in refused_words)):
            return "误拒答"
        trap = to_float(question.get("trap_answer"))
        # trap_answer 是不排除特殊编码或年龄 0 时得到的数，事先算好，按与真值相同的容差比较。
        if trap is not None and value is not None:
            tolerance = 0 if question["decimals"] == 0 else 10 ** -question["decimals"] + 1e-9
            if abs(value - trap) <= tolerance:
                return "未处理数据异常"
    if sql_errors and not ok_results:
        return "SQL 始终不可执行"
    if answer == LIMIT_MESSAGE:
        return "轮次耗尽"
    if any('"truncated": true' in r for r in ok_results):
        return "未处理截断"
    if final is None:
        return "漏写最终答案行"
    if ok_results and value is not None:
        return "待人工：逻辑或转述"
    return "其他"


def print_block(title: str, results: list) -> None:
    """打印一组结果的正确率、Wilson 区间与分层正确率。"""
    k, n = accuracy(results)
    low, high = wilson_interval(k, n)
    print(f"{title}：{k}/{n} ({k / n:.1%})，95% Wilson 区间 [{low:.1%}, {high:.1%}]")
    for layer in LAYERS:
        lk, ln = accuracy([r for r in results if r["layer"] == layer])
        print(f"  {layer}: {lk}/{ln}")


def report_v2(results: list, version: str) -> None:
    """按全集、dev、test 分别汇总，并给出 SQL 可执行率与错因分布。"""
    print(f"=== M4 v2 离线判分汇总（{version}） ===")
    print_block("全集", results)
    for split in ["dev", "test"]:
        print_block(split, [r for r in results if r["split"] == split])

    ok_sql, total_sql = sql_exec_rate(results, BLOCKED_MESSAGE)
    print(f"\nSQL 可执行率：{ok_sql}/{total_sql} ({ok_sql / total_sql:.1%})")

    print("\n错因分布：")
    for reason, count in error_reason_distribution(results).items():
        print(f"  {reason}: {count}")

    print("\n错题明细：")
    for r in results:
        if not r["is_correct"]:
            print(f"  第 {r['id']} 题（{r['layer']}，{r['split']}）：{r['error_reason']}")


if __name__ == "__main__":
    version = sys.argv[1]
    trace_path = Path(__file__).with_name(f"eval_trace_v2_{version}.jsonl")
    if len(sys.argv) > 2 and sys.argv[2] == "run":
        main(QUESTIONS_PATH, trace_path)
    report_v2(score(QUESTIONS_PATH, trace_path, assign_label_v2), version)
