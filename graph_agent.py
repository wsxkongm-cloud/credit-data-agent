"""LangGraph 版主流程。模型节点通过条件边转向工具节点或结束，工具执行后返回模型节点。
模型调用与工具执行复用 agent.py 中的实现。
"""

from typing import TypedDict

from langgraph.graph import StateGraph, END

from agent import send_messages, SYSTEM_PROMPT, execute_tool_call
from openai.types.chat import ChatCompletionMessage

MAX_ROUND = 5
INIT_FINAL_ANSWER = "执行未成功，未能获取到最终答案"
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
    """final_answer 仍是初值 INIT_FINAL_ANSWER 时转入工具节点，否则结束。"""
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

def ask_graph(question: str) -> dict:
    """从新的对话状态运行图，返回最终回答、轮数和消息历史。"""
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
    # 每轮最多执行模型、工具两个节点。上限按 2 × MAX_ROUND 预留，让 model_node 的轮次上限先生效、正常写入说明；
    # 设得更小时，框架会先抛出 GraphRecursionError。
    result = app.invoke(init,{"recursion_limit": MAX_ROUND*2})
    return {"final_answer": result["final_answer"], "round": result["round"], "messages": result["messages"]}

graph = StateGraph(AgentState)
graph.add_node("model_node", model_node)
graph.add_node("tools_node", tools_node)
graph.set_entry_point("model_node")
graph.add_conditional_edges("model_node", route_after_model, {"end": END, "go_tools": "tools_node"})
graph.add_edge("tools_node","model_node")
app = graph.compile()


if __name__ == "__main__":

    print(ask_graph("月收入缺失的人有多少？")["final_answer"])
