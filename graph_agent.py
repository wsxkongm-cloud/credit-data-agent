from typing import TypedDict

from langgraph.graph import StateGraph, END

from agent import send_messages, SYSTEM_PROMPT, execute_tool_call
from openai.types.chat import ChatCompletionMessage

MAX_ROUND = 5
INIT_FINAL_ANSWER = "执行未成功，未能获取到最终答案"
class AgentState(TypedDict):
    messages: list[dict | ChatCompletionMessage]  #消息历史，给模型层
    round: int  #循环轮数给模型层和判断函数
    final_answer: str  #最终答案，如果达到循环上限，会显示达到请求次数上限，未能给出最终答案。


def model_node(state: AgentState) -> dict:
    message = send_messages(state["messages"])
    sum_round = state["round"] + 1
    if not message.tool_calls:
        return {"messages": state["messages"] + [message],"round": sum_round, "final_answer": message.content}
    elif sum_round >= MAX_ROUND:
        return {"messages": state["messages"] + [message], "round": sum_round, "final_answer": "达到请求次数上限，未能给出最终答案。"}
    else:
        return {"messages": state["messages"] + [message],"round":sum_round}

def route_after_model(state: AgentState) -> str:
    if state["final_answer"] == INIT_FINAL_ANSWER:
        return "go_tools"
    else:
        return "end"
    
def tools_node(state: AgentState) -> dict:
    execute_result_list = []
    for tool_call in state["messages"][-1].tool_calls:
        execute_result = execute_tool_call(tool_call)
        execute_result_list.append({"role": "tool", "tool_call_id": tool_call.id,
                                 "content": execute_result})

    return {"messages":state["messages"] + execute_result_list}
graph = StateGraph(AgentState)
graph.add_node("model_node", model_node)
graph.add_node("tools_node", tools_node)
graph.set_entry_point("model_node")
graph.add_conditional_edges("model_node", route_after_model, {"end": END, "go_tools": "tools_node"})
graph.add_edge("tools_node","model_node")
app = graph.compile()

if __name__ == "__main__":

    init = {"messages":[{
                                "role": "system",
                                "content": SYSTEM_PROMPT
                                  },
                                {"role": "user",
                                 "content": "月收入缺失的有多少人？"
                                 }],
                    "round": 0,
                    "final_answer": INIT_FINAL_ANSWER
                    }
    final_answer = app.invoke(init)["final_answer"]
    print(final_answer)
