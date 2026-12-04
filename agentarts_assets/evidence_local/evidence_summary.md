# SenseHome 赛题 2 证据留存摘要

- 采集时间（UTC）：`2026-12-04T13:48:10.835648+00:00`
- 运行模式：`local_software_demo`
- 是否调用真实 AgentArts：`False`
- 是否连接实体家电：`False`
- MCP 安全边界：`{"read_only_tools": 5, "proposal_only_tools": 1, "actuator_execution_tools": 0, "confirm_exposed": false, "transport": ["streamable-http (/mcp)", "stdio (mcp_server.py)"]}`

| 编号 | 场景 | 结果 | 关键追踪标识 |
| :--- | :--- | :---: | :--- |
| `EVIDENCE-01` | 复合离家动态检查单 + 显式确认读回 + 幂等防重 | **PASS** | `proposal=fe563fef52a7` |
| `EVIDENCE-02` | 家庭约定 RAG 检查（全灭态零动作只读报告） | **PASS** | `read_only_report` |
| `EVIDENCE-03` | 确认前跳过灯状态漂移拦截（旧提案自动作废） | **PASS** | `proposal=494c17270461` |
| `EVIDENCE-04` | 边缘护栏拦截云端幻觉越权（保留客厅保护） | **PASS** | `code=guardrail_exclusion_blocked` |
| `EVIDENCE-05` | 隐私分层本地旁路（零上云且保留原句审计） | **PASS** | `awaiting_confirmation` |
| `EVIDENCE-06` | 居家照护 SOS 触发、SOP 研判与家属确认闭环 | **PASS** | `sos=ev_sos_bedroom_01` |
