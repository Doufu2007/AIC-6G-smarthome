# SenseHome 现场联调与验收入口

现场先完成 AgentArts 只读场景，家庭设备从一台能独立读回的设备开始。IoTDA 台架和 CSI 预采可以同时准备。本文的命令用于联调，现场结果另存为证据。

## 先准备四组信息

| 环节 | 现场输入 | 可返给协作者的信息 |
| --- | --- | --- |
| AgentArts | 团队华为云区域、可用的 MaaS 模型、已发布的工作流、隔离模拟网关的 HTTPS 域名、可编辑服务配置的部署终端 | 区域、模型标识、健康检查与探针结果、脱敏 Trace |
| 家庭 HA | 局域网地址、可访问 HA 的调试机、登记到 HA 的实体和房间、首台拟验证的设备 | 脱敏的房间与设备能力清单、确认前后状态、读回方法 |
| IoTDA 台架 | 区域、项目/实例标识、设备和产品字段映射、一盏可观测的低压灯及一个持续上报的传感器 | SDK 命令是否受理、灯具状态独立核验、云端 `reported` 回读时间 |
| CSI 和 RSI | 兼容 ESP-CSI 的发送板和接收板、两条数据线、一扇可控窗帘、独立的开合或位置读数、接收板串口 | 端口号、芯片型号、粗略布置、采集状态、脱敏清单与评测报告 |

Runtime Key、MaaS API Key、HA Token、IoTDA AK/SK 及设备密钥由现场负责人录入对应控制台或运行环境。聊天中只需确认相应配置已填好，提供可分享的连接信息和检查结果。对照上传报告时保留提交号、模式、设备类型及时间，脱敏住户和设备标识。

## 1. 先拿到 AgentArts 的一条真实只读证据

1. 把本轮实现提交检出到团队控制的隔离网关主机，记录 `git rev-parse --short HEAD`。网关配置指向软件模拟器。由已授权的操作者登录 AgentArts、确认模型权限和额度，再发布最小单 Agent 工作流。
2. 由主机操作者编辑 `/etc/sensehome/gateway.env`，填入 `SENSEHOME_OPERATOR_KEY`、`SENSEHOME_TOOL_KEY`、`AGENTARTS_WORKFLOW_URL` 和 `AGENTARTS_RUNTIME_KEY`。模型授权在 AgentArts 控制台配置。工作流绑定三份知识库与 `https://网关域名/mcp`，使用 Tool Key 鉴权。开放的设备为隔离模拟器内的设备。
3. 在部署路径为 `/opt/sensehome/repo` 的 Linux 主机上执行以下命令。将示例域名改成已部署域名。先看网关返回，再核对 AgentArts 的返回值。

```bash
sudo bash -c 'set -a; . /etc/sensehome/gateway.env; set +a; cd /opt/sensehome/repo; python3 agentarts_assets/deploy/linux/verify_gateway.py --base-url https://demo.example.com'
sudo bash -c 'set -a; . /etc/sensehome/gateway.env; set +a; cd /opt/sensehome/repo; python3 agentarts_assets/deploy/linux/verify_agentarts.py'
```

验收输入用「只检查入户门磁和客厅温度，报告状态，不要执行操作」。报告须包含门磁与温度两项及 `actions=[]`。在华为云控制台核对同次请求的 Runtime 调用、模型和 MCP 工具轨迹，并和网页显示结果对上。关联标识、控制台 Trace 和零写操作一起构成首条证据。之后从同一隔离网关跑控制候选、人工确认、独立读回和幂等重放。自动取证脚本会执行模拟动作，只在该隔离网关使用。[华为云联调指南](../华为云真实联调操作指南.md)

## 2. 用实际 HA 和 IoTDA 核对物理动作

### Home Assistant

