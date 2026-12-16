"""M4 v2 评测脚本：12 列难题集的运行与离线判分，按 dev / test 分别汇总。

题目、切分与判分规则见 eval/eval_design_v2.md，题目与轨迹文件都在 eval/ 下；运行与判对复用 run_eval.py，这里只定义 v2 的错因标签与汇总。
用法：python run_eval_v2.py <版本名> [run [dev|test]]
- python run_eval_v2.py baseline：对已有的 eval_trace_v2_baseline.jsonl 离线判分。
- python run_eval_v2.py v2 run dev：只跑 dev，写出 eval_trace_v2_v2_dev.jsonl 后判分。
- python run_eval_v2.py v2 run test：只跑 test，写出 eval_trace_v2_v2_test.jsonl；dev、test 都在时合并为 eval_trace_v2_v2.jsonl 再判分。
- 不带 dev/test 时一次跑完 30 题。改动后的版本应先跑 dev，确认后再跑 test，test 只跑一次。
"""
import json
import sys
from pathlib import Path

from run_eval import (LIMIT_MESSAGE, SQL_ERROR_PREFIX, accuracy, error_reason_distribution, judge, load_questions,
                      main, parse_final_line, score, sql_exec_rate, wilson_interval)

EVAL_DIR = Path(__file__).parent / "eval"
QUESTIONS_PATH = EVAL_DIR / "eval_questions_v2.jsonl"
BLOCKED_MESSAGE = "只允许 SELECT 查询或者 WITH 开头的语句"
LAYERS = ["K", "M", "X", "S", "U", "O"]
SPLITS = ["dev", "test"]


def trace_file(version: str, split: str | None = None) -> Path:
    """返回轨迹文件路径；给出 split 时是只含该半边的轨迹。"""
    suffix = f"_{split}" if split else ""
    return EVAL_DIR / f"eval_trace_v2_{version}{suffix}.jsonl"


def merge_splits(version: str) -> None:
    """dev、test 两份轨迹都在、合并文件还不存在时，按题号合并为完整轨迹。"""
    merged = trace_file(version)
    parts = [trace_file(version, split) for split in SPLITS]
    if merged.exists() or not all(part.exists() for part in parts):
        return
    records = []
    for part in parts:
        with open(part, encoding="utf-8") as f:
            records.extend(json.loads(line) for line in f)
    records.sort(key=lambda r: r["id"])
    with open(merged, "w", encoding="utf-8") as f:
        for record in records:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    print(f"已合并 {len(records)} 条轨迹：{merged.name}")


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
    # 只跑了 dev 时没有 test 结果，全集与 test 两块不打印。
    present = [split for split in SPLITS if any(r["split"] == split for r in results)]
    if present == SPLITS:
        print_block("全集", results)
    for split in present:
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
    split = sys.argv[3] if len(sys.argv) > 3 else None
    # 拼错时直接退出，避免误当成不分半边、把 test 一起跑掉。
    if split is not None and split not in SPLITS:
        sys.exit(f"第三个参数只能是 dev 或 test，收到：{split}")
    if len(sys.argv) > 2 and sys.argv[2] == "run":
        if split:
            ids = [q["id"] for q in load_questions(QUESTIONS_PATH) if q["split"] == split]
            main(QUESTIONS_PATH, trace_file(version, split), ids)
        else:
            main(QUESTIONS_PATH, trace_file(version))
    merge_splits(version)
    # 合并文件不存在说明 test 还没跑，先只汇总 dev。
    trace_path = trace_file(version) if trace_file(version).exists() else trace_file(version, "dev")
    report_v2(score(QUESTIONS_PATH, trace_path, assign_label_v2), version)
