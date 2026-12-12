# 12 月 10 日 SenseHome 联调记录

- 一键验收 7 步通过。v11 测试 371 项，部署与评测 19 项，冻结回归 50/50，家庭开发集 30/30。网页 JavaScript 语法检查通过。
- 120 条工程口语用例由实现协作者整理，尚待独立标注复核。冻结文件 SHA-256 为 `cbd1d079505f0fd489edfbe8d1d02b49a93aaad1c54179f5a2a2e3c998be1600`。本地基线 42/120，确认前派发 0 次，误提案 0 次。3 条即时操作通过模拟执行、读回和重放。
- DeepSeek 网页及评测入口已接线。默认使用 `deepseek-flash`。模拟上游验证覆盖提案、确认、重放、无效响应和口语隐私约束。官方 HTTPS 端点的无密钥请求返回 401。真实模型效果尚待评测。
- 全屋盘点覆盖 HA 空房间、未分区、离线和禁用实体，也列出暂不受 SenseHome 支持的实体。新增风扇调速、加湿和除湿目标、支持电源的影音设备。本轮临时 HA 实例未取得新的端到端回执。现场暂无家庭 HA。
- CSI 和 RSI 的软件流程通过 96 次模拟试次。CSI 报告比较动作目标、无 CSI 和有 CSI 三条路径，含换板位挑战批。RSI 候选评测包含固定回归、当前留出和离线影子批。现场暂无收发板和位置传感器，真实准确率和多轮改进待测。
- IoTDA 用官方 SDK 3.1.226 和本地模拟传输验证了状态、提案、确认、设备影子读回及重放。修复了传感器小数值误显示为离线的问题。实体台架仍待云端联调。

## 独立运行 DeepSeek

在 Windows PowerShell 将密钥保存到当前账户加密的本机文件。

```powershell
Read-Host 'DeepSeek API Key' -AsSecureString | ConvertFrom-SecureString | Set-Content -LiteralPath (Join-Path $env:LOCALAPPDATA 'SenseHome-DeepSeek.dpapi')
```

从项目 `src/SenseHome-6G/v11` 目录运行。测试使用程序内模拟设备。评测记录模型的有效响应、提案来源及模拟确认结果。

```powershell
$senseHomeKey = Get-Content -LiteralPath (Join-Path $env:LOCALAPPDATA 'SenseHome-DeepSeek.dpapi') | ConvertTo-SecureString
try {
    $env:DEEPSEEK_API_KEY = [System.Net.NetworkCredential]::new('', $senseHomeKey).Password
    python -X utf8 -B evaluate_household.py --with-deepseek --cases examples/household_holdout_v1.jsonl --confirm-simulated --output (Join-Path $env:LOCALAPPDATA 'SenseHome\household-deepseek.json')
} finally {
    Remove-Item Env:DEEPSEEK_API_KEY -ErrorAction SilentlyContinue
}
```

网页运行入口为 `python -X utf8 -B web_demo.py --planner deepseek --bind 127.0.0.1`，同样读取进程中的 API Key。

## 只读盘点家庭设备

在同一目录运行 `audit_home.py`。工具读取本机进程中的 `SENSEHOME_HA_URL` 和 `SENSEHOME_HA_TOKEN`。

```powershell
python -X utf8 -B audit_home.py --output (Join-Path $env:LOCALAPPDATA 'SenseHome\ha-inventory.json')
```

可传入与网页相同的 `--registry-config` 文件，在报告中核对控制授权。盘点含实体标识，留在现场电脑。实际设备由相应的 Matter、Zigbee、Wi-Fi 或厂商 HA 集成配对。

[全屋现场复核步骤](site-readiness.md) · [CSI 与 RSI 采集步骤](../../src/SenseHome-6G/v11/SENSING_TRIAL.md)

## 本机语言模型与官方 HA 虚拟台架续验

此 Windows 电脑已下载并校验 Qwen2.5-1.5B-Instruct Q4_K_M，复用本机安装的 llama.cpp。以下命令从仓库根目录一次启动本机模型和网页。其他电脑可将前两行改为自己的可执行文件与 GGUF 路径。网页在 `http://127.0.0.1:8765/`，操作密钥显示在终端。

