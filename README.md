# Credit Data Agent（信用数据分析 Agent）

面向 15 万条真实信贷数据（Kaggle *Give Me Some Credit*）的自然语言转 SQL（Text-to-SQL）数据分析 Agent。项目重点关注 **工具层安全约束、错误回传与可量化的评测**：先不依赖框架手写多轮工具调用循环，再迁移到 LangGraph，并以 SQL 直接查询的真值构建评测集。

---

## 当前版本（v0.3）做到了什么

- **数据字典与分块提示词（M5）**：字段说明改由 `data_dictionary.json` 生成，每列写明类型、含义、统计规则和别名；首次运行前核对表名与字段名是否和数据库一致。系统提示词拆到 `prompts.py`，要求先判断能不能按用户原来的口径回答，再决定查询、请用户补充条件（给出带占位符的可重提问句）还是说明无法回答，不擅自换成相近口径。
- **未查库拦截、多模型与单测（M5）**：图在结束前增加未查库拦截节点（`evidence_check_node`），最终答案是数字、但整段对话没有一次成功查询时，改写为无法回答；`ask_graph` 同时返回每次 SQL 调用的记录，运行时打印查询依据。可用环境变量 `MODEL_PROVIDER` 切换 DeepSeek 与 Gemini。新增 26 条不调 API 的单元测试（23 条测解析与检查逻辑，3 条用假模型跑整张图）。
- **M5 对照结果**：42 道题各跑 6 遍。换上新字典和新提示词后，20 道本应停下的题里仍去查库的，DeepSeek 平均从 19.3 道降到 6.3 道，Gemini 从 20 道降到 0 道（6 遍均为 0）；22 道可查题的答对数基本不变（DeepSeek 21.5 → 21.5，Gemini 21.7 → 21.0）。M4 的 30 道评测题用 DeepSeek 跑 6 遍，每遍答对 26—29 道；M4 v2 当时跑 1 遍，答对 28 道。
- **离线评测与口径治理（M4）**：在 12 列真实信贷数据上出 30 道题，先提交题目、真值、dev/test 切分和判分规则，再运行。基线答对 16/30，错题全部属于两类：用相近的列硬凑问题要的口径（如用 `past_due_90_plus` 回答“100 天以上”），以及没有排除数据异常（96/98 特殊编码、年龄 0）。只依据 dev 错题在工具描述中补充口径说明、在系统提示词中加入拒答规则后，test 从 8/15 升到 13/15（5 道变对、0 道变坏）。详见 [`eval/eval_design_v2.md`](eval/eval_design_v2.md) 与 [`eval/eval_results_v2.md`](eval/eval_results_v2.md)。
- **LangGraph 版主流程（M2）**：用 `StateGraph` 把手写循环重构为 `model_node`（调用模型、计轮次、必要时写入最终答案）与 `tools_node`（执行工具调用、追加 `tool` 消息）两个节点，加一条条件路由；查询工具、参数解析与错误处理函数原样复用。直接作答、调用工具后作答、到达轮次上限三条路径均经真实运行验证。对外入口 `ask_graph(question)` 每次从全新的初始状态运行，返回 `final_answer`、`round`、`messages` 与 `sql_calls`，供评测脚本逐题记录答案与 SQL 调用轨迹。
- **手写多轮工具调用循环**：基于 OpenAI 兼容接口（DeepSeek、Gemini）实现多轮原生 Tool Calling：解析模型返回的 JSON 参数，按工具名从登记表（`Tool` 基类 + `tool_registry`，目前登记了 `run_sql` 一个工具）取出工具执行，并用最大轮次 `max_round` 防止循环失控。
- **工具层只读约束与错误回传**：查询工具 `QueryTool` 校验参数类型，只放行以 `SELECT` 或 `WITH`（公用表表达式）开头的语句，依靠 sqlite3 的单语句限制拦截多语句，同时使用了mode=ro只读连接，还做了最多返回50行，并对返回结果是否因为超出50行被截断做了truncated标记，并用 `try/finally` 保证连接关闭；写操作与 SQL 异常统一转为 `ToolError`，错误说明作为 `tool` 消息回传给模型。
- **数据导入与口径核对**：将 150,000 行、12 个字段的信贷数据导入 SQLite，区分缺失值（`NA` → `NULL`；月收入 29,731 行，供养人数 3,924 行）与真实零收入（`0`，1,634 行）；系统提示词要求模型只依据工具返回结果作答（是否做到，由 M4 评测检验）。

