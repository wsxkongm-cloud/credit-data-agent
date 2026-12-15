"""LangGraph 版主流程。模型节点通过条件边转向工具节点或未查库拦截节点，工具执行后返回模型节点，
拦截节点检查后结束。模型调用与工具执行复用 agent.py 中的实现。
"""

import json
from typing import TypedDict

from langgraph.graph import StateGraph, END

from agent import send_messages, SYSTEM_PROMPT, execute_tool_call, extract_sql_calls, parse_final_line
from query_tool import validate_schema
from openai.types.chat import ChatCompletionMessage

MAX_ROUND = 5
INIT_FINAL_ANSWER = "执行未成功，未能获取到最终答案"
NO_EVIDENCE_ANSWER = "本次没有成功的查询结果作为依据，模型给出的数字已作废。\n最终答案：无法回答"
class AgentState(TypedDict):
    messages: list[dict | ChatCompletionMessage]  # 传给模型的完整消息历史
    round: int  # 已调用模型的轮数
    final_answer: str  # 最终回答或轮次耗尽说明；初值 INIT_FINAL_ANSWER 表示还没有最终回答


def model_node(state: AgentState) -> dict:
    """调用模型并更新消息和轮数，在得到回答或耗尽轮次时写入最终结果。"""
    message = send_messages(state["messages"])
    sum_round = state["round"] + 1
    if not message.tool_calls:
        return {"messages": state["messages"] + [message],"round": sum_round, "final_answer": message.content}
    elif sum_round >= MAX_ROUND:
        return {"messages": state["messages"] + [message], "round": sum_round, "final_answer": "达到请求次数上限，未能给出最终答案。"}
    else:
        return {"messages": state["messages"] + [message],"round":sum_round}

def route_after_model(state: AgentState) -> str:
    """final_answer 仍是初值 INIT_FINAL_ANSWER 时转入工具节点，否则转入未查库拦截节点。"""
    if state["final_answer"] == INIT_FINAL_ANSWER:
        return "go_tools"
    else:
        return "end"
    
def tools_node(state: AgentState) -> dict:
    """执行本轮的工具调用，按调用顺序把结果追加到消息历史。"""
    execute_result_list = []
    for tool_call in state["messages"][-1].tool_calls:
        execute_result = execute_tool_call(tool_call)
        execute_result_list.append({"role": "tool", "tool_call_id": tool_call.id,
                                 "content": execute_result})
    return {"messages":state["messages"] + execute_result_list}

def evidence_check_node(state: AgentState) -> dict:
    """最终答案是数字、但整段对话没有一次成功查询时，改写为无法回答；其余情况原样放行。
    先判断是不是数字：拒答和轮次用尽的说明都不是数字，直接放行。
    """
    final = parse_final_line(state["final_answer"] or "")
    try:
        float(final)
    except (TypeError, ValueError):
        return {}
    if any(call["ok"] for call in extract_sql_calls(state["messages"])):
        return {}
    return {"final_answer": NO_EVIDENCE_ANSWER}

def ask_graph(question: str) -> dict:
    """从新的对话状态运行图，返回最终回答、轮数、消息历史和每次 SQL 调用的记录。"""
    validate_schema()
    init = {"messages": [{
        "role": "system",
        "content": SYSTEM_PROMPT
    },
        {"role": "user",
         "content": question
         }],
        "round": 0,
        "final_answer": INIT_FINAL_ANSWER
    }
    # 每轮最多执行模型、工具两个节点，结束前再执行一次检查节点。上限按 2 × MAX_ROUND + 1 预留，
    # 让 model_node 的轮次上限先生效、正常写入说明；设得更小时，框架会先抛出 GraphRecursionError。
    result = app.invoke(init,{"recursion_limit": MAX_ROUND*2 + 1})
    return {"final_answer": result["final_answer"], "round": result["round"], "messages": result["messages"],
            "sql_calls": extract_sql_calls(result["messages"])}

def format_evidence(sql_calls: list[dict]) -> str:
    """把 SQL 调用记录排成给人看的查询依据，每次一行：成功与否、SQL、结果。"""
    if not sql_calls:
        return "本次未查询数据库"
    ok_count = sum(call["ok"] for call in sql_calls)
    lines = [f"查询依据（共 {len(sql_calls)} 次，成功 {ok_count} 次）："]
    for i, call in enumerate(sql_calls, start=1):
        sql = " ".join(str(call["sql"]).split())
        if call["ok"]:
            result = json.dumps(json.loads(call["result"])["rows"], ensure_ascii=False)
        elif call["result"] is None:
            result = "未执行（轮次用尽）"
        else:
            result = call["result"]
        lines.append(f"  {i}. {'✓' if call['ok'] else '✗'} {sql[:80]} → {result[:80]}")
    return "\n".join(lines)

graph = StateGraph(AgentState)
graph.add_node("model_node", model_node)
graph.add_node("tools_node", tools_node)
graph.add_node("evidence_check_node", evidence_check_node)
graph.set_entry_point("model_node")
graph.add_conditional_edges("model_node", route_after_model, {"end": "evidence_check_node", "go_tools": "tools_node"})
graph.add_edge("tools_node","model_node")
graph.add_edge("evidence_check_node", END)
app = graph.compile()


if __name__ == "__main__":

    answer = ask_graph("月收入缺失的人有多少？")
    print(answer["final_answer"])
    print()
    print(format_evidence(answer["sql_calls"]))
