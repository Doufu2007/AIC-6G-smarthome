# SenseHome × 华为云 AgentArts（智果）云边协同部署与编排手册

本手册面向华为 ICT 大赛创新赛（赛题 2），采用**“M0 单 Agent 端到端探针 → M1/M2 多智能体 + 知识库 + 只读 MCP + 边缘安全护栏”**两阶段落地路线，规避多跳 `context` 透传丢失、单工作流僵化与云端越权风险。

---

## 一、架构对比：为什么从 M0 升级为“纯只读工具 + 直返结构化候选”

- **M0 探针阶段**：先发布一个最小 AgentArts 工作流，由 SenseHome 使用 `AGENTARTS_WORKFLOW_URL` 和 `AGENTARTS_RUNTIME_KEY` 发起 HTTPS 请求；工作流按需经 MCP 查询模拟网关，最后返回一个结构化候选 JSON。SenseHome 再解析候选并运行本地护栏。此阶段验证真实 Runtime 鉴权、网络连通、MCP 工具调用和 `AGENTARTS_RESULT_PATH`，不经过 `/api/v1/proposals` HTTP 工具路径。
- **M1/M2 正式参赛架构（强烈推荐）**：
  1. **云端工具采用只读查询边界**：AgentArts 注册本仓库内置的 **Streamable HTTP MCP 端点 `POST /mcp`**（携带 `Authorization: Bearer <SENSEHOME_TOOL_KEY>`）。MCP 提供设备、家庭约定、照护事件、感知状态查询和候选校验，不提供确认或设备执行工具。
  2. **多智能体分工清晰**：
     - **中央路由多智能体（Router）**：按意图分发至 3 个专业子智能体/子工作流：
       - **子 Agent 1 (`leave-home-agent`)**：离家动态检查单与家庭约定控制（绑定知识库 `kb_household_rules.md` + `kb_device_manual.md`，调用子工作流/MCP 查设备实时状态）
       - **子 Agent 2 (`inspection-agent`)**：全屋只读巡检与感知诊断（调用设备状态 + 感知摘要工具，永不输出控制动作）
       - **子 Agent 3 (`care-copilot-agent`)**：居家照护 SOS 应急协同（绑定知识库 `kb_care_sop.md`，只读拉取 SOS 事件与房间环境快照生成处置建议）
  3. **直返结构化候选 JSON（免多跳 `context` 透传）**：AgentArts 结束节点直接返回包含 `result_kind`、`intent_type`、`agent_role`、`actions`、`reason`、`rule_refs`、`checklist` 的 JSON 对象。SenseHome 边缘 `web_demo.py` 收到后，执行**边缘确定性护栏校验**（否定/排除硬拦截、目录与能力核对、传感器实时直采复核、全范围含跳过灯的状态依赖绑定）并签发 30 秒有效期的 SQLite 确认卡。

```mermaid
flowchart LR
    Web["Web 控制台"] -->|"1. 隐私分级(本地拦截不上传)"| Edge["SenseHome v11 边缘网关"]
    Edge -->|"2. 标准请求 + Session ID"| Router["AgentArts 主控多智能体"]
    Router --> A1["离家与场景控制 Agent"]
    Router --> A2["全屋巡检诊断 Agent"]
    Router --> A3["居家照护应急 Agent"]
    A1 & A3 <--> KB["AgentArts 知识库<br/>(家庭约定 + 照护SOP + 设备手册)"]
    A1 & A2 & A3 <-->|"3. 只读 MCP (POST /mcp)"| Edge
    A1 & A2 & A3 -->|"4. 直返结构化候选 + checklist + rule_refs"| Edge
    Edge -->|"5. 边缘护栏复核 + 30s确认卡"| Web
    Web -->|"6. 人工显式确认(Request ID)"| Edge
    Edge -->|"7. 漂移拦截 / SQLite幂等派发 / 独立读回"| Devices["模拟器 / Home Assistant / IoTDA"]
```

---

