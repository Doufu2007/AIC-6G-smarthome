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

## 网页回放和实时观测

单次回放可用 `web_demo.py --csi-csv <CSV> --csi-room 书房`。未指定房间时读取同名采集清单中的 `trial.room`。软件演示将匹配房间的回放标为 `replay`。连接 Home Assistant 时，照护摘要仅选同房间且 30 秒内的实时观测。回放可在感知页查看，过期与缺测显示为未知。

```powershell
python -X utf8 -B stream_csi.py --port COM7 --area 书房 --output C:\captures\live\study.json --window-seconds 2
python -X utf8 -B web_demo.py --csi-observations C:\captures\live
```

串口发布器将每个完整时间窗的统计摘要原子写入本地 JSON，包含来源、房间、时间、质量和活动状态。每个接收端使用独立文件，房间名称与设备目录和照护事件一致。串口断开后页面会按时间标记最近观测过期。实时摘要与代码夹具均仅用于人工复核。

动作后推断从窗口摘要中的 `action_context` 读取初态、动作和时间窗。连续活动流仅展示活动。暂停同一串口的连续流后，可用下面命令人工记录单个动作窗口。开始实体动作时按回车，关闭窗帘的最终结果由独立位置读数复核。

```powershell
python -X utf8 -B stream_csi.py --port COM7 --area 书房 --output C:\captures\live\study.json --window-seconds 2 --once --initial-state open --action close
```

需要自动对时时，可让本地采集器将同一时间基准的动作开始信号接入窗口采集。字段为 `initial_state`、`action`、`started_at`（带时区）和 `window_seconds`。窗结束时间由摘要的 `observed_at` 提供，输入窗口需与当前版本的训练窗相符。独立位置读数保留在试验标签或现场复核。

## 随机分批和主动查证复评

```powershell
python -X utf8 -B sensing_experiment.py schedule --area 书房 --seed 42
python -X utf8 -B sensing_experiment.py compare-queries --trials C:\captures\query-trials.json --budget 24 --deadline-ms 500 --threshold 0.6 --seed 42
```

第一条生成八批共 96 次计划，含随机顺序、遮挡条件、初态和动作。采集时按批创建目录，用独立位置观测记录终态。现有评测报告增加按批次和可见性分层的配对结果、区分错误和弃答、计入模型推断 P95。模型耗时只覆盖本地预测函数。第二条复评所需 JSON 是逐试次数组，每行记录 `trial_id`、独立评测标签 `truth`、常规观测预测 `baseline_state`、冻结置信阈值对应的 `confidence`、额外查询得到的 `query_state`、该次实测耗时 `query_ms`。三个策略使用同一批试次。固定和自适应查询共享预算与截止时间，超时沿用原预测。

## 持久化感知版本

按房间分别初始化。训练、固定回归、当前留出和影子评测来自分开的采集批次。同一批次的全部清单路径传给对应参数。建议把 SQLite 文件保存在服务账号可读的独立目录。

```powershell
python -X utf8 -B rsi.py --db C:\captures\models.sqlite baseline --area 书房 --version v1 --operator reviewer --train <训练批清单>
python -X utf8 -B rsi.py --db C:\captures\models.sqlite evaluate --area 书房 --version v2 --train <候选训练批清单> --fixed <固定回归批清单> --holdout <当前留出批清单> --shadow <影子批清单> --max-model-ms 10
python -X utf8 -B rsi.py --db C:\captures\models.sqlite promote --area 书房 --version v2 --operator reviewer
python -X utf8 -B rsi.py --db C:\captures\models.sqlite rollback --area 书房 --operator reviewer --reason '影子验证结束'
python -X utf8 -B rsi.py --db C:\captures\models.sqlite report
python -X utf8 -B web_demo.py --csi-observations C:\captures\live --csi-versions C:\captures\models.sqlite
```

启用需要当前修订下合格的评测，持久化保存审批、版本、训练摘要、各评测集摘要和回滚。网页只读加载生效版本，并在动作窗口匹配时展示推断版本与来源。每次启用或回滚会令旧修订的审批失效。当前评测用不同批次重放影子观测，记录的延迟预算为模型推断。持续运行的实际延迟、漂移后的分批补采和多轮对照需要现场窗口与真实数据。

## 多轮漂移复评

使用与 `capture_csi.py` 一致的实测清单格式，每轮补采池与评测批使用不同目录。计划文件中的 `area_id` 与采集清单房间一致。准备至少三个不同漂移轮次，例如板位移动、家具布局变化、无线干扰变化。

```json
{
  "area_id": "书房",
  "train": ["initial/sample.metadata.json"],
  "rounds": [
    {"name": "板位移动", "pool": ["shift-1-pool/sample.metadata.json"], "holdout": ["shift-1-holdout/sample.metadata.json"]},
    {"name": "家具变化", "pool": ["shift-2-pool/sample.metadata.json"], "holdout": ["shift-2-holdout/sample.metadata.json"]},
    {"name": "无线干扰", "pool": ["shift-3-pool/sample.metadata.json"], "holdout": ["shift-3-holdout/sample.metadata.json"]}
  ],
  "final": ["final-blind/sample.metadata.json"]
}
```

按实际情况替换路径并填入每批清单。补采池每轮至少需要 `--budget` 条。路径相对于计划文件。

```powershell
python -X utf8 -B sensing_experiment.py compare-drift --plan C:\captures\drift-plan.json --budget 12 --window-seconds 2 --seed 42
```

冻结模型只用初始训练。固定与自适应策略每轮按同额标签预算加入样本。固定策略按随机种子取样。自适应策略以候选不确定度及先前已选样本的误差调整下一轮顺序，选前只用初态、动作、CSI 和场景条件。每轮同时评估三种策略，最终锁定批只作评分。结果供现场研究复核。模型启用仍走持久版本评测与审批。