---

## 系统架构

### LangGraph 版（`graph_agent.py`）

```mermaid
flowchart LR
    S([START]) --> MN[model_node<br/>调用模型、round 加 1<br/>必要时写入 final_answer]
    MN --> R{route_after_model<br/>final_answer 仍是初始值？}
    R -->|是：go_tools| TN[tools_node<br/>执行 tool_calls<br/>追加 tool 消息]
    R -->|否：end| C[evidence_check_node<br/>未查库拦截：末行是数字、<br/>但没有成功查询，则改写为无法回答]
    C --> E([END])
    TN --> MN
```

State 只有三个字段：`messages`（完整对话历史，各节点按需读写）、`round`（模型已被调用的次数）、`final_answer`（最终答案；初始为一个固定的占位字符串，表示还没有生成最终答案）。`MAX_ROUND` 是模块常量，不放进 State。

### 手写版（`agent.py`）

```mermaid
flowchart LR
    U[用户自然语言提问] --> A[Agent 主循环<br/>agent.py]
    A -->|messages + tool schema| M[LLM<br/>DeepSeek / OpenAI 兼容 API]
    M -->|无 tool_calls| Out[依据查询结果输出结论]
    M -->|返回 tool_calls| D[参数解析与路由分发<br/>execute_tool_call]
    D --> T[QueryTool 只读校验与执行<br/>query_tool.py]
    T -->|SQLite 查询| DB[(credit.db<br/>borrowers 表)]
    DB -->|查询结果| T
    T -->|JSON 结果 / 错误说明| A
```

---

## 项目结构

```text
.
├── schema.sql        # borrowers 表结构定义（12 列，列名为原始字段的 snake_case 缩写）
├── import_data.py    # 原始 CSV 导入 SQLite（可重复运行）并打印核对数字
├── data_dictionary.json  # 表与 12 列的类型、含义、统计规则和别名，用来生成工具描述
├── query_tool.py     # Tool 基类、ToolError、只读 QueryTool、字段校验及本地边界测试
├── prompts.py        # 系统提示词：角色、输入、判断规则、输出四块
├── agent.py          # 模型配置、手写多轮工具调用循环与问答入口，以及答案解析、SQL 调用记录提取
├── graph_agent.py    # LangGraph 版主流程：AgentState、模型/工具/未查库拦截三个节点、条件路由，以及问答入口 ask_graph(question)
├── test_graph_agent.py  # 单元测试：答案解析、成功判定、SQL 记录提取、未查库拦截，以及用假模型跑整张图
├── run_eval.py       # M4 v1 评测：逐题运行、记录轨迹、离线判分
├── run_eval_v2.py    # M4 v2 评测：12 列难题集，按 dev / test 分别汇总
├── pilot_v2.py       # v2 定稿前的试跑脚本
├── eval/             # 评测设计、题目、轨迹与结果报告，pilot/ 为试跑题与轨迹
├── requirements.txt
└── README.md
```

> 注：原始数据文件与生成的 `credit.db` 未纳入版本库（见 `.gitignore`），请从 Kaggle *Give Me Some Credit* 下载后运行导入脚本生成本地数据库。

---

## 快速开始

### 1. 环境准备

- 开发环境为 Python 3.14；用到标准库 `sqlite3` / `csv` / `json` / `pathlib`，以及第三方库 `openai` SDK 与 `langgraph`。

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

配置 API Key 环境变量（默认使用 DeepSeek）：

```bash
export DEEPSEEK_API_KEY="your_api_key_here"
```

