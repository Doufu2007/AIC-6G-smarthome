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
