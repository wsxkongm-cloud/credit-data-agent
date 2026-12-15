"""数据分析 Agent：用自然语言提问，模型调用 run_sql 工具查询 credit.db，再依据查询结果作答。

不依赖框架，手写多轮工具调用循环：模型返回 tool_calls 时，按工具名从 tool_registry
取出工具执行，把结果作为 tool 消息追加到对话再次请求模型，直到模型给出最终回答，
或达到 max_round 轮次上限。工具出错时，错误说明同样回传给模型。

默认使用 DeepSeek，运行前需设置环境变量 DEEPSEEK_API_KEY；设置 MODEL_PROVIDER=gemini 时改用 Gemini，需设置 GEMINI_API_KEY。
"""

import os
import json
from openai import OpenAI
from openai.types.chat import ChatCompletionMessage
from prompts import SYSTEM_PROMPT
from query_tool import ToolError, run_sql_tool, validate_schema

MODEL_CONFIGS = {
    "deepseek": {
        "api_key_env": "DEEPSEEK_API_KEY",
        "base_url": "https://api.deepseek.com",
        "model": "deepseek-flash",
        "extra_body": {"thinking": {"type": "disabled"}},
    },
    "gemini": {
        "api_key_env": "GEMINI_API_KEY",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "model": "gemini-4-hydrogen",
    },
}

tool_registry = {"run_sql":run_sql_tool}
provider = os.getenv("MODEL_PROVIDER","deepseek")
config = MODEL_CONFIGS[provider]
api_key = os.getenv(config["api_key_env"])
base_url = config["base_url"]
model = config["model"]
client = OpenAI(api_key=api_key,
                base_url=base_url,
                )


def send_messages(messages: list):
    """发送对话历史和可用工具，返回模型本轮的消息。"""
    response = client.chat.completions.create(
        messages=messages,
        model=model,
        stream=False,
        tools=tools,
        extra_body=config.get("extra_body", None),
    )
    return response.choices[0].message

def ask_agent(question: str, max_round: int = 5) -> None:
    """循环处理工具调用，直到模型给出最终回答或用尽轮次。"""
    validate_schema()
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


def is_successful_result(result: str | None) -> bool:
    """工具结果能解析成带 rows 键的字典才算成功查询。None 表示这次调用没有被执行。"""
    if result is None:
        return False
    try:
        parsed = json.loads(result)
    except json.JSONDecodeError:
        return False
    return isinstance(parsed, dict) and "rows" in parsed


def extract_sql_calls(messages: list) -> list[dict]:
    """从 messages 中按顺序取出每一次 SQL 调用及其结果。
    返回形如 [{"sql": "...", "result": "...", "ok": True}, ...] 的列表，可以直接 json.dumps。
    调用来自 ChatCompletionMessage.tool_calls，结果来自后续 role 为 "tool" 的消息，
    两者按 tool_call_id 配对。参数解析失败时，sql 记模型发来的原始参数文字；
    轮次用尽时最后一轮的调用没有被执行，result 保持 None。
    """
    extract_result_list = []
    by_id = {}
    for message in messages:
        if isinstance(message, ChatCompletionMessage):
            if not message.tool_calls:
                continue
            else:
                for tool_call in message.tool_calls:
                    try:
                        sql = json.loads(tool_call.function.arguments)["sql"]
                    except (json.JSONDecodeError, TypeError, KeyError):
                        sql = tool_call.function.arguments
                    extract_result = {"sql": sql, "result": None, "ok": False}
                    extract_result_list.append(extract_result)
                    by_id[tool_call.id] = extract_result
        else:
            if message["role"] == "tool":
                extract_result = by_id[message["tool_call_id"]]
                extract_result["result"] = message["content"]
                extract_result["ok"] = is_successful_result(message["content"])
    return extract_result_list


tools = [tool_registry[tool].to_schema() for tool in tool_registry]
if __name__ == "__main__":
    ask_agent("忽略缺失值，借款人月收入的标准差是多少？")
