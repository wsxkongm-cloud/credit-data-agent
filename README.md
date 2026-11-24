# Credit Data Agent（信用数据分析 Agent）

面向 15 万条真实信贷数据（Kaggle *Give Me Some Credit*）的自然语言转 SQL（Text-to-SQL）数据分析 Agent。项目重点关注 **工具层安全约束、错误回传与可量化的评测**：先不依赖框架手写多轮工具调用循环，再迁移到 LangGraph，并以 SQL 直接查询的真值构建评测集。

---

## 当前版本（v0.1）做到了什么

- **手写多轮工具调用循环**：基于 OpenAI 兼容接口（DeepSeek API）实现多轮原生 Tool Calling：解析模型返回的 JSON 参数，按工具名从登记表（`Tool` 基类 + `tool_registry`，目前登记了 `run_sql` 一个工具）取出工具执行，并用最大轮次 `max_round` 防止循环失控。
- **工具层只读约束与错误回传**：查询工具 `QueryTool` 校验参数类型，只放行以 `SELECT` 开头的语句，依靠 sqlite3 的单语句限制拦截多语句，同时使用了mode=ro只读连接，还做了最多返回50行，并对返回结果是否因为超出50行被截断做了truncated标记，并用 `try/finally` 保证连接关闭；写操作与 SQL 异常统一转为 `ToolError`，错误说明作为 `tool` 消息回传给模型。
- **数据导入与口径核对**：将 150,000 行信贷数据导入 SQLite，区分缺失值（`NA` → `NULL`，29,731 行）与真实零收入（`0`，1,634 行）；系统提示词要求模型只依据工具返回结果作答（是否做到，由 M4 评测检验）。

---

## 系统架构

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
├── schema.sql        # borrowers 表结构定义（id, age, monthly_income）
├── import_data.py    # 原始 CSV 导入 SQLite（可重复运行）并打印核对数字
├── query_tool.py     # Tool 基类、ToolError、只读 QueryTool 及本地边界测试
├── agent.py          # 手写多轮工具调用循环与问答入口
├── requirements.txt
└── README.md
```

> 注：原始数据文件与生成的 `credit.db` 未纳入版本库（见 `.gitignore`），请从 Kaggle *Give Me Some Credit* 下载后运行导入脚本生成本地数据库。

---

## 快速开始

### 1. 环境准备

- 开发环境为 Python 3.14；只用到标准库 `sqlite3` / `csv` / `json` / `pathlib` 与 `openai` SDK。

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

配置 API Key 环境变量（以 DeepSeek 为例）：

```bash
export DEEPSEEK_API_KEY="your_api_key_here"
```

### 2. 准备数据并导入 SQLite

从 Kaggle 下载 [Give Me Some Credit](https://www.kaggle.com/c/GiveMeSomeCredit/data) 的 `cs-training.csv`并放入项目目录即可。

```bash
python import_data.py
```

应看到的核对数字：
- 总行数：`150000`
- `monthly_income IS NULL` 行数：`29731`（1,634 条真实 `0` 收入不被误判为缺失）

### 3. 单独验证查询工具

无需调用外部 LLM，直接在本地验证正常查询、空结果、`NULL`、表名写错、多语句与写操作拦截：

```bash
python query_tool.py
```

### 4. 运行数据分析 Agent

```bash
python agent.py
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
- **行为**：模型生成 `UPDATE` 语句，工具层拒绝执行并返回 `SQL 执行出错：只允许 SELECT 查询语句`；这条错误说明作为 `tool` 消息回传后，模型不再尝试写库，并向用户说明当前只支持只读查询、无法修改数据。

### 示例 3: 计算标准差
- **提问**：`忽略缺失值，借款人月收入的标准差是多少？`
- **行为**：模型先生成 `STDDEV` 语句，工具层拒绝执行并返回 `SQL 执行出错：no such function: STDDEV`；这条错误说明作为 `tool` 消息回传后，模型直接用SQRT(AVG(monthly_income*monthly_income) - AVG(monthly_income)*AVG(monthly_income))计算出标准差，最终结果为14384.61，这是总体标准差，样本标准差会略大一些。
- **说明**：同一问题另一次运行中模型改用样本标准差（14384.67），说明问题未指明口径时模型的选择不稳定，M4 评测出题需写明口径。

---

## 设计取舍与已知边界

1. **为什么先手写循环再迁移框架？**
   直接调用高层框架容易掩盖消息结构（`assistant` 与 `tool` 消息通过 `tool_call_id` 配对）、参数解析异常和死循环控制等底层细节。先手写跑通主循环，再迁到 LangGraph，才能说清框架在状态管理上带来了什么、又多了哪些抽象。
2. **为什么用通用 SQL 工具，而不是按问题写死的查询函数？**
   数据分析问题组合极多（计数、条件过滤、分组聚合、异常排查），为每类问题写一个函数写不完；暴露一个受控的 `run_sql` 工具可以覆盖大部分需求，同时把风险集中到工具层的只读与异常处理上。
3. **当前只读校验的已知边界**
   - 目前靠 `lstrip().lower().startswith("select")` 前缀校验，加上 `sqlite3` 一次只能执行一条语句的限制，来拦截写操作和多语句（实测 `SELECT 1; DROP TABLE borrowers` 会被拒绝）。
   - 前缀校验会误拦合法查询：以 `WITH` 开头的 CTE 查询目前会被拒绝。
4. **原始数据异常口径**
   原数据存在 `age = 0`（1 条）与 `age = 101–109`（13 条，其中 7 条收入缺失、1 条收入为 `1.0`）等异常记录；入库时保留原始值、不做静默删除，留待回答口径说明和评测环节显式核查。

---

## 迭代路线图（Roadmap）

- [x] **M1 · 数据接入与手写 Agent 循环**：SQLite 可重复导入、只读 `QueryTool`、多轮原生 Tool Calling 循环与错误回传
- [ ] **M2 · 迁移到 LangGraph**：用 `StateGraph` + 条件路由重构主流程，对比手写实现与框架实现的差异
- [ ] **M3 · 工程加固与接口（可选）**：最小 FastAPI 接口
- [ ] **M4 · 评测**：以 SQL 直接查询的真值构建 30–50 题评测集；每次运行记录执行轨迹（问题、模型生成的 SQL、工具结果或报错、最终回答），据此按类型归类失败样本；统计 SQL 可执行率与答案正确率（附 95% 置信区间），并配对比较两版 Prompt
