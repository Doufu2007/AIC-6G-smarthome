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
