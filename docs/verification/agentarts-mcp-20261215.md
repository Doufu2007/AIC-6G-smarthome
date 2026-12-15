# SenseHome 公网只读联调 · 2026-12-15

> 本文记录早期失败和快照回放。后续已修复返回值，见[云端联调记录](agentarts-cloud-20261215.md)。

## 复现

在仓库根目录运行 `python -B agentarts_assets/check_readonly_tunnel.py`。此检查只访问回环地址，验证门磁 off、温度 24、非白名单调用 403、错误路径 404 及零写入。

在装有 Node.js 和 npx.cmd 的 Windows 上运行 `python -B agentarts_assets/readonly_tunnel.py`。npx 会获取 LocalTunnel 2.0.2。复制脚本输出的完整临时 HTTPS 地址，在 AgentArts 的 Streamable HTTP 服务中配置完整地址。地址仅限临时隔离模拟器，持有者可读取模拟数据，不能用于真实家庭。不要上传该地址。默认运行一小时，--hours 8 可设为八小时。进程重启后需更新云端地址和工作流绑定，见[重连与观测测试](runtime-20261215.md)。临时目录 events.jsonl 在退出时清理。仓库脚本从当日脚本整理而来，日志改存临时目录。

## 观察

[网关摘录](mcp-readonly-20261215.jsonl) 仅含模拟状态，时间为 UTC。以下北京时间按测试顺序对照，未核验跨层请求 ID。

| 时间 | 测试 | 结果 |
| --- | --- | --- |
| 11:18:10 | M0 不提供快照，询问入户门磁和客厅温度 | 控制台返回关闭、24℃，与网关一致。初始隧道随后失效 |
| 11:36:08 | M1 经 LocalTunnel 查询七盏灯及门磁 | 八项均 off，原生工具输出未传给模型 |
| 11:37:36 | 巡检经 LocalTunnel 查询门磁及温度 | off、24，模型未取得读数 |

原生工具为 sensehome_get_device_state，参数 entity_ids 见摘录，response_format 测试过 json 和 markdown。模型 observed 引用 content。额外 HTTP POST 尝试在异常忽略时返回默认 statusCode 0，关闭忽略后两条分支均报 101745。两条草稿已还原至 v1.0.0，未部署实例。下一次应先验证工具输出结构和模型实际输入，再提交和重新绑定子工作流。

## M2 已发布版本回放

手动把上述模拟状态写入请求，tools_used 和 actions 均为空。以下是控制台观察摘要。

- 离家请求要求关闭书房和阳台亮灯，保留客厅，观察入户门。leave-home-agent 跳过 light.reading 和 light.patio，保留 light.living，门磁关闭。
- 巡检请求由 inspection-agent 返回门磁关闭、24℃。
- 同时询问巡检与 SOS 超时演练时，最终由 care-copilot-agent 回答，包含读数和 SOP-001 至 SOP-003。未证实同一请求执行了两个子工作流。

本次验证覆盖公网工具读取和显式快照分派。自动状态传递、跨智能体协作及生产环境调用仍待验证。