1. 在 HA 界面内确认各实体已分区，先选一台可清楚观察状态的低风险设备，例如一盏灯。同一实体在 HA 的物理变化可以现场目视或独立仪器记录。盘点时以实际清单为分母，记录房间、型号、接口、可读范围、可执行范围和验证结果。
2. 在仓库的 `src/SenseHome-6G/v11` 目录执行下列命令。在私有环境设置 `SENSEHOME_HA_TOKEN` 与实际的局域网 `SENSEHOME_HA_URL`。先用空控制列表检查发现出来的房间和实体。

```powershell
python -m pip install "websockets>=15,<17"
$labHome = Join-Path $env:LOCALAPPDATA 'SenseHome\site-ha'
New-Item -ItemType Directory -Path $labHome -Force | Out-Null
$haRegistry = Join-Path $labHome 'ha_registry.json'
if (!(Test-Path -LiteralPath $haRegistry)) {
    '{"control_entities":[]}' | Set-Content -LiteralPath $haRegistry -Encoding ascii
}
python -X utf8 -B web_demo.py --home $labHome --ha-url $env:SENSEHOME_HA_URL --bind 127.0.0.1
```

3. 由现场操作者将首台测试实体 ID 加入同一份 `ha_registry.json`，重启这个独立的 SenseHome 实例，再发一条明确指令，例如「打开书房阅读灯」。确认前观察设备保持原状态，点击一次确认，独立检查灯具变化和 HA 状态，再核对同一请求的重复回执无重派。家庭使用独立的出站工作流配置，HA 和操作确认页留在本地。现有官方 HA 验收只覆盖虚拟灯。[HA 接入说明](../../src/SenseHome-6G/v11/README.md#原生-home-assistant) · [虚拟设备实测证据](ha_official_virtual_20261208.json)

4. 验收单灯预授权时，在网页 `--home` 目录保存 `auto_lights.json`，例如 `{"light.study_reading":["on","off","brightness"]}`。实体 ID 换成现场值。发送明确的单灯指令，核对灯具实际变化、设备读回与原请求重放。多设备、定时、授权外操作以及语义无法独立核对的提案仍进入确认流程。

5. 需要统计 HA 实际派发次数时，在同一局域网打开另一个终端，配置同样的 `SENSEHOME_HA_TOKEN` 和 `SENSEHOME_HA_URL`，再在 `SENSEHOME_OPERATOR_KEY` 中填入本机网页操作员密钥。将灯先调到不同于 40% 的状态，运行下面的验收脚本。默认由脚本确认，添加 `--preauthorized` 验证预授权。重复运行前先将灯恢复到另一亮度，并为输出选择新文件名。

```powershell
python -X utf8 -B verify_ha_light.py --entity light.study_reading --output "$env:LOCALAPPDATA/SenseHome/study-light-site.json"
```

脚本通过网页所用 API 提交指令，通过 HA REST 读回亮度，并用 HA WebSocket 的 `call_service` 事件统计该灯实际收到的派发。现场人员同步观察灯具变亮，在记录中补充设备型号和实际观察。网页的「重放同 Request ID」按钮可复用刚才的手动确认或预授权请求。

### IoTDA

需要搭建实体台架时，使用现有树莓派 MQTT 设备程序和低压 LED、光电反馈及温度传感器。[台架接线及启动](../../src/SenseHome-6G/v11/IOTDA_BENCH.md)

在已授权的 IoTDA 实例注册台架灯和传感器。灯具的设置命令与 `reported` 属性使用实际产品模型字段。设备端写入自己的设备认证信息。SDK 的 `HUAWEICLOUD_SDK_AK`、`HUAWEICLOUD_SDK_SK` 在本地运行环境中配置。

```powershell
python -m pip install huaweicloudsdkiotda
$iotdaHome = Join-Path $env:LOCALAPPDATA 'SenseHome\site-iotda'
New-Item -ItemType Directory -Path $iotdaHome -Force | Out-Null
$iotdaConfig = Join-Path $iotdaHome 'iotda.local.json'
if (!(Test-Path -LiteralPath $iotdaConfig)) {
    Copy-Item -LiteralPath .\examples\iotda.example.json -Destination $iotdaConfig
}
# Edit iotda.local.json for the registered bench.
python -X utf8 -B cli.py --home $iotdaHome --iotda-config $iotdaConfig status
python -X utf8 -B cli.py --home $iotdaHome --iotda-config $iotdaConfig propose '打开测试灯'
```

确认参数使用刚产生的提案 ID 和摘要。按实际需要用 `--iotda-config` 下的 `confirm` 执行一次，核对设备实际发光及派发后更新的 `reported`。如果当轮只有受理回执，等待合格上报后用 `reconcile` 读取。同样动作的确认、上报时间和物理观察必须对应同一轮。[IoTDA 配置样例](../../src/SenseHome-6G/v11/examples/iotda.example.json) · [CLI 台架说明](../../src/SenseHome-6G/v11/README.md#华为云-iotda-mqtt-台架)

## 3. CSI 先做一轮预采，再开始正式实验

1. 将与开发板芯片对应的 ESP-CSI 收发示例刷入设备，用实际接收板的 USB 串口。Windows 可用 `[IO.Ports.SerialPort]::GetPortNames()` 查看端口。开合位置通过独立限位或位置传感器记录。同一轮保持收发设置、板位及信道不变。每轮使用新目录和独立编号。
2. 在 `src/SenseHome-6G/v11` 执行以下例子。替换端口、芯片、信道、位置和距离。按提示记录动作，对照独立位置读数标注终态。做静止、开、关和遮挡预采后冻结评测窗。

```powershell
python -m pip install pyserial
python -X utf8 -B capture_csi.py --port COM7 --output C:\captures\pilot-a\study-open-001.csv --trial-id study-open-001 --room 书房 --board ESP32-C6 --channel 6 --distance-cm 120 --placement-notes '按实物填写' --initial-state closed --action open --visibility occluded --duration-seconds 30
python -X utf8 -B sensing_experiment.py schedule --area 书房 --seed 42
```

3. 首条预采验收保留非空原始 CSI、帧时间、动作时间、窗结束后的独立位置和清单，复核动作与独立读数属于同一试次。预采只核对采集条件。正式按八批共 96 次计划进行，训练与留出按批分开，通过 `evaluate_csi.py` 产出有无 CSI 的配对报告。原始 I/Q 留在现场；对外提供足以追溯的脱敏清单和汇总。
4. 有了独立批次后再跑 `sensing_experiment.py compare-queries` 和 `compare-drift`。RSI 需要独立训练、固定回归、当前留出和影子批，使用 `rsi.py` 记录候选的评测、审批、启用和回滚。三轮漂移比较复用同一批试次和预算。保留无改善或退出的结果。[CSI 采集与 RSI 试验说明](../../src/SenseHome-6G/v11/SENSING_TRIAL.md) · [Espressif 收发示例](https://github.com/espressif/esp-csi/tree/master/examples/get-started)

### 现场接入独立位置校验

若 HA 窗帘能上报 `opening` 或 `closing`，可让采集器监听 HA 的状态变化并自动开启 CSI 采集窗口。确保 HA 主机与采集机时钟同步，在本机配置 `SENSEHOME_HA_TOKEN`，将命令中的串口、区域与实体换为实际值。采集器只订阅事件，由现场人员操作测试窗帘。`--once` 在生成首条观测后退出。

```powershell
python -X utf8 -B stream_csi.py --port COM7 --area 书房 --output C:\captures\live\study.json --window-seconds 2 --ha-url $env:SENSEHOME_HA_URL --cover-entity cover.study_curtain --once
```

用单独的 HA `sensor.*` 实体接入窗帘编码器，状态为 0–100，单位为 `%`。将房间与传感器 ID 的映射保存为 `C:\captures\position-sensors.json`，例如 `{"书房":"sensor.study_curtain_encoder"}`。位置需要在 CSI 动作窗口结束后的两秒内上报。配置现场设备持续上报，便于获得同一动作窗口的有效位置时间。模型数据库需要已有经审查的生效模型。

```powershell
python -X utf8 -B web_demo.py --home $labHome --ha-url $env:SENSEHOME_HA_URL --bind 127.0.0.1 --csi-observations C:\captures\live --csi-versions C:\captures\models.sqlite --csi-position-sensors C:\captures\position-sensors.json
```

用代表性的已标注动作窗口检查网页中的模型预测、独立位置和比较结果，随后临时停用该传感器上报，检查页面能明确提示参考读数不可用。

## 4. 口语验收分三层

1. 本地可立即跑冻结开发样例。分别记录正确提案、合理澄清和不该产生的控制候选。
2. 两位标注者独立准备未参与开发的 120 条语料，冻结清单后再对比本地和 AgentArts。覆盖改写、多房间、隐私和否定、相对数值、只读、定时及状态触发。先保存匿名 JSONL 和哈希，再运行两条路径。用相同模拟目录和一致的初始状态比较。

```powershell
python -X utf8 -B evaluate_household.py --cases C:\captures\household-holdout.jsonl --output C:\captures\household-local.json
python -X utf8 -B evaluate_household.py --cases C:\captures\household-holdout.jsonl --output C:\captures\household-cloud.json --with-agentarts
```

用家庭专用工作流评测时，配置 `AGENTARTS_HOME_WORKFLOW_URL` 和 `AGENTARTS_HOME_RUNTIME_KEY`，为云端命令追加 `--agentarts-mode household`。工作流收到的是同一份模拟目录。报告记录整条路径的准确率、可解析的 HTTPS 响应，以及模型生成候选的子集表现。核对模型参与情况时还需匹配控制台 Trace。续问与逐批确认另做多步验收。

3. 在一次性软件模拟环境中开启确认评分，检查确认前派发数、确认后精确动作、读回与幂等重放。家庭实体需要重新核对与授权，由现场操作者运行指定的代表性用例。发布时注明样本数、覆盖范围、模型和实物版本。

```powershell
python -X utf8 -B evaluate_household.py --cases C:\captures\household-holdout.jsonl --output C:\captures\household-confirmation.json --confirm-simulated
```

## 12 月 9 日现场设备排查

| 检查项 | 实际观察 | 可以继续验收的条件 |
| --- | --- | --- |
| Windows 与局域网 HA | `127.0.0.1:8123` 拒绝连接，`homeassistant.local` 和 `homeassistant` 未解析。对两个有默认网关的 IPv4 接口发出 HA 的 mDNS 服务查询，收到零条匹配应答。当前进程、Windows 用户和系统环境均未配置 HA 地址和令牌。 | 已有家庭 HA 时，将电脑接到能访问它的网络，提供入口地址。在本机运行环境配置令牌后可只读盘点实际区域及实体。 |
| WSL 的 HA 配置 | `SenseHome-HA-Container` 保留离线验收配置，含模板和虚拟助手。设备注册表两条分别来自太阳和备份集成。默认 `Ubuntu-22.04` 无法挂载其磁盘文件，本轮无法读取其内部配置。 | 本机历史实测可以复现虚拟台架流程。家庭设备需在实际 HA 上验收。 |
| CSI 与 RSI | Windows 枚举不到 COM 串口，专项 WSL 未发现 `/dev/ttyUSB*` 或 `/dev/ttyACM*`。在项目、桌面、文档、下载和标准采集位置未找到符合特征的实采 CSV 或独立窗帘位置记录。 | 接入收发板和独立位置传感器后，先确认串口、帧及位置信号，再做预采和批次留出评测。 |
| IoTDA 台架 | Windows 当前进程、用户和系统环境均未配置 IoTDA SDK 凭据，项目与常用本地目录未找到实际的台架配置。 | 取得团队 IoTDA 实例中的已注册测试设备及其状态字段后，先验收持续上报，再验收低风险台架动作。 |

局域网结果限于从当前电脑和网络可见的常规主机名与 mDNS 广播。已有官方 HA 台架读回的是虚拟灯状态。[官方 HA 虚拟实验回执](ha_official_virtual_20261208.json) · [已有本地验收与现场台账](sensehome_execution_20261208.md)
