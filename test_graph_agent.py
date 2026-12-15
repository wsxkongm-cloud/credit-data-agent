"""未查库拦截与查询依据提取的单元测试。用假模型代替 API，不产生调用费用。

运行：python -m unittest -v test_graph_agent
需要 credit.db 的整图测试在找不到数据库时自动跳过；其余测试只用构造的消息，不读数据库。
"""
import os
import unittest
from pathlib import Path
from unittest.mock import patch

# agent.py 在导入时就会创建客户端，没有密钥会直接报错。测试按默认的 DeepSeek 配置导入，不发请求，给一个占位值即可；
# 如果设置了 MODEL_PROVIDER=gemini，还需要 GEMINI_API_KEY。
os.environ.setdefault("DEEPSEEK_API_KEY", "dummy-no-request")

from openai.types.chat import ChatCompletionMessage

import graph_agent
from agent import extract_sql_calls, is_successful_result, parse_final_line
from graph_agent import NO_EVIDENCE_ANSWER, evidence_check_node

LIMIT_ANSWER = "达到请求次数上限，未能给出最终答案。"
OK_RESULT = '{"rows": [[782]], "truncated": false}'
ERROR_RESULT = "SQL 执行出错：no such column: x"
HAS_DB = Path(graph_agent.__file__).with_name("credit.db").exists()


def tool_request(*calls: tuple[str, str]) -> ChatCompletionMessage:
    """模型的一轮工具调用。calls 是 (tool_call_id, 参数原文) 的列表。"""
    return ChatCompletionMessage(
        role="assistant",
        content=None,
        tool_calls=[{"id": call_id, "type": "function",
                     "function": {"name": "run_sql", "arguments": arguments}}
                    for call_id, arguments in calls],
    )


def tool_result(call_id: str, content: str) -> dict:
    return {"role": "tool", "tool_call_id": call_id, "content": content}


def answer(text: str) -> ChatCompletionMessage:
    return ChatCompletionMessage(role="assistant", content=text)


def state(final_answer: str, *messages) -> dict:
    """检查节点要读的 state：最终回答和完整消息历史。"""
    return {"messages": [{"role": "user", "content": "测试问题"}, *messages],
            "round": 1, "final_answer": final_answer}


class ParseFinalLineTest(unittest.TestCase):
    def test_number(self):
        self.assertEqual(parse_final_line("说明\n最终答案：782"), "782")

    def test_thousands_separator_removed(self):
        self.assertEqual(parse_final_line("最终答案：13,149"), "13149")

    def test_cannot_answer(self):
        self.assertEqual(parse_final_line("最终答案：无法回答"), "无法回答")

    def test_missing_marker(self):
        self.assertIsNone(parse_final_line(LIMIT_ANSWER))

    def test_last_marker_wins(self):
        self.assertEqual(parse_final_line("最终答案：1\n更正\n最终答案：2"), "2")


class IsSuccessfulResultTest(unittest.TestCase):
    def test_rows_json(self):
        self.assertTrue(is_successful_result(OK_RESULT))

    def test_error_text(self):
        self.assertFalse(is_successful_result(ERROR_RESULT))

    def test_not_executed(self):
        self.assertFalse(is_successful_result(None))

    def test_json_but_not_dict(self):
        self.assertFalse(is_successful_result("7"))
        self.assertFalse(is_successful_result("[[782]]"))

    def test_dict_without_rows(self):
        self.assertFalse(is_successful_result('{"error": "x"}'))


class ExtractSqlCallsTest(unittest.TestCase):
    def test_pairs_calls_with_results_in_order(self):
        calls = extract_sql_calls([
            tool_request(("a", '{"sql": "SELECT 1"}'), ("b", '{"sql": "SELECT x"}')),
            tool_result("a", OK_RESULT),
            tool_result("b", ERROR_RESULT),
        ])
        self.assertEqual(calls, [
            {"sql": "SELECT 1", "result": OK_RESULT, "ok": True},
            {"sql": "SELECT x", "result": ERROR_RESULT, "ok": False},
        ])

    def test_bad_arguments_keep_raw_text(self):
        for raw in ['{"sql": "SELEC', '{"query": "SELECT 1"}', '"SELECT 1"']:
            with self.subTest(raw=raw):
                calls = extract_sql_calls([tool_request(("a", raw)), tool_result("a", "参数错误")])
                self.assertEqual(calls, [{"sql": raw, "result": "参数错误", "ok": False}])

    def test_call_never_executed(self):
        calls = extract_sql_calls([tool_request(("a", '{"sql": "SELECT 1"}'))])
        self.assertEqual(calls, [{"sql": "SELECT 1", "result": None, "ok": False}])

    def test_no_calls(self):
        self.assertEqual(extract_sql_calls([answer("最终答案：无法回答")]), [])


