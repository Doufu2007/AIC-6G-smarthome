# SenseHome 云端取证和现场验收

2026 年 12 月 14 日在软件模拟器复验了「只查入户门磁和客厅温度」。返回门磁和温度两项，边缘派发为零。15 条冒烟用例中只读、控制、澄清各 5 条，均通过本地评测。5 项控制在软件模拟器完成确认、读回和重放。用例参与联调，供验证接口和设备状态，下一轮独立口语使用 E05。[只读取证](e02_readonly_local_20261214.json) · [15 条本地结果](e02_software_smoke_20261214.json) · [E05 交接](household-blind-e05/README.md)

同日还在本机 Home Assistant 2026.11.3 虚拟台架执行了复合离家指令。检查单保留客厅灯，跳过已关闭的阳台灯，读取原生入户门磁，拟关书房灯。确认前派发 0 次，确认派发 1 次，重放派发 0 次。独立 REST 读回通过，台架状态已复原。[HA 本地回执（账户标识已移除）](e02_ha_local_redacted.json)

## E02 华为云取证

以下是 12 月 14 日的历史记录。12 月 15 日已完成[云端联调](production-regression-20261215.md)，随后已撤下临时运行时。

2026 年 12 月 14 日登录华为云后，贵阳一区 AgentArts 控制台和「我的公测」均显示「审批中」。申请于 2026 年 12 月 9 日受理。平台提示审批通过后开放服务。工作流部署、模型及工具 Trace 和真实云端冒烟仍待开通。[AgentArts 控制台](https://console.huaweicloud.com/agentarts/?region=cn-southwest-2#/home/overview)

同日复查了 MCP 网络。本机隔离服务的 `initialize` 返回 HTTP 200。临时公网隧道预检遇到本机代理拒绝连接、随机域名直连解析失败。绕过代理重试后，Cloudflare 可返回临时域名，但至隧道边缘的 7844 连接超时。两次测试均未取得公网 MCP 成功响应。临时隧道已停止。正式取证前，从外部网络验证模拟网关的 HTTPS MCP 工具调用。[网关部署说明](../../docs/华为云主机与AgentArts部署教程.md)

在已发布的 AgentArts 单 Agent 工作流中使用 M0 的网关契约。给隔离的模拟网关设置可从 AgentArts 访问的 HTTPS MCP 地址、工具凭据和可用模型。在相同网关主机的私有环境设置 `AGENTARTS_WORKFLOW_URL`、`AGENTARTS_RUNTIME_KEY` 和 `SENSEHOME_TOOL_KEY`。取证脚本临时启动模拟网关，默认在 loopback 8767 为 MCP 回调服务。如果通过反向代理接入，请让该工作流的工具地址指向临时网关的 `/mcp`，并让代理在实验窗口内转发到同一端口。[部署入口](site-readiness.md#1-先拿到-agentarts-的一条真实只读证据)

```powershell
python -X utf8 -B agentarts_assets/capture_e02_readonly.py --with-agentarts --port 8767 --output e02-agentarts-readonly.json
```

JSON 包含同一次调用的 AgentArts HTTPS 状态、客户端会话 ID、可用的服务方 Trace 标识、云端结构化返回、边缘读回及边缘设备派发计数。脚本还记录本次捕获窗口内隔离网关实际返回的 `sensehome_get_device_state` 结果。云端模式要求两项观测均经 MCP 返回且与边缘读回一致。到控制台用这次会话、服务方 ID 或时间核对模型及实际 MCP 工具调用，导出对应 Trace。把工作流版本、模型 ID、工具调用、两项观测及零派发一起登记。脚本字段 `console_trace_verified` 表示该独立核对仍需完成。

拿到首条 Trace 后，在原生 HA 虚拟台架启动家庭工作流模式验证复合离家，关联 `session_id`、`proposal_id`、`request_id`、独立 HA 读回和重放事件。家庭工作流使用 `AGENTARTS_HOME_WORKFLOW_URL` 与 `AGENTARTS_HOME_RUNTIME_KEY`。工作流收到临时设备引用和能力信息，设备状态由边缘查询，HA 及确认接口留在本机。验收须同时核对 `planning_origin=agentarts_intent`、HTTPS 成功响应和云端会话。[家庭出站工作流](../../agentarts_assets/workflow_architecture.md#五家庭出站工作流)

首条通过后，采用同一预期和初态跑 [15 条冒烟用例](../../agentarts_assets/e02_smoke_cases.jsonl)。在云端工具网关重置对应初态，边缘也以相同台账评估并记录每条是否有成功 Runtime 响应。主表报通过数、失败 ID 和原因，性能测量另以多批运行设计。

## E03 单 Agent 与多 Agent

E02 通过后固定模型及版本、检索材料版本、MCP 工具与返回数据、设备快照、超时和调用预算。每个冻结请求配对进入三个流程，组间独立重置初态，交替执行顺序。记录哪个处理步骤采用了规则回退。

| 流程 | 比较用途 |
| --- | --- |
| 单 Agent 与同一边缘检查单 | 单 Agent 基线 |
| 多 Agent 与同一边缘检查单 | 与第一组比较编排差异 |
| 多 Agent 的边缘检查单前候选 | 用第二组的同一份原始候选作离线判分，测量检查单补齐或拒绝的差异 |

共同指标为整句候选正确率、错误动作及参数、过度澄清和受控执行结果。离线判分记录候选若被采用可能产生的动作。实际派发只走检查单和确认路径。多 Agent 另报路由命中及调用次数。比较时呈现配对变化与各组样本分母。

## E07 以及感知取证

首盏灯接入现场 HA 后记录型号、房间、实体、初始亮度及可调光能力。经正常网页入口请求调光到 40%，观察实物变化，从 HA 读取亮度并统计初次和重复请求的派发。报告 IoTDA 实体接入时，另外记录同一命令的 IoTDA 云端受理、实体 LED 发光和后续 `reported` 上报。

CSI 实采用独立位置传感器做真值，在同一批留出试次上对照有无 CSI。RSI 跨环境验证使用三个独立变化批次，同一批试次配对比较冻结、固定补采与自适应策略，记录启用及回滚决定。已有合成结果可以引用为程序验证。[实物、CSI、RSI 和 IoTDA 验收矩阵](site-acceptance-matrix.md)
