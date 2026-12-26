# SenseHome 现场复验与试点手册

适用范围为 2026-12-26 的源码快照。初赛终稿保持原状。[随后补充的现场验证和旧语料来源校正](onsite-1226.md)。以下 PowerShell 命令从仓库根目录执行，输出另存新文件。默认测试不连接家庭设备、云平台或通知接收人。

## 1. 先验证文件和本地测试

```powershell
python -B -X utf8 scripts/snapshot.py --verify
python -B -X utf8 scripts/site_check.py
python -B -X utf8 scripts/verify_all.py
$v = 'src/SenseHome-6G/v11'
python -B -X utf8 "$v/evaluate_composition.py" --baseline-dir baseline-e8d3c01 --output ../semantic-pair.json
python -B -X utf8 "$v/evaluate_household.py" --cases "$v/examples/household_transfer_24.jsonl" --confirm-simulated --output ../transfer.json
```

解压包内含 SNAPSHOT.json、代码、逐文件摘要、测试、历史评测报告和三份语义基线。第一行及 baseline-e8d3c01 仅适用于解压包。在 Git 工作树中省略首行和 --baseline-dir 参数。测试环境为 Windows Python 3.13.7。可选模块及版本记录在清单中，缺少 cryptography 时检查是否跳过 TLS 测试。模型、视频、住户数据、原始云 Trace、密钥、外部研究数据集与历史 Office 文档不在包内。仅建议本地复现，外发前另审查项目及依赖的许可与数据范围。

运行 python -B -X utf8 src/SenseHome-6G/v11/web_demo.py 可启动模拟器，在本机 8765 端口登录。不要将终端令牌发给其他人。

## 2. 单角色与双角色控制实验

使用本机 Qwen2.5-1.5B-Instruct Q4_K_M，GGUF SHA-256 为 6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e。llama.cpp b11010 Windows CPU x64，2 个槽位，4 个线程，总上下文 2048。脚本默认从本机 LocalAppData 下 SenseHome 目录读取模型与二进制，可用 -Model 与 -Llama 指定。脚本只监听回环地址，结束后关闭自己启动的进程。

```powershell
python -B scripts/paired_roles.py --rescore docs/verification/paired_roles_local.json
./scripts/run_role_trial.ps1 -Seed 24459 -Count 48 -OutputPath ../replication.json
```

每条输入提供三个房间快照、两个预案编号和同一请求。单角色一次输出门磁、温度和预案编号，双角色使用相同输入，分别提取设备字段和规则编号，再确定性合并。每种方案合计最多生成 80 token，温度 0。轮换三组执行顺序。准确率按三个字段同时命中计，串并行对比仅变更调度。报告保留原始输出、耗时和用量。单角色对照同时改变了角色和请求数，不是华为云独立多智能体效果。重复语句模板和随机快照不等同独立家庭，McNemar p 值只作配对描述。

## 3. AgentArts 并行与联合

历史记录可用原工作区的联调取证1215 目录离线复核。原始导出含会话信息，不随包交付。

```powershell
python -B scripts/joint_trial.py --archive ../联调取证1215 --rounds 3 --output ../joint-archive.json
```

线上使用前先重新部署团队控制的 AgentArts 运行时，重新核实隔离模拟器 HTTPS 域名、凭据与工具白名单。不可复用已释放的隧道地址。隔离模拟器固定入户门磁 off、客厅温度 24，工具只读。通过受控终端环境注入 AGENTARTS_JOINT_URL 和 AGENTARTS_JOINT_KEY。控制台只在本地模拟器模式显示专用按钮，一次点击产生两次可能计费的调用，45 秒共用预算。任一分支超时或数据缺失均阻止联合结果展示，已在云端运行的请求仍可能产生费用。

