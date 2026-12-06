# CSI、世界模型与 RSI 离线试验

## 从 ESP32 串口采集

`capture_csi.py` 使用 pyserial 读取兼容 ESP-CSI 示例的 `CSI_DATA` 行。工具保存原始 CSV、逐帧时间戳 CSV 和试验清单 JSON。同一轮的试验放在同一个目录，每个试验使用唯一的 ID 和输出文件名。以下端口、板型和场景参数按实际设备填写。

```powershell
python -m pip install pyserial
python -X utf8 -B capture_csi.py --port COM7 --output C:\captures\round-a\study-open-001.csv --trial-id study-open-001 --room study --board ESP32-C6 --channel 6 --distance-cm 120 --placement-notes "TX靠门，RX靠窗" --initial-state closed --action open --visibility occluded --duration-seconds 30
```

提示默认在采集开始五秒后出现。发出动作时按回车记录动作标记。等固定评测窗口结束，用独立位置传感器核验后输入 `open`、`closed` 或 `partial`。手工标记和串口帧时间均为电脑端记录，精度受操作反应和串口缓冲影响。中断时保留已写数据并标记采集状态，标记缺失则标记标签不全。零帧采集标记为 `no_data`，请核对端口、波特率和固件，再用新文件名重采。

如果 ESP32 由 WSL 中的 ESP-IDF 烧录，串口采集脚本应在能访问同一 USB 设备的 Windows Python 环境运行，并使用实际的 COM 口。WSL 里的 /dev/ttyUSBn 不能直接当 Windows COM 参数使用。

在项目的 `src/SenseHome-6G/v11` 目录运行以下命令。仅使用 Python 标准库。

```powershell
python -X utf8 -B sensing.py
python -X utf8 -B -m unittest discover -s tests -p test_sensing.py -v
```

默认输出明确标记为 `offline_fixture`，CSI 帧、窗帘状态和标签均为手工构造。输出内的案例计数、预测频率和候选通过情况用于核对代码行为，实采准确率和时延仍需另外测量。

## 回放 ESP-CSI 记录

按 Espressif 的 `get-started` 示例，用与开发板实际芯片一致的 ESP-IDF target 分别刷写 `csi_send` 和 `csi_recv`。记录接收端串口输出，每个文件保留同一发送器、信道、包格式和短时间窗口的数据。接收端重启后另启文件。 [ESP-CSI 采集步骤与格式](https://github.com/espressif/esp-csi/tree/master/examples/get-started)

```powershell
python -X utf8 -B sensing.py --csv 'C:\path\to\window.csv'
```

程序识别含成对 I/Q 分量的 `CSI_DATA` 行，忽略串口日志。它会丢弃重复帧、错误长度和不匹配的帧，按相邻帧子载波幅度变化输出 `motion` 或 `quiet`。有效帧太少或无效帧占多数时输出 `missing`，得分为空。`valid_ratio` 统计收到的 CSI 文本行中可用行的比例，链路丢包率需要独立测量。默认阈值只是原型参数，部署前应以本房间的静止、走动与遮挡样本标定。两类事件都不用于触发设备动作或判断跌倒。

## 模型与版本试验

世界模型原型根据当前窗帘状态、候选动作和 CSI 活动标签，从有标注的历史转移计数预测下一状态。缺少 CSI 时使用状态与动作统计，遇到未见过的状态动作或并列时返回 `unknown`。`confidence` 是样本内频率，`support` 是对应样本数量。

RSI 工程原型评估给定候选。当同一留出集上正确案例严格增加且旧版本已答对的案例均保持正确时，才允许显式启用。版本切换后会清空此前基于旧版本的待启用评估。演示随后回滚。版本和操作记录保留在本次进程的报告内。自动漂移检测、补采和参数更新设置适合在真样本具备后另行研究。

## 从采集文件做留出评测

同一轮的文件保存在一个目录。把不同轮次分别传给训练集和留出集。按固定动作后时长截取 CSI，独立状态确认时间须在窗口末端或之后。样例使用 2 秒，实测应在查看留出集结果前根据窗帘动作时长固定窗口。

```powershell
python -X utf8 -B evaluate_csi.py --train C:\captures\round-a\study-open-001.metadata.json --holdout C:\captures\round-b\study-open-002.metadata.json --window-seconds 2
```

`--train` 和 `--holdout` 各可接收多个清单路径。工具对齐原始帧、序号、时间戳和试验标签，检查批次、试验 ID 与原始 CSI 内容重复，再比较同一留出集上的无 CSI 模型与加 CSI 模型。报告记录缺测、弃答和候选版本门槛。评测使用固定窗口的 CSI 推断随后核验的位置，操作员提交时间会晚于传感器读数。试验时保持窗帘位置直到核验结束。通过门槛时可在本次离线试验内演示启用与回滚。真实遮挡条件下的准确率、主动查证效果及多轮 RSI 有待采集和验证。
