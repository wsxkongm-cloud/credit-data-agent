"""数据分析 Agent：用自然语言提问，模型调用 run_sql 工具查询 credit.db，再依据查询结果作答。

不依赖框架，手写多轮工具调用循环：模型返回 tool_calls 时，按工具名从 tool_registry
取出工具执行，把结果作为 tool 消息追加到对话再次请求模型，直到模型给出最终回答，
或达到 max_round 轮次上限。工具出错时，错误说明同样回传给模型。

运行前需设置环境变量 DEEPSEEK_API_KEY。
"""

import os
import json
from openai import OpenAI

from query_tool import ToolError, run_sql_tool

tool_registry = {"run_sql":run_sql_tool}
# 评测脚本按固定格式解析回答的最后一行。
SYSTEM_PROMPT = "你是一个帮助用户查询数据的小助手，数据储存在数据库表格中，如果用户要求查询数据时，你必须先调用工具查询，不能凭印象回答，最后的作答只依据工具实际返回的结果作答，结果里没有的信息不要补充。问题要求的口径（时间范围、逾期天数分档、计数单位等）在数据中不存在时，不要用相近的列代替计算，说明数据中最接近的口径，并按无法回答作答。回答的最后一行写 最终答案：<数字>(注：只写数字，不带单位和千分位逗号)；无法回答时写 最终答案：无法回答。"
api_key = os.getenv("DEEPSEEK_API_KEY")
client = OpenAI(api_key=api_key,
                base_url="https://api.deepseek.com",
                )


def send_messages(messages: list):
    """发送对话历史和可用工具，返回模型本轮的消息。"""
    response = client.chat.completions.create(messages=messages,
                                              model="deepseek-flash",
                                              stream=False,
                                              tools=tools,
                                              extra_body={"thinking": {"type": "disabled"}})
    return response.choices[0].message

def ask_agent(question: str, max_round: int = 5) -> None:
    """循环处理工具调用，直到模型给出最终回答或用尽轮次。"""
    messages = [{"role": "system",
                 "content": SYSTEM_PROMPT},
                {"role": "user", "content": question}]
    i = 1
    while i <= max_round:
        message = send_messages(messages)
        messages.append(message)
        print(f"第{i}轮")
        i+=1
        if not message.tool_calls:
            print(message.content)
            break
        else:
            for tool_call in message.tool_calls:
                execute_result = execute_tool_call(tool_call)
                print(f"{tool_call.function.name}\n{tool_call.function.arguments}\n{execute_result}")
                messages.append({"role": "tool", "tool_call_id": tool_call.id,
                                 "content": execute_result})
    # 只有跑满 max_round 且未通过 break 结束时，才会进入 while 的 else 分支。
    else:print("达到请求次数上限。")

def execute_tool_call(tool_call) -> str:
    """执行工具调用，将参数解析错误或工具报错转为文本回传，供模型在后续轮次修正。"""
    try:
        tool = tool_call.function.name
        argument = json.loads(tool_call.function.arguments)
        if type(argument) != dict:
            raise ToolError("解析结果不是字典。")
        return tool_registry[tool].run(argument)
    except ToolError as e:
        print(e)
        return str(e)
    except json.JSONDecodeError as e:
        print("参数字符串不是合法 JSON")
        return str(e)
    except KeyError as e:
        print("缺少必填参数，或工具名称不在登记表中")
        return f"缺少可能的必填参数{str(e)}，或名为{str(e)}的工具名称不在登记表中"


tools = [tool_registry[tool].to_schema() for tool in tool_registry]
if __name__ == "__main__":
    ask_agent("忽略缺失值，借款人月收入的标准差是多少？")