以下为另行计费的线上评测入口，仅在授权额度内显式运行。每轮 5 个请求，三组分别为原联合工作流、相同两个子任务串行、相同两个子任务并行。顺序轮换，统一 120 秒预算。每次失败计入分母，成功耗时单列。记录每轮串并行差值，勿直接比较 92.98 秒历史单例。输出的会话摘要须与控制台 Trace 和网关 read_id 再做关联，确认状态、规则、0 写入、唯一读数和实际计费。客户端通过不代表网关无写入。

```powershell
python -B scripts/joint_trial.py --live-isolated --rounds 1 --output ../joint-live.json
```

## 4. 实体灯与独立照度

仅在有授权的专用灯具台架进行。HA 与网关需配置相同灯具、启用控制权限并设好 SENSEHOME_HA_URL、SENSEHOME_HA_TOKEN、SENSEHOME_OPERATOR_KEY，需 websockets 15 至 16。使用独立硬件照度计，不接受从亮度或开关推导的模板。现场先记录设备型号和布置、同步时钟、测量环境光波动并预设变化阈值。以下命令会实际调整一次灯具亮度并重放确认。先保证目标与起始值不同，保持环境光稳定，现场人员在测试后恢复灯具原状态。

```powershell
python -B -X utf8 src/SenseHome-6G/v11/verify_ha_light.py --entity light.study --text 把书房灯调到四成 --target 40 --lux-sensor sensor.study_lux --min-lux-delta 10 --output ../lamp-trial.json
```

须同时留存设备初态、确认前状态、一次派发、重复请求零派发、HA 读回和命令后独立照度变化。未给传感器记为 unrecorded。变化不足记录 inconclusive 并退出 2。传感器离线或缺少数据时即使灯具已变化也要视为未完成核验，先查实物再决定是否重测。相关照度变化本身无法证明因果。虚拟台架必须传 --virtual 并单列。

## 5. 感知与照护

- [SOS 投递、跌倒、中文语音](../../src/SenseHome-6G/v11/CARE_VALIDATION.md)
- [CSI 采集、位置标签和 RSI](../../src/SenseHome-6G/v11/SENSING_TRIAL.md)

核对自有接收端权限和去重协议，仅使用明确登记的 HA SOS 信号。演练事件留在模拟收件箱。记录接收端受理、收件人看到、人工确认三个时间点，分别统计。不得将模拟通知作为实际人员响应记录。住户试点初期只读观察，不因姿态或语音候选触发设备控制。

## 6. 住户与成本

先在取得同意的家庭中以只读任务做试点，记录离家检查、门磁和温度查询、照护演练。每项任务先写下预期结果，独立核对后分类。只在单独授权的台架验证照明。出现非预期派发、通知错人或隐私暴露即停止该现场试验并复核。撤回同意时按住户编号清除对应行并重新汇总。账单按同一计费周期去重分摊，避免将云端汇总费用和按次费用重复相加。

复制 [空模板](pilot.template.csv) 到仓库外私有目录。site 使用 H 加 8 位随机十六进制，trial 使用 T 加 12 位随机十六进制，不使用真实姓名、手机号、设备地址、原始对话、音视频。consent 仅接受 yes。task 可为 inspection、care、joint、lighting、leave、other。outcome 可为 verified、failed、aborted、unknown。latency_ms 是从请求到结果的毫秒数，unsafe_dispatches 填非预期派发次数，tokens 与 billed_cny 用实际用量和逐次账单，缺失留空。fixed-cny 为同周期其余已核算费用，含设备分摊、托管和人工。未传固定成本或账单不全时，完整成本输出 null。每完成任务成本以全部尝试支出除以 verified 数量。

```powershell
python -B scripts/pilot_report.py --csv docs/verification/pilot.template.csv
```

有真实数据后将 --csv 改为私有文件，追加 --fixed-cny 和实际数值。汇总仅保留户数、任务结果、时延、异常派发、用量覆盖与费用。当前模板零住户，无法判断付费意愿、长期可靠性或经济性。
