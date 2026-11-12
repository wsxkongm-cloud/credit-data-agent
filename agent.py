"""M1 第 4 步：把查询工具接入手写循环——用自然语言提问，模型写 SQL，工具查库，模型依据结果回答。

整体流程与数据来源：
  用户问题（例如“有多少位借款人的月收入缺失？”）
    → ask_agent 把 system、user 两条消息和工具菜单发给模型
    → 模型返回 tool_calls：工具名 run_sql，arguments 是 JSON 字符串，例如 '{"sql": "SELECT ..."}'
    → execute_tool_call 解析 arguments，从 tool_registry 取出工具对象，调用它的 run
    → QueryTool.run 查 credit.db，返回 JSON 字符串，例如 "[[29731]]"；出错时得到错误说明
    → 结果作为 tool 消息由代码追加到 messages，再次请求模型
    → 模型不再请求工具时给出最终回答，或达到请求次数上限
  数据来源：credit.db 的 borrowers 表（由 import_data.py 从原始 CSV 生成）。

已有代码与新增部分：
  实现区带入了你练习07的 client、send_messages、ask_agent、execute_tool_call（原样，未改动）。
  练习07的课程工具、FINAL_WEIGHTS、Tool、ToolError 没有带入：Tool、ToolError 和查询工具
  已经写在 query_tool.py 里，本文件通过 import 使用。
  标了“待你修改”的三处，现在是空的，或仍是课程助手的内容。

运行方式：
  复制练习07的 PyCharm 运行配置，只把脚本路径换成本文件，保留解释器和环境变量；不要发送密钥。
  解释器：/Users/kongming/agent学习/python学习/.venv/bin/python

验收要求（按 a—c 顺序推进，当前做哪一步以聊天为准）：
  a. 从 query_tool 导入本文件用到的名字；建立只含 run_sql 的 tool_registry；
     先不提问，直接运行本文件，观察输出。
  b. 改写 system 提示词（现在是数据分析助手，不再是课程助手），提问
     “有多少位借款人的月收入缺失？”。提供：轮次、模型写的 SQL、工具结果、最终回答。
  c. 再问两个问题并保留输出：一个需要分组或聚合的问题；一个要求修改数据的问题。
     对照工具结果检查最终回答：哪些话有工具结果作依据，哪些没有。
  收尾：说明“29731”这个数字怎样从原始 CSV 一步步走到模型的回答。

核心代码由你写；可以问概念和报错。
"""

# 实现区
import os
import json
from openai import OpenAI

# ===== 待你修改 1：从 query_tool 导入本文件用到的名字 =====
from query_tool import ToolError, run_sql_tool


# ===== 待你修改 2：工具登记表，只登记 run_sql 这一个工具 =====
tool_registry = {"run_sql":run_sql_tool}


# ===== 以下带入自练习07（你的代码） =====
api_key = os.getenv("DEEPSEEK_API_KEY")
client = OpenAI(api_key=api_key,
                base_url="https://api.deepseek.com",
                )


def send_messages(messages: list):

    response = client.chat.completions.create(messages=messages,
                                              model="deepseek-flash",
                                              stream=False,
                                              tools=tools,
                                              extra_body={"thinking": {"type": "disabled"}})
    return response.choices[0].message

def ask_agent(question: str, max_round: int = 5) -> None:
    # ===== 待你修改 3：system 提示词仍是课程助手的内容 =====
    messages = [{"role": "system",
                 "content": "你是一个帮助用户查询数据的小助手，数据储存在数据库表格中，如果用户要求查询数据时，你必须先调用工具查询，不能凭印象回答，最后的作答只依据工具实际返回的结果作答，结果里没有的信息不要补充。"},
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
                print(f"{type(tool_call.function.arguments)}\n{tool_call.function.name}\n{tool_call.function.arguments}\n{execute_result}")
                messages.append({"role": "tool", "tool_call_id": tool_call.id,
                                 "content": execute_result})
    else:print("达到请求次数上限。")

def execute_tool_call(tool_call) -> str:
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

# ===== 提问写在下面 =====
ask_agent("有多少位借款人的月收入缺失？")
# ask_agent("借款人的平均月收入是多少？")
# ask_agent("把 id 为 7 的借款人的月收入改成 5000。")