## 二、准备隔离的公网 HTTPS 演示网关（华为云 ECS / Flexus + Caddy）

> **安全红线**：公网 HTTPS 仅托管独立软件模拟实例（**切勿加 `--ha-url` 暴露家庭真实内网**）。

Ubuntu 24.04 LTS 云主机可直接按 [Linux 部署包](deploy/linux/README.md) 配置 systemd、独立密钥和 Caddy。以下手动步骤仍适用于其他部署环境。

从账号资格、云主机购买到 AgentArts/MaaS 验收的完整步骤见[华为云主机与 AgentArts 部署教程](../docs/华为云主机与AgentArts部署教程.md)。

Linux 部署完成后可运行 [`deploy/linux/verify_gateway.py`](deploy/linux/verify_gateway.py) 做只读 Smoke Test；脚本会检查健康接口、MCP 工具集、模拟器后端和凭据隔离，不会执行设备动作。

1. **启动隔离软件演示网关**（Linux / Windows PowerShell）：
   ```powershell
   Set-Location -LiteralPath 'src/SenseHome-6G/v11'
   $env:SENSEHOME_OPERATOR_KEY = Read-Host '设置网页操作员令牌'
   $env:SENSEHOME_TOOL_KEY = Read-Host '设置 AgentArts 只读工具/MCP 密钥'
   $env:AGENTARTS_TIMEOUT = '60'
   python -X utf8 -B web_demo.py --home demo/cloud_demo --bind 127.0.0.1 --port 8765
   ```
2. **使用 Caddy 一键提供 HTTPS 反向代理**（`/etc/caddy/Caddyfile`）：
   ```caddyfile
   demo.your-domain.com {
       reverse_proxy 127.0.0.1:8765
   }
   ```
3. **验证探针**：从外部设备访问 `https://demo.your-domain.com/healthz`，应返回 `{"status": "ok"}`。
4. **验证标准 MCP 端点**：
   ```powershell
   $headers = @{ Authorization = "Bearer $env:SENSEHOME_TOOL_KEY" }
   $body = '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}'
   Invoke-RestMethod -Uri 'https://demo.your-domain.com/mcp' -Method Post -Headers $headers -ContentType 'application/json' -Body $body
   ```
   确认返回 6 个只读/提案工具且无 `confirm`/`execute` 工具。

---

## 三、华为云 AgentArts 控制台配置步骤

### 步骤 1：配置 MaaS 分级模型（ModelArts Studio）
1. 进入华为云 AgentArts 控制台（如 `西南-贵阳一`）→「管理中心 → 授权管理 → 模型」，开通并鉴权大赛可用 MaaS API Key（注意：正式运行时 API 不能使用控制台免费体验 Token）。
2. **分级模型策略（答辩工程亮点）**：
   - **主控意图路由 / 纯巡检节点**：选用低延迟轻量模型（降低首字与路由耗时）。
   - **离家复合约束推理 / 照护 SOP 研判节点**：选用强推理模型（如 `DeepSeek-V3` / `openPangu` / `Qwen` 旗舰版本），保证中文排除条件、多房间动态筛选和 JSON Schema 严格合规。

### 步骤 2：导入 3 份知识库（RAG）
在 AgentArts「知识库管理」新建知识库 `SenseHome-KB`，上传本目录下的 3 份 Markdown 文件：
- [kb_household_rules.md](kb_household_rules.md)
- [kb_care_sop.md](kb_care_sop.md)
- [kb_device_manual.md](kb_device_manual.md)

按二级标题 `##` 分段并做命中测试：输入“室友还在客厅按平时离家约定检查”，确认 Top-3 召回 `RULE-001`、`RULE-002`、`RULE-003`。

### 步骤 3：接入只读工具（使用 Streamable HTTP MCP）
在 AgentArts「工具 / MCP 管理」注册远程 MCP 服务：
- URL：`https://demo.your-domain.com/mcp`
- 鉴权 Header：`Authorization: Bearer <SENSEHOME_TOOL_KEY>`
- 确认工具清单包含五个只读查询工具与一个非执行候选校验工具：`sensehome_list_devices`、`sensehome_get_device_state`、`sensehome_get_household_rules`、`sensehome_get_care_incidents`、`sensehome_get_sensing_status`、`sensehome_validate_proposal`。

