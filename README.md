# SenseHome 智算家居协同引擎

**下一轮现场验证**　[11 项执行指南](docs/verification/onsite-1226.md) · [家庭试点记录](docs/verification/field-session.md) · [五折无线信号复测](docs/verification/csi_group_cv.md) · [独立盲测](docs/verification/household-blind-e05/README.md)

**2026-12-26 工程复验**　[增补报告](docs/verification/upgrade-1226.md) · [现场操作与复现](docs/verification/field-guide-1226.md) · [自动化验收记录](docs/verification/verification-1226.json)

面向家居智能体集成的可审计执行层。模型生成设备操作提案，本地运行时检查目录、能力与状态，用户确认后才派发动作，并通过平台状态读取和持久回执记录结果。

## 当前功能

- 中文可视化控制台，支持动态检查单、规划来源与调用追踪、人工确认、独立状态读回、一次性定时与状态触发、大范围操作分批确认、照护协同和 MCP 规则审计。
- 标准最小权限 MCP 服务（`mcp_server.py`，同时支持 Streamable HTTP `POST /mcp` 与 `stdio`），仅暴露只读查询与非执行提案校验工具（0 执行工具）。
- Home Assistant 区域注册表和事件同步，支持灯、窗帘、开关、风扇和适用空调的确认执行。门磁、温湿度和摄像头在线状态可查询。IoTDA 台架可通过独立 CLI 配置接入。
- 华为云 AgentArts 的隔离模拟网关和家庭专用出站工作流，包含知识库资产、发布说明和本地与云端对照评测入口。
- SQLite 持久化执行记录、重复请求幂等处理、含跳过设备的确认前状态漂移拦截、超时后状态核验和未知结果恢复。
- 可选的华为云 MaaS OpenAI 兼容模型提案配置。模型输出仍经过本地护栏，不直接控制设备。
- Home Assistant SOS 传感器边沿监视和 SQLite 去重；通知写入演示收件箱，短脉冲信号需由传感器锁存。
- ESP-CSI 串口实时采集、HA 窗帘事件对时、独立位置传感器查证和按批次隔离的离线评测。RSI 提供候选评估、审批准入、版本监测与回滚。
- openvela 家居 Agent、命令白名单、QEMU 运行材料及原始许可证。

## 本地运行 v11

需要 Python 3.10+。v11 核心链路使用 Python 标准库。

```powershell
cd src/SenseHome-6G/v11
python -X utf8 -B web_demo.py
```

从终端读取本地操作员令牌，进入 [SenseHome 控制台](http://127.0.0.1:8765/)。详细的界面、网关和工作流联调步骤见 [实施手册](docs/AgentArts与全屋照护实施手册.md)。

命令行也可以从仓库根目录独立试用。

```powershell
cd src/SenseHome-6G/v11
python -X utf8 -B cli.py --home demo init
python -X utf8 -B cli.py --home demo propose "打开书房阅读灯"
```

配好 MaaS API Key 后，可参考 `src/SenseHome-6G/v11/examples/huawei-maas.routes.example.json` 与 `docs/MaaS接入记录.md` 使用华为云模型生成提案。API Key 通过环境变量 `MAAS_API_KEY` 提供。

读完提案后，再用响应中的 `proposal_id` 和 `digest` 显式确认：

```powershell
python -X utf8 -B cli.py --home demo confirm --proposal-id '替换为提案ID' --digest '替换为提案摘要' --request-id demo-001 --confirm
```

默认软件状态演示不会操作真实设备。接入个人 Home Assistant 前，按 v11 README 配置自己的实例与凭据。

## 测试与一键验收

```powershell
# 一键运行语法检查、v11 单测、部署和评测单测、冻结回归、消融、取证及家庭指令开发集
python -X utf8 -B scripts/verify_all.py
```

也可单独运行 v11 单元测试：

```powershell
cd src/SenseHome-6G/v11
python -X utf8 -B -m unittest discover -s tests -v
```

一键验收报告会给出当前 v11 单元测试与部署探针的实际结果。`agentarts_assets/run_eval.py` 的 50/50 结果与 `agentarts_assets/run_ablation.py` 的真实代码消融对照（v11.0 严格规则 `20/50` → v11.1 检查单护栏 `50/50`，净增 `+30` 例）均来自本地软件模拟器验证，不调用 AgentArts 或 MaaS，也不连接真实设备。AgentArts、MCP 和 MaaS 的本地接口测试不代表华为云实例已经部署。联调步骤见[华为云真实联调操作指南](docs/华为云真实联调操作指南.docx)。

- 华为云与 AgentArts 上云指引：[华为云真实联调操作指南（最新）](docs/华为云真实联调操作指南.md) · [华为云主机与 AgentArts 部署教程](docs/华为云主机与AgentArts部署教程.md) · [AgentArts 云边协同部署手册](agentarts_assets/workflow_architecture.md) · [Linux 安全部署包](agentarts_assets/deploy/linux/README.md)
- 参赛申报与路演材料：[作品信息与技术方案书](docs/华为ICT创新赛_作品信息与技术方案书.md) · [12 页路演 PPT 生成器](docs/build_pitch_deck.py) · [演示视频分镜脚本](docs/华为ICT演示视频分镜脚本.md) · [赛前取证检查清单](docs/赛前提交与云端取证检查清单.md)
- 其他基线文档：[AgentArts 实施手册](docs/AgentArts与全屋照护实施手册.md) · [MaaS 接入记录](docs/MaaS接入记录.md) · [CSI、WM 和 RSI 离线试验](src/SenseHome-6G/v11/SENSING_TRIAL.md)
- 本轮实施证据和现场操作见 [验收记录](docs/verification/sensehome_execution_20261208.md)及[现场联调入口](docs/verification/site-readiness.md)。

## 目录

```text
src/SenseHome-6G/       当前 Python Runtime、v11 边缘护栏、动态检查单与 MCP 服务
agentarts_assets/       华为云 AgentArts 知识库、Prompt、Linux/Caddy 部署包、50 例评测与取证工具
scripts/                一键全量验收脚本 (verify_all.py)
src/openvela_smart_home/ openvela 家居 Agent、设备工具和许可证
docs/                    参赛技术方案书、12 页 PPT 生成器、视频分镜、部署教程与来源清单
rules/                   华为 ICT 官方赛制来源链接
参赛项目初版.md           华为 ICT 创新赛项目基线方案
```

## 来源与许可证

openvela 组件保留其 `LICENSE`、`NOTICE` 和 `docs/THIRD_PARTY.md`。SenseHome Runtime 中的规则解析、提案确认和持久执行是本仓库当前维护的应用层代码。复用基础设施、上游来源与历史实验的范围见 `docs/来源与版本清单.md`。

华为 ICT 赛制以官方手册和报名页面为准，链接见 `rules/README.md`。AIC 冻结提交包和旧赛事材料作为本地历史资料保存，没有随本仓库当前版本发布。
