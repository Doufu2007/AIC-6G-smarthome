# SenseHome 云端只读联调 · 2026-12-15

## 适用范围

华为云 AgentArts 控制台试运行，后端为本机独立软件模拟器。所有请求均未附设备快照。状态查询产生的 read_id 由网关随机生成，工作流原样带回，便于核对 [网关摘录](mcp-cloud-20261215.jsonl)。它不是华为云 Trace ID。未验证实体设备、生产 API、收费实例、APM 或 AOM。控制台结果为人工观察摘要。

## 返回值修复

旧节点声明 content 数组，原返回包在工具端成功但代码节点记录 null。只改提示词或数组转字符串无法恢复缺失的数据。此次同时加入 outputSchema.observed 字符串、结构化结果与兼容文本封装。旧 M1 的 content 和新建巡检的 observed 均已实测。未单独消融各项改动。

1. 在仓库根目录运行 `python -B agentarts_assets/check_readonly_tunnel.py`，再按[隧道说明](agentarts-mcp-20261215.md)启动临时服务。仅适用于模拟器，保密随机路径。重启后更新 SenseHome-Readonly 的完整 HTTPS 地址，重新安装并确认工具可用。
2. 原生 sensehome_get_device_state 选择 json。M1 的 entity_ids 是七盏灯、门磁与客厅温度，巡检仅门磁与温度。实际 ID 见网关摘录。代码节点输入命名 content，M1 旧绑定引用 content，巡检引用 observed。对应 [Python 函数](../../agentarts_assets/workflow_nodes.py) 复制到代码节点时重命名为 main，输出 observed 类型 String。新建节点若只显示 observed，使用 inspection 函数即可。
3. 大模型输入 query 引用开始节点，observed 引用代码节点。用户提示词为「用户请求：{{query}} 本轮只读MCP返回：{{observed}}」。仅使用本轮读数，缺失时澄清或返回 null，保留 read_id，禁止执行。离家依据 RULE-001 和 RULE-002 生成建议，巡检仅报告点名的状态。结束 result 引用 raw_output。
4. 联合流程将同一 query 顺序传入 inspection-agent 与 care-copilot-agent，分别引用两个 response_content 字符串作为 inspection 与 care，由模型合并到 JSON，顶层复制巡检 read_id 并返回空 actions。两个分支均可看到原请求，照护分支仅负责预案，不能据此认定已发送通知。
5. M2 选择单条路径。离家、单项巡检、照护分别交给专业工作流。巡检和 SOS 预案同时出现时选择联合流程。该机制只覆盖指定组合。提交子工作流后应检查父级版本绑定，必要时移除旧绑定再重新添加。只提交版本，关闭同步部署。

## 控制台观察

| 入口 | 版本 ID | 结果 |
| --- | --- | --- |
| SenseHome-M1 v1.1.0 | 1797306992129 | af9f72293c 书房阳台已关、保留客厅，16.03 秒。edc85116e5 卧室厨房已关、保留书房 |
| inspection-agent v1.1.0 | 1797307213128 | 5b56ac3783 门磁 off、温度 24，9.87 秒 |
| care-copilot-agent v1.0.0 | 1797304054349 | M2 演练返回 SOP-001 至 SOP-003，未触发通知 |
| M2 分派离家、巡检 | 分别引用上述 M1 和巡检 | 97826f8a7f、10c9793361，调用详情分别显示 SenseHome-M1 和 inspection-agent |
| SenseHome-Inspection-Care v1.0.0 | 1797307596409 | 6a8c262155。巡检 9.33 秒、照护 7.47 秒、汇总 34.91 秒，全程 51.76 秒 |
| SenseHome-M2 v1.1.0 总入口 | 调用联合流程 1797307596409 | a2ab05cc17，意图识别 2.73 秒，联合流程 59.59 秒 |

## 总入口复测

输入「帮我查一下入户门关了没、客厅多少度，另外也讲讲 SOS 超时没人确认时的照护预案。仅演练，不通知家属，不控制设备。」

控制台链路为 LLM 意图识别 → SenseHome-Inspection-Care。最终 JSON 的顶层和 inspection.read_id 与网关一致。inspection 返回门磁 off、温度 24，care 返回 SOP-001、SOP-002、SOP-003。照护子流程自身没有设备工具，也会提示无法确认设备状态，读数以 inspection 为准。控制台有代码块格式，未验证生产 API 原始输出是否可直接解析。顶层及照护 actions 为空。七次记录的写入计数均为零。全部灯均已关闭，未验证亮灯时的关灯提案或真实派发。

本次为提交版本前的控制台试运行。三条单独分派在新增联合路径前分别测试，最终四路配置验证了复合请求。未开启同步部署。