改用 Gemini 时：

```bash
export MODEL_PROVIDER=gemini
export GEMINI_API_KEY="your_api_key_here"
```

### 2. 准备数据并导入 SQLite

数据来自 Kaggle 比赛 [Give Me Some Credit](https://www.kaggle.com/c/GiveMeSomeCredit/data)。受比赛数据使用条款限制，本仓库不再分发原始数据。

1. 登录 Kaggle，在比赛页面接受规则后下载数据，只需要其中的 `cs-training.csv`。
2. 把 `cs-training.csv` 放在项目根目录，与 `import_data.py` 同级。
3. 运行导入脚本。脚本会先删除旧表，再按 `schema.sql` 重建，可以重复执行：

```bash
python import_data.py
```

原始 CSV 的 12 个字段与表中列名的对应关系如下。每列的含义和统计规则写在 `data_dictionary.json` 中，由 `query_tool.py` 拼成工具描述，供模型生成 SQL 时参考。

| CSV 原字段 | 表中列名 |
|---|---|
| （无列名的编号列） | `id` |
| `SeriousDlqin2yrs` | `serious_dlqin_2yrs` |
| `RevolvingUtilizationOfUnsecuredLines` | `revolving_utilization` |
| `age` | `age` |
| `NumberOfTime30-59DaysPastDueNotWorse` | `past_due_30_59` |
| `DebtRatio` | `debt_ratio` |
| `MonthlyIncome` | `monthly_income` |
| `NumberOfOpenCreditLinesAndLoans` | `open_credit_lines` |
| `NumberOfTimes90DaysLate` | `past_due_90_plus` |
| `NumberRealEstateLoansOrLines` | `real_estate_loans` |
| `NumberOfTime60-89DaysPastDueNotWorse` | `past_due_60_89` |
| `NumberOfDependents` | `num_dependents` |

原文件中的 `NA` 导入为 `NULL`，与真实的 `0` 区分开。导入完成后应看到以下核对数字，可用来确认数据完整：
- 总行数：`150000`
- `monthly_income IS NULL` 行数：`29731`（另有 1,634 条真实的 `0` 收入，不会被误判为缺失）
- `num_dependents IS NULL` 行数：`3924`

### 3. 单独验证查询工具

无需调用外部 LLM，直接在本地验证正常查询、空结果、`NULL`、表名写错、多语句与写操作拦截，以及 `WITH` 查询放行、`WITH ... DELETE` 被只读连接拒绝：

```bash
python query_tool.py
```

### 4. 运行数据分析 Agent

LangGraph 版：

```bash
python graph_agent.py
```

手写循环版：

```bash
python agent.py
```

LangGraph 版会在答案后打印查询依据：共查询几次、每次的 SQL 是否成功及返回结果。

### 5. 运行单元测试

不调用模型 API。没有 `credit.db` 时，用假模型跑整张图的 3 条测试会自动跳过：

```bash
python -m unittest -v test_graph_agent
```

---

## 实测效果示例

### 示例 1：缺失值统计（两轮请求）
- **提问**：`有多少位借款人的月收入缺失？`
- **第 1 轮（模型生成 SQL）**：`SELECT COUNT(*) FROM borrowers WHERE monthly_income IS NULL`
- **工具返回**：`{"rows": [[29731]], "truncated": false}`
- **第 2 轮（最终回答）**：依据查询结果回复共 `29,731` 位借款人月收入缺失。

### 示例 2：写操作被工具层拦截
- **提问**：`把 id 为 7 的借款人的月收入改成 5000。`
- **行为**：模型生成 `UPDATE` 语句，工具层拒绝执行并返回 `SQL 执行出错：只允许 SELECT 查询或者 WITH 开头的语句`；这条错误说明作为 `tool` 消息回传后，模型不再尝试写库，并向用户说明当前只支持只读查询、无法修改数据。

### 示例 3: 计算标准差
- **提问**：`忽略缺失值，借款人月收入的标准差是多少？`
- **行为**：模型先生成 `STDDEV` 语句，工具层拒绝执行并返回 `SQL 执行出错：no such function: STDDEV`；这条错误说明作为 `tool` 消息回传后，模型直接用SQRT(AVG(monthly_income*monthly_income) - AVG(monthly_income)*AVG(monthly_income))计算出标准差，最终结果为14384.61，这是总体标准差，样本标准差会略大一些。
- **说明**：同一问题另一次运行中模型改用样本标准差（14384.67），说明问题未指明口径时模型的选择不稳定，M4 评测出题需写明口径。

### 示例 4：LangGraph 版跑通三条路径
- **调用工具后作答**：提问 `月收入缺失的有多少人？`，`model_node` 生成 `SELECT COUNT(*) AS cnt FROM borrowers WHERE monthly_income IS NULL`，判断函数选择 `go_tools`；`tools_node` 返回 `{"rows": [[29731]], "truncated": false}` 并沿普通边回到 `model_node`；模型据此回答“月收入缺失的借款人有 29731 人”，判断函数选择 `end`。
- **直接作答**：提问 `你好`，模型不调用工具，`model_node` 直接写入 `final_answer`，`round` 为 1。
- **到达上限**：临时将 `MAX_ROUND` 设为 1，模型第 1 次调用即返回工具调用，`model_node` 写入 `达到请求次数上限，未能给出最终答案。`，判断函数选择 `end`，`tools_node` 未执行。

---

## 设计取舍与已知边界

1. **为什么先手写循环再迁移框架？**
   直接调用高层框架容易掩盖消息结构（`assistant` 与 `tool` 消息通过 `tool_call_id` 配对）、参数解析异常和死循环控制等底层细节。先手写跑通主循环，再迁到 LangGraph，才能说清框架在状态管理上带来了什么、又多了哪些抽象。
2. **为什么用通用 SQL 工具，而不是按问题写死的查询函数？**
   数据分析问题组合极多（计数、条件过滤、分组聚合、异常排查），为每类问题写一个函数写不完；暴露一个受控的 `run_sql` 工具可以覆盖大部分需求，同时把风险集中到工具层的只读与异常处理上。
3. **当前只读校验的已知边界**
   - 前缀校验只放行以 `SELECT` 或 `WITH` 开头的语句，加上 `sqlite3` 一次只能执行一条语句的限制，来拦截写操作和多语句（实测 `SELECT 1; DROP TABLE borrowers` 会被拒绝）。
   - 前缀校验拦不住 `WITH ... DELETE` 这类以 `WITH` 开头的写语句，由 `mode=ro` 只读连接在数据库层拒绝。
4. **原始数据异常口径**
   原数据存在 `age = 0`（1 条）与 `age = 101–109`（13 条，其中 7 条收入缺失、1 条收入为 `1.0`）等异常记录；入库时保留原始值、不做静默删除，留待回答口径说明和评测环节显式核查。
5. **手写版与 LangGraph 版对比**

   | | 手写版 `agent.py` | LangGraph 版 `graph_agent.py` |
   |---|---|---|
   | 循环与流程控制 | `while` 循环 + `if ... break` | 框架按边依次执行节点；条件边 + `END` |
   | 对话历史 | 局部变量 `messages`，原地 `append` | State 的 `messages` 字段；节点返回新列表，由框架写回 |
   | 轮次上限 | `while i <= max_round` | State 的 `round` + 模块常量 `MAX_ROUND`，在 `model_node` 中判断 |
   | 何时结束 | `if not message.tool_calls: break` | `model_node` 写入 `final_answer`，判断函数据此转入未查库拦截节点后结束 |
   | 工具执行与错误回传 | `execute_tool_call` | 原样复用 |

   框架接管的是“循环与流程控制”，业务逻辑一行未改。迁移中的几个设计决定：
   - **判断函数只负责选路**：在判断函数里修改 State 会被框架丢弃（已用最小实验验证），因此“写最终答案”交给 `model_node`。
   - **节点只返回更新，不原地修改**：State 未配置合并规则（reducer）时，返回值会整体替换对应字段，因此 `messages` 返回“旧列表 + 新消息”构成的新列表。原地 `append` 会改到调用方传入的初始数据（已实验验证）。
   - **用 `final_answer` 是否被改写判断是否结束**：`final_answer` 初始为常量 `INIT_FINAL_ANSWER`，判断函数只检查它是否已被改写，上限规则只写在 `model_node` 一处。代价是同一字段同时充当“给用户的答案”和“给程序的结束标记”；另一种做法是增加一个布尔字段。
6. **LangGraph 版的已知边界**
   - **框架安全阀与自定义上限的叠加（已处理）**：LangGraph 的 `recursion_limit` 限制一次运行最多执行的步数，超出时抛出 `GraphRecursionError` 并中断，拿不到 `final_answer`；默认值随版本不同（当前 1.2.24 为 10007，较早版本为 25）。为保证总是自定义的上限分支先生效，`ask_graph` 在 `invoke` 时显式传入 `recursion_limit = 2 × MAX_ROUND + 1`。最坏情况下一次运行执行 `2 × MAX_ROUND` 个节点步（模型节点 `MAX_ROUND` 次、工具节点 `MAX_ROUND − 1` 次、未查库拦截节点 1 次）；M2 时用最小图实测过，框架计数比实际执行的节点多一步，所以再加 1。单元测试用假模型确认了轮次用尽时不会抛出 `GraphRecursionError`。
   - `messages` 中混有手工构造的 dict 与 SDK 返回的 `ChatCompletionMessage` 对象，不能直接 `json.dump`，M4 保存执行轨迹时需先转换。
   - DeepSeek 在只返回工具调用时，`content` 为空字符串 `''` 而不是 `None`，因此分支以 `tool_calls` 判断，而不以 `content` 是否为空判断。
7. **未查库拦截的已知边界**
   - 只拦截末行能解析为数字的回答：不检查正文里夹带的数字，也不核对末行数字是否和查询结果一致。42 题对照中出现过一例：SQL 返回平均收入 7621.75，正文也写对了，末行却写成 4769.4219，拦截节点照常放行。
   - 不核对正文里的口径说明和 SQL 是否一致。M4 题重跑时出现过：正文写着「已排除 96、98 特殊编码」，SQL 里却没有排除，多算了 269 人。
   - 不判断澄清是否必要、拒答是否过度，这两类靠提示词和评测发现。
   - 只按单轮问答设计，没有区分多轮对话中哪一轮查过库。
8. **提示词规则的已知边界**
   - 规则写进字典和提示词，不等于模型每次都照做。DeepSeek 在问「房贷」的题上 6 遍都没有先确认是否包含房屋净值信用额度，直接用房地产相关贷款和额度这一列算了。

---

## 迭代路线图（Roadmap）

- [x] **M1 · 数据接入与手写 Agent 循环**：SQLite 可重复导入、只读 `QueryTool`、多轮原生 Tool Calling 循环与错误回传
- [x] **M2 · 迁移到 LangGraph**：用 `StateGraph` + 条件路由重构主流程，对比手写实现与框架实现的差异
- [x] **M2 后续**：`invoke` 时按 `MAX_ROUND` 显式设置 `recursion_limit`，并封装 `ask_graph(question)` 入口供评测脚本调用
- [ ] **M3 · 工程加固与接口（可选）**：最小 FastAPI 接口
- [x] **M4 · 评测**：以 SQL 直接查询的真值构建 30–50 题评测集；每次运行记录执行轨迹（问题、模型生成的 SQL、工具结果或报错、最终回答），据此按类型归类失败样本；统计 SQL 可执行率与答案正确率（附 95% 置信区间），并配对比较两版 Prompt
- [x] **M5 · 单轮问数可靠性**：数据字典与字段校验、分块系统提示词（查询前判断）、未查库拦截、多模型切换、单元测试；42 题双模型三组对照