```powershell
$llamaExe = Join-Path $env:USERPROFILE 'Desktop\大学生活\华为openjiuwen\职场策略\_llm\bin\llama-server.exe'
$qwenGguf = Join-Path $env:LOCALAPPDATA 'SenseHome\models\qwen2.5-1.5b-instruct-q4_k_m.gguf'
$senseHomeData = Join-Path $env:LOCALAPPDATA 'SenseHome\local-model-demo'
python -X utf8 -B scripts/run_local_household.py --llama-server $llamaExe --model $qwenGguf --data-dir $senseHomeData
```

模型与网页绑定本机，启动器为模型接口生成临时访问密钥。网关先处理规则可以完整判断的指令、隐私和定时，其他适用的请求进入本机模型。模型提案仍由网关核对设备、动作和参数，用户确认后才能执行。设置本机 `SENSEHOME_HA_URL` 和 `SENSEHOME_HA_TOKEN`，并在对应数据目录配置 `ha_registry.json`，可将同一入口接到现场的 HA。暂未配置家庭 HA 时使用软件演示设备。

在同一批 120 条工程用例上，扩展后的本地规则为 80/120，规则加 Qwen 为 81/120。Qwen 被调用 73 次，其中 72 次返回有效 JSON，对最终严格评分净增 1 条。该条是带「空调别调」限制的客厅温度查询。确认前派发 0 次，28 条即时控制通过模拟确认、读回和重放。这批用例参与过代码开发，独立标注的新语料和较强模型对照仍待验收。本次整体验证为 7/7，v11 测试 378 项，部署与评测测试 19 项。

官方 HA 2026.11.3 虚拟台架已核对 7 个目标房间，完成 10 项控制和 2 项只读查询。控制含七房间灯、阳台插座、书房窗帘位置与风扇百分比。各项记录了确认前的状态、确认后独立读回和重复确认结果。实测发现 HA 会将位置与百分比返回为浮点数，适配器现可规范化从 0 到 100 的整数型读数。现场家庭设备尚待接入。[虚拟台架回执](ha_official_whole_house_virtual_20261210.json)

