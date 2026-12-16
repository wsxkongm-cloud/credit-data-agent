"""v2 难题试跑：定稿前用少量探针题检验各类难点能否让模型出错。

用法：python pilot_v2.py <轮次>，读取 eval/pilot/pilot_questions_v2_r<轮次>.jsonl，真值已在只读 credit.db 上实算。
结果只用于校准题型难度，不计入 v2 成绩；正式基线在评测集定稿提交后重新运行。
"""
import json
import sys
from pathlib import Path

from run_eval import judge, load_questions, parse_final_line, run_one


if __name__ == "__main__":
    pilot_round = sys.argv[1] if len(sys.argv) > 1 else "1"
    PILOT_DIR = Path(__file__).parent / "eval" / "pilot"
    PILOT_QUESTIONS_PATH = PILOT_DIR / f"pilot_questions_v2_r{pilot_round}.jsonl"
    PILOT_TRACE_PATH = PILOT_DIR / f"pilot_trace_v2_r{pilot_round}.jsonl"
    # 与 run_eval.main 相同的防覆盖保护，试跑结果也要留档。
    if PILOT_TRACE_PATH.exists():
        print(f"轨迹文件已存在，拒绝覆盖：{PILOT_TRACE_PATH}")
        raise SystemExit(1)

    with open(PILOT_TRACE_PATH, "w", encoding="utf-8") as f:
        for question in load_questions(PILOT_QUESTIONS_PATH):
            try:
                record = run_one(question)
            except Exception as e:
                record = {"id": question["id"], "question": question["question"], "error": str(e)}
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
            # 逐题落盘，中途中断时已跑的题不丢。
            f.flush()

            final = parse_final_line(record.get("final_answer", ""))
            mark = "对" if judge(question, record) else "错"
            print(f"第 {question['id']} 题（{question['layer']} 类）{mark}：模型 {final}，真值 {question['truth']}")