class EvidenceCheckNodeTest(unittest.TestCase):
    def assertBlocked(self, s):
        self.assertEqual(evidence_check_node(s), {"final_answer": NO_EVIDENCE_ANSWER})

    def assertPassed(self, s):
        self.assertEqual(evidence_check_node(s), {})

    def test_number_without_query_is_blocked(self):
        self.assertBlocked(state("大约 500 人。\n最终答案：500"))

    def test_number_with_thousands_separator_is_blocked(self):
        self.assertBlocked(state("最终答案：150,000"))

    def test_number_after_successful_query_passes(self):
        self.assertPassed(state("最终答案：782",
                                tool_request(("a", '{"sql": "SELECT 1"}')), tool_result("a", OK_RESULT)))

    def test_refusal_without_query_passes(self):
        self.assertPassed(state("数据里没有贷款金额。\n最终答案：无法回答"))

    def test_number_after_only_failed_queries_is_blocked(self):
        self.assertBlocked(state("最终答案：12",
                                 tool_request(("a", '{"sql": "SELECT x"}')), tool_result("a", ERROR_RESULT)))

    def test_any_success_counts_even_if_last_query_failed(self):
        self.assertPassed(state(
            "最终答案：782",
            tool_request(("a", '{"sql": "SELECT x"}')), tool_result("a", ERROR_RESULT),
            tool_request(("b", '{"sql": "SELECT 1"}')), tool_result("b", OK_RESULT),
            tool_request(("c", '{"sql": "SELECT y"}')), tool_result("c", ERROR_RESULT),
        ))

    def test_round_limit_message_passes(self):
        self.assertPassed(state(LIMIT_ANSWER, tool_request(("a", '{"sql": "SELECT 1"}'))))

    def test_decimal_after_query_passes(self):
        self.assertPassed(state("最终答案：0.0668",
                                tool_request(("a", '{"sql": "SELECT 1"}')), tool_result("a", OK_RESULT)))

    def test_missing_final_line_passes(self):
        self.assertPassed(state("请告诉我借款人编号。"))


@unittest.skipUnless(HAS_DB, "找不到 credit.db，跳过整图测试；先运行 import_data.py 生成数据库")
class GraphWithFakeModelTest(unittest.TestCase):
    """整图运行：用剧本代替模型回答，工具节点真实查询只读的 credit.db。"""

    def run_graph(self, script: list[ChatCompletionMessage]) -> dict:
        replies = iter(script)
        with patch.object(graph_agent, "send_messages", lambda messages, **kwargs: next(replies)):
            return graph_agent.ask_graph("测试问题")

    def test_number_without_query_is_rewritten(self):
        result = self.run_graph([answer("最终答案：500")])
        self.assertEqual(result["final_answer"], NO_EVIDENCE_ANSWER)
        self.assertEqual(result["sql_calls"], [])

    def test_query_then_number_keeps_answer_and_returns_evidence(self):
        result = self.run_graph([
            tool_request(("a", '{"sql": "SELECT COUNT(*) FROM borrowers"}')),
            answer("最终答案：150000"),
        ])
        self.assertEqual(result["final_answer"], "最终答案：150000")
        self.assertEqual(len(result["sql_calls"]), 1)
        self.assertTrue(result["sql_calls"][0]["ok"])

    def test_round_limit_ends_without_recursion_error(self):
        script = [tool_request((str(i), '{"sql": "SELECT 1"}')) for i in range(graph_agent.MAX_ROUND)]
        result = self.run_graph(script)
        self.assertEqual(result["final_answer"], LIMIT_ANSWER)
        self.assertEqual(result["round"], graph_agent.MAX_ROUND)
        self.assertIsNone(result["sql_calls"][-1]["result"])


if __name__ == "__main__":
    unittest.main()
