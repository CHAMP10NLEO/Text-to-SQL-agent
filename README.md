# Text-to-SQL 数据分析 Agent

[![License: MITNC-1.1](https://img.shields.io/badge/License-MITNC--1.1-red.svg)](https://github.com/the-shop/mitnc/blob/v1.1/LICENSE)

基于开源小模型 **`qwen2.5-coder:7b`**（Ollama 本地部署）/ **`Qwen/Qwen2.5-7B-Instruct`**（硅基流动云端API平台）构建的垂直域数据分析 Agent，融合 **SQL AST 安全沙箱**、**报错自愈循环（Reflection）**、**FastAPI SSE 流式后端**、**TTL 查询缓存**、**全链路可观测日志** 与 **Streamlit 可视化前端**，并通过 **32 题分层评测集** 完成完整的 Prompt 迭代与评测驱动优化。

## 核心亮点

- **可控的自愈 Agent 闭环**：动态抽取 Schema / 外键 / 样例数据，结构化 JSON 输出 SQL，遇到语法错误、校验失败或执行报错时自动将上下文回传模型重写重试（最多 3 轮）。
- **纵深 SQL 安全沙箱**：基于 `sqlglot` AST 静态解析强制单语句与只读白名单（拦截 `DROP/DELETE/UPDATE/INSERT/ALTER` 等），缺失 `LIMIT` 自动追加 `LIMIT 100`；叠加 SQLite `?mode=ro` 物理只读连接与 `set_progress_handler` 超时中断。
- **工程化后端架构**：FastAPI + SSE（Server-Sent Events）实时推送分析与自愈状态；线程安全 `TTLCache` 缓存高频查询（上传新 CSV 时自动失效防脏读）；每次请求分配 `trace_id` 记录耗时、重试与 Token 消耗至 `logs/traces.jsonl`。
- **评测驱动的 Prompt 迭代**：自建 32 题分层评测集（单表 / 多表 JOIN / 时间与 Top-N / 恶意对抗），完成 `Baseline → V1 → V2 → V3` 控制变量实验，定位并修复了无效重试 Bug 与规则过度泛化问题。

## 系统架构

```mermaid
flowchart LR
    UI["Streamlit 前端\n(Plotly 图表 / CSV 上传)"] -->|POST /api/chat/stream SSE| API["FastAPI 后端"]
    API --> Cache["TTLCache 查询缓存"]
    API --> Trace["Trace 日志 (JSONL)"]
    API --> Agent["TextToSQLAgent\n(自愈循环 + Prompt V3)"]
    Agent --> LLM["Ollama\n(qwen2.5-coder:7b)/\n硅基流动云端API平台\n（Qwen/Qwen2.5-7B-Instruct）"]
    Agent --> Guard["sqlglot AST 安全沙箱"]
    Guard --> DB["SQLite 只读执行器\n(?mode=ro + 超时中断)"]
```

## 评测结果（`qwen2.5-coder:7b`，32 题分层评测集）

| 实验版本 | 可执行 SQL 率 | 执行准确率 (EX) | 自愈挽回题数 | 安全拦截率 | 平均耗时 (s) | 平均尝试次数 | 总 Token |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Baseline（无 Few-Shot / 无自愈） | 92.3% | **76.9%** | 0 | 66.7% | 2.21 | 1.00 | 16,216 |
| Optimized-V1（修 Bug 前，存在无效重试） | 96.2% | 84.6% | 25* | 100.0% | 4.06 | 2.62 | 59,071 |
| Optimized-V1（修复 `break` Bug 后基线） | 100.0% | **92.3%** | 3 | 100.0% | **1.14** | 1.09 | 22,255 |
| Optimized-V2（增强聚合规则，出现 J06 退化） | 100.0% | 92.3% | 2 | 100.0% | 1.39 | 1.06 | 34,135 |
| **Optimized-V3（收紧分组边界 + 防误分组）** | **100.0%** | **96.2%** | **3** | **100.0%** | **1.27** | **1.09** | 42,279 |

> \* 注：评测分析发现首版循环遗漏 `break` 导致成功后仍重复调用模型；修复后耗时降低 **71.9%**（4.06s → 1.14s），Token 消耗减少 **62.3%**。V2 引入规则后成功攻克两阶段聚合题 `J10`，但过度泛化导致 `J06` 误分组退化；V3 精准收紧规则边界后，EX 从 `76.9%`（Baseline）提升至 **`96.2%`（+19.3%）**。

## 快速启动

### 方式一：在线体验（推荐）

浏览器访问`text2sql.asia`或`www.text2sql.asia`

### 方式二：本地开发运行

```powershell
# 1. 安装依赖（确保本地 Ollama 已启动并拉取 qwen2.5-coder:7b）
uv sync

# 2. 复制环境变量配置
Copy-Item .env.example .env

# 3. 运行单元测试
uv run pytest -v

# 4. 启动 FastAPI 后端（终端 1）
uv run uvicorn my_agent.api.app:app --reload --port 8000

# 5. 启动 Streamlit 前端（终端 2）
uv run streamlit run src/my_agent/ui/streamlit_app.py
```

访问地址：

- 可视化前端：`http://localhost:8501`
- 后端 Swagger 文档：`http://localhost:8000/docs`

### 方式三：Docker Compose 一键启动

```powershell
docker compose up --build -d
```

### 运行评测集

```powershell
uv run python eval/run_eval.py --mode both --prompt-version v3 --tag final
uv run python eval/compare_reports.py --old eval/details_v1_fixed.json --new eval/details_v3.json
```

## 项目结构

```text
my_agent/
├── src/my_agent/
│   ├── agent/core.py            # Text-to-SQL 自愈循环与流式事件生成器
│   ├── api/app.py               # FastAPI + SSE 流式接口 / CSV 上传 / 健康检查
│   ├── cache/query_cache.py     # 线程安全 TTLCache 查询缓存
│   ├── db/init_sample_db.py     # SQLModel 建表与仿真电商数据初始化
│   ├── db/executor.py           # SQLite 只读执行器、超时控制与 Schema 抽取
│   ├── observability/logger.py  # trace_id 结构化 JSONL 日志
│   ├── security/sql_guard.py    # sqlglot AST 静态安全校验与 LIMIT 注入
│   └── ui/streamlit_app.py      # Streamlit 交互界面与 Plotly 自动图表
├── eval/                        # 32 题分层评测集、对比脚本与迭代报告
├── tests/                       # sql_guard 与 FastAPI 接口单元测试
├── Dockerfile
└── docker-compose.yml
```

## 开源协议

本项目采用 **[MITNC-1.1](https://github.com/the-shop/mitnc)** 协议：

- 保留 MIT 风格的广泛使用权（使用、复制、修改、合并、发布、分发、再许可与销售）；
- 对「先利用公开知识训练、再限制公众获取研究成果」的 AI 实验室保留全部权利（含文本与数据挖掘权，EU 2019/790 Art. 4(3)）；
- 个人、初创公司、普通企业与研究机构可自由使用，商业使用、fork 与转售均不受限；
- 属于 source-available 协议，并非 OSI 开源协议。
