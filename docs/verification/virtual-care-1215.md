# SenseHome 全屋与应急仿真记录

2026 年 12 月 15 日，设备均为虚拟设备。演练不拨号，不联系实际部门，不下发实体设备指令。

## 华为云 IoTDA

北京四 SenseHomeVirtual，免费 S0 一个单元，创建时显示 31 天后到期。快速体验注册的 SenseHomeSmokeSim 未激活。以下结果来自产品在线调试中的 SenseHomeCareDeviceSimulator。控制台记录摘录已去除设备 ID 和密钥。

- 应用模拟器于 16:24:12（北京时间）收到 smokeDetector 属性。alarm 为 1，smokeConcentration 为 12，temperature 为 38，humidity 为 45。
- 应用侧收到 setReportingFrequency 命令的响应，参数 value 为 5，响应 result_code 为 0，命令号末八位 869c4029。该响应由虚拟设备预设，未验证周期实际改变。两侧显示时钟不同，不计算传输延迟。
- 应用随后收到恢复报文，四个字段依次为 0、0、24、45。未启用自动发送。

本地前端使用上述测试报文回放。没有配置 IoTDA 实时推送，没有通过 AgentArts 发送该条命令。原有 AgentArts 生产测试与本次平台模拟器测试分别取证。

## 本地复现

在 src/SenseHome-6G/v11 运行以下 PowerShell 命令。

```powershell
python -B -X utf8 -m unittest discover -s tests -p test_emergency_replay.py
python -B -X utf8 -m unittest discover -s tests -p test_virtual_paraphrases.py
$env:PYTHONPATH='.'
python -B -X utf8 tests/virtual_drift.py
```

在本地控制台的照护页选择模拟事件。声音依赖浏览器音频支持与本机音量。模拟收件箱基于 SQLite 持久化事件生成。疑似跌倒、身体不适、入室盗窃、肢体冲突及其他危险由人工选择。求救使用转写文本回放。无摄像头、麦克风持续监听或自动诊断。火情立即模拟通知，喷淋失败场景立即再次提醒。未确认 30 秒后另行升级。确认只代表已收到提醒，不证明危险解除。

五个房间的虚拟灯具共 10 次开关操作，确认前无派发，读回正确，重复请求没有新增派发。60 条开发用例首次 25 条通过，调整礼貌用语后 60 条通过。这些是合成用例，不计作独立人工盲测。

[CSI 与 RSI 结果](virtual-drift-1215.json)基于 96 条合成轨迹，按批次增加增益变化和噪声。生成器将运动模式与结果关联，留出成绩只检验软件流程。三轮更新后固定、冻结、自适应策略均为 12/12，未观察到自适应优势。