首轮不使用单独的 REST HTTP 节点代替 MCP。部分 REST 路径需要操作员权限，Tool Key 无法访问；MCP 是三个 Agent 共用的受支持工具边界。

### 步骤 4：编排多智能体并部署运行时
1. 按 [prompts/multi_agent_prompts.md](prompts/multi_agent_prompts.md) 配置中央路由、离家、巡检、照护流程与通用设备规划分支。根据当前边缘版本设定输出 schema，在控制台运行各场景校验。
2. 结束节点输出变量命名为 `proposal`（内容为结构化 JSON 对象）。
3. 点击「提交版本 → 部署至实例」，入站鉴权选 `API Key`，并开启**运行数据上报至 APM / AOM**。
4. 将运行时调用 URL 与 API Key 注入本地/云端 `web_demo.py` 环境并重启：
   ```powershell
   $env:AGENTARTS_WORKFLOW_URL = Read-Host '粘贴 AgentArts 运行时 HTTPS 调用地址'
   $env:AGENTARTS_RUNTIME_KEY = Read-Host '输入 AgentArts 运行时 API Key'
   $env:AGENTARTS_RESULT_PATH = 'outputs.proposal'   # 若顶层直接返回 proposal 则设为 proposal
   $env:AGENTARTS_TIMEOUT = '60'
   python -X utf8 -B web_demo.py --home demo/cloud_demo --bind 127.0.0.1 --port 8765
   ```

---

## 四、运行追踪与评测范围
1. **链路追踪关联**　`agentarts.py` 为工作流请求生成 `x-hw-agentarts-session-id`，用于关联 `Proposal ID` 和 `Request ID`。Trace 会另外记录客户端实际收到的 HTTPS 2xx 和服务响应头提供的标识。工作流输出里自报的知识库或工具信息标为模型报告。验收时独立核对 AgentArts 控制台 Trace、检索结果及工具日志，保存响应头标识与本地请求的对应关系。
2. **50 条冻结用例本地功能验证**：
   - [eval_benchmark_50.jsonl](eval_benchmark_50.jsonl) 是可复用的任务输入集；若 AgentArts 控制台当前提供离线评估功能，可导入后独立记录实际模型、工作流与知识库版本及云端结果。
   - 本地 `python -X utf8 -B agentarts_assets/run_eval.py` 使用软件模拟器运行提案护栏和选定确认场景。报告为本地功能回归，不调用 AgentArts/MaaS，不连接物理设备。
   - 脚本不运行传统静态场景或无护栏大模型基线，不得据此汇报三组对照分数或实际错控派发率。云端评测结果应另存，并说明输入、模型版本、部署版本、确认范围与实际调用记录。

## 五、家庭出站工作流

用本机 HA 参数启动时，边缘程序读取独立的 `AGENTARTS_HOME_WORKFLOW_URL`、`AGENTARTS_HOME_RUNTIME_KEY` 和可选的 `AGENTARTS_HOME_RESULT_PATH`。同时配置 URL 和密钥后启用家庭工作流。只配置普通 `AGENTARTS_WORKFLOW_URL` / `AGENTARTS_RUNTIME_KEY` 时，家庭 Web 入口按本地模式运行。家庭与模拟工作流共享 `AGENTARTS_TIMEOUT`。

家用工作流设置为出站 HTTPS。按 [家庭出站工作流提示](prompts/multi_agent_prompts.md#6-家庭出站工作流) 新增字符串输入 `home_context`。候选引用每次生成且仅本次有效，家庭进程在本地持有真实实体映射。输入只包含授权请求所需的范围与能力。执行状态与条件均由边缘读取，家庭局域网的 HA 服务和设备令牌继续留在本机。