RSI 在线影子工具已经接通持续观测、当前与候选模型配对预测、独立位置读数和持久报告。验证覆盖位置晚到和过期、CSI 缺测、重启去重和版本变化。现场接入串口和独立位置传感器后可用同一入口收集真实记录。[在线影子步骤](../../src/SenseHome-6G/v11/SENSING_TRIAL.md#在线影子评测)

## 12 月 11 日控制链路续验

- 本机 Qwen2.5-1.5B-Instruct 在正常网页 API 收到「让书房窗帘透点光」，生成开帘提案。确认前软件窗帘保持关闭，确认后通过独立接口读回开启，重复确认返回原回执。这条指令参与了模型提示词的调整，下一步需要独立新口语评测。[真实模型调用回执](qwen_web_control_20261211.json)
- 官方 Home Assistant 2026.11.3 虚拟设备复验了七个房间的 10 项手动确认控制和 2 项只读查询。新增 1 项预授权关书房灯，操作直接派发并取得独立 REST 读回，重复请求命中原回执。[官方 HA 虚拟设备回执](ha_official_whole_house_virtual_20261211.json)
- 相对调光可保留指定房间，歧义指代可按房间或设备名称续答。窗帘执行回执支持通过 HA 上下文关联 CSI 和独立位置。串口、位置冲突和通信关联通过测试数据验证，实体窗帘仍待验收。

## 现场验收工具

- 「把书房灯调到四成」已通过官方 HA 2026.11.3 虚拟调光灯验证。两种授权方式的亮度读回均为 102/255，HA WebSocket 各记录一次派发，两个重放都返回原回执。Chrome 使用软件模拟设备验证了新增的预授权重放按钮。[调光回执](ha_official_dimming_20261211.json)
- 新口语标注表可直接输入评测器。已有的 120 条工程用例中，本地规则通过 80 条，明确请求 43/83，应澄清请求 37/37。抽取其中 6 条工程用例重新验证，本地规则通过 4 条，Qwen 路径通过 5 条。新增答对的是温度查询，6 条用例均未出现确认前派发。[口语验收说明](household-language-acceptance.md) · [本机模型抽查回执](qwen_engineering_spotcheck_20261211.json)
- CSI 采集可查看剩余试次并保留失败尝试，接入独立 HA 位置传感器后，报告记录实际开度与上报时间。现场数据准备完成后可进行批次留出与三轮漂移比较。[CSI 与 RSI 现场命令](../../src/SenseHome-6G/v11/SENSING_TRIAL.md)
- IoTDA 的 MQTT 台架程序可在树莓派上驱动低压 LED，并通过光电反馈和 DS18B20 上报。Windows 本地 MQTT 回环已验证命令、开关与温度上报以及重启防重。云端与实物验收需要已注册的设备及其云端实例。[IoTDA 台架说明](../../src/SenseHome-6G/v11/IOTDA_BENCH.md)

## 12 月 11 日冻结盲测与仿真续验

- A/B 双角色冻结的 120 条新口语 CSV 已按其 SHA-256 `d7e69383706a7709061adf5b27113b6875caade07559121587b7a8d5acc27f51` 通过项目读取器校验。规则路径答对 76/120，DeepSeek 答对 73/120。明确请求分别为 55/99 与 52/99，应澄清均为 21/21。DeepSeek 相对规则新增答对 1 条、退化 4 条，净变化 -3。DeepSeek 生成的 34 条控制提案均在软件模拟器确认并读回通过，误控提案、错误派发和只读请求派发均为 0。该盲测未达到 90% 正确率门槛，结果已保存，不能作为调提示词后的独立留出集重复使用。[盲测评测回执](deepseek_blind_eval_20261211.json)
- 本机运行的 Home Assistant Core `2026.11.3` 虚拟开关已由 SenseHome 原生 HA REST 路径完成开关提案、确认、读回和重放。开关从 off 变为 on，首次确认派发 1 次，重复确认命中原回执，清理后恢复 off。此实体是虚拟 helper。[SenseHome 原生 HA 虚拟操作回执](sensehome_native_ha_virtual_20261211.json)
- CSI/RSI 夹具演示标记为合成数据。3 条样本的候选版本为 3/3、基线为 2/3，演示了启用和回滚；另完成 96 条冻结夹具分割评测，blind split 上无 CSI 基线为 8/24、有 CSI 模型为 24/24，RSI 报告包含 fixed、holdout、shadow 三个分割。CSI/RSI 相关 58 项测试通过，覆盖采集协议、冻结分割、独立位置读数校验、版本评估和回滚。所有这些都是软件夹具结果，不代表真实无线采集或现场精度。[3 条夹具版本演练](csi_rsi_fixture_20261211.json) · [96 条夹具 CSI/RSI 评测](csi_rsi_96_trial_fixture_20261211.json)
- IoTDA 设备端和适配器 11 项定向测试通过。本轮未连接华为云实例，也未连接树莓派实体台架。[本地 IoTDA MQTT 回环回执](iotda_loopback_tls_20261211.json)
- 修复模型把只读摄像头误判为可控设备时抛出未处理异常的问题，现返回澄清且不派发动作。[意图解析实现](../../src/SenseHome-6G/v11/household_intents.py) · [回归测试](../../src/SenseHome-6G/v11/tests/test_household_intents.py)
- `scripts/verify_all.py` 全量通过 7/7 步骤，含 v11 399 项测试、资产与部署 19 项、冻结回归 50/50。验证生成的 `agentarts_assets/*report_latest*` 文件已恢复。

## 12 月 12 日回归与现场准备

- 双人复核语料、作者草稿、盲表、分歧记录和校验清单共 14 份原文件已归档。逐文件哈希通过，并与首次 DeepSeek 盲测的 CSV 摘要一致。[归档清单](household-blind-120-baseline/baseline_manifest.json)
- 口语路径补齐相对数值、续答、排除、查询、批量和多设备延时。47 条派生错误用例全部通过。原语料公开答案后的回归为明确请求 99/99、澄清 21/21，模拟确认与读回 74/74，误控提案、只读派发和错误模拟派发均为 0。下一轮独立验收使用新语料。[开发错误集回执](household_development_errors_local_20261212.json) · [已见语料回归](household_known_corpus_regression_20261212.json)
- 本机 Home Assistant 2026.11.3 四项引导完成，独立模板配置覆盖七个虚拟区域。10 项手动控制、1 项预授权和 2 项只读查询通过，测试后恢复虚拟设备起始状态。[本机 HA 回归报告](ha_official_whole_house_virtual_20261212.json)
- RSI 新增三轮合成漂移复演，三套策略在每轮各 12 条共享留出上均为 12/12。现场按验收矩阵收集家庭设备读控、CSI 独立位置、跨环境批次和 IoTDA 云端及实体反馈。[RSI 三轮合成报告](rsi_three_round_fixture_20261212.json) · [现场验收矩阵](site-acceptance-matrix.md)
