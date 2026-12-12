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

支持上报 `opening` 或 `closing` 的 HA 窗帘可以自动对时。先在本地设置 `SENSEHOME_HA_TOKEN`，将命令中的串口、HA 地址、实体和窗长换成现场值。`--once` 在写入首个窗口后退出，可去掉以持续监听。

```powershell
python -m pip install pyserial "websockets>=15,<17"
python -X utf8 -B stream_csi.py --port COM7 --area 书房 --output C:\captures\live\study.json --window-seconds 2 --ha-url http://127.0.0.1:8123 --cover-entity cover.study_curtain --once
```

采集器清除旧串口缓冲，按 HA 动作开始时间对齐，摘要记录实际采集延迟。两台主机应保持时间同步。超过 250 毫秒或窗长十分之一的事件会跳过，以两者中较短的限制为准。窗结束时间由 `observed_at` 提供，窗长需与当前版本的训练窗相符。若设备只上报最终开合状态，可使用人工标记命令。

### 用独立位置传感器复核实时推断

将编码器、行程传感器或其网关以独立 HA `sensor.*` 实体接入，状态为 0 至 100 的百分比，单位为 `%`。0 表示完全关闭，100 表示完全打开，中间数值表示部分开合。校准实际终点。传感器须更新窗结束后两秒内的实测位置，即使位置数值没变也需要上报。复核优先读取 HA `last_reported`，兼容旧版的 `last_updated`。用位置编码器直接测量窗帘行程，保持位置读数来源独立于窗帘控制服务的目标值。

将放在本地的 `C:\captures\position-sensors.json` 写成 JSON 映射，房间名和 CSI 摘要中的 `area_id` 一致。

```json
{"书房":"sensor.study_curtain_encoder"}
```

```powershell
python -X utf8 -B web_demo.py --ha-url http://127.0.0.1:8123 --csi-observations C:\captures\live --csi-versions C:\captures\models.sqlite --csi-position-sensors C:\captures\position-sensors.json
```

从操作员网页打开感知页刷新。对新鲜同房间动作窗，网页通过 HA GET 查证，每次页面请求的附加查询总预算为 0.5 秒。有合格读数后，同一动作窗复用该读数。位置尚未上报时可在时间窗内重试。模型样本频率至少为 80% 时，页面分别显示「独立位置读回支持 CSI 推断」或「CSI 推断与独立位置读回冲突」。置信不足时显示独立参考位置。位置过期、异常或缺测时显示相应状态。查证结果仅用于感知页和模型版本审计。

同一房间只有一扇已登记窗帘时，可以在执行回执中点击「更新窗帘核验」。匹配要求 HA 服务返回和采集事件携带相同的 HA 上下文 ID，并且采集在命令发出后开始。设备集成未返回可匹配的上下文时，仍可在感知页查看独立测量。回执收到关联的有效测量后，保存 CSI 推断、独立位置和目标开度。实测位置偏离目标时显示「窗帘实测未到位」。参考位置与推断冲突单独显示，设备平台读回保留在原执行记录中。

现场核对独立位置读回后，可在 `web_demo.py` 启动命令末尾追加 `--csi-auto-rollback`。后台每 0.5 秒检查一次最新窗口。已批准候选版本连续三次出现有独立读数佐证的高置信冲突时，回到上一批准版本并写入审计记录。同一窗口只计一次。该功能仅切换推断模型版本。

## 随机分批和主动查证复评

```powershell
python -X utf8 -B sensing_experiment.py schedule --area 书房 --seed 42
python -X utf8 -B sensing_experiment.py compare-queries --trials C:\captures\query-trials.json --budget 24 --deadline-ms 500 --threshold 0.6 --seed 42
```

第一条生成八批共 96 次计划，含随机顺序、遮挡条件、初态和动作。采集时按批创建目录，用独立位置观测记录终态。现有评测报告增加按批次和可见性分层的配对结果、区分错误和弃答、计入模型推断 P95。模型耗时只覆盖本地预测函数。第二条复评所需 JSON 是逐试次数组，每行记录 `trial_id`、独立评测标签 `truth`、常规观测预测 `baseline_state`、冻结置信阈值对应的 `confidence`、额外查询得到的 `query_state`、该次实测耗时 `query_ms`。三个策略使用同一批试次。固定和自适应查询共享预算与截止时间，超时沿用原预测。

### 按冻结计划采集和验收

现场需要已刷写 ESP-CSI 示例的收发板、接收端 USB 串口、可操作的窗帘，以及独立的行程或位置记录器。先用预采确定固定动作窗口和串口参数。将计划存为 UTF-8 文件，在查看盲测数据前固定种子、窗口长度和目录。Windows PowerShell 保存计划时用 `Set-Content -Encoding UTF8`。

```powershell
python -X utf8 -B sensing_experiment.py schedule --area 书房 --seed 42 --prefix study-v1 |
    Set-Content -Encoding UTF8 C:/captures/schedule.json

$progress = python -X utf8 -B sensing_experiment.py capture-progress --schedule C:/captures/schedule.json --captures C:/captures --window-seconds 2 | ConvertFrom-Json
$progress.counts
$progress.next_trial

python -X utf8 -B capture_csi.py --schedule C:/captures/schedule.json --capture-root C:/captures --trial-id $progress.next_trial.trial_id --port COM7 --board ESP32-C6 --firmware "TX和RX的实际版本" --channel 6 --distance-cm 120 --placement-notes "TX靠门，RX靠窗"
```

创建 `C:/captures` 后执行计划命令。每次采集后重新运行 `capture-progress`，查看计划中的下一试次和各批次完成数。终态和模型分数在正式报告中查看。操作员根据提示布置遮挡、复位初态并执行动作。采集器根据计划填入动作和可见性，将三份文件写入对应批次，并把计划哈希和计划条件写入清单。中途停止由操作员操作，偏离计划的实际情况另记现场日志。预采文件保存在其他目录。独立漂移轮次使用不同的 `--prefix`，使多轮试次的 ID 可以合并比较。已有无前缀的计划仍可读取。

若下一试次状态是 `needs_retry`，先查看 `rejected_attempts` 并确认上一采集进程已退出。排除故障后对同一试次附加 `--retry --window-seconds 2`。原文件保留，新采集写入 `.attempt-002` 等递增编号。进度与正式报告都按编号读取第一份满足同一计划、来源和动作窗口要求的采集，正式报告记录被拒的早期尝试。已完成试次再传 `--retry` 会被拒绝。

设备已通过 HA 接入独立行程编码器时，采集命令可附加 `--ha-url $env:SENSEHOME_HA_URL --position-sensor sensor.study_curtain_encoder --window-seconds 2`。在当前终端设置 `SENSEHOME_HA_TOKEN`，并保证编码器持续上报百分比。操作员发出动作时按回车，采集器在动作窗口结束后的两秒内查读一条时间对齐的编码器报告，记录实际百分比、传感器实体和上报时间。没有有效上报时保留为标签不完整。报告核对读数是否与标签及窗口一致，并统计各标签来源。

```powershell
python -X utf8 -B sensing_experiment.py capture-report --schedule C:/captures/schedule.json --captures C:/captures --window-seconds 2 --max-model-ms 10 |
    Set-Content -Encoding UTF8 C:/captures/csi-report.json
```

入口核对 96 份清单的计划哈希、批次、房间、标签来源和操作员填写的板型、板位、信道及距离。旧的手工采集清单可用 `evaluate_csi.py` 单独评测。它比较同一盲测批上的动作目标、状态与动作模型、状态与动作加 CSI 模型，并单独报告换板位批。报告中的试验条件来自冻结计划，板位和信道来自采集时填写的清单。实际中途停止、板位变更及独立终态由现场日志和位置读数核验。RSI 使用训练批、校准批固定回归、盲测批当前留出及换板位批离线影子评测。实际在线影子运行按网页观测步骤核对。默认使用临时 SQLite。要将评测保存到现场版本库，追加 `--db C:/captures/models.sqlite --candidate-version v2 --operator reviewer`，首次使用会初始化该房间的无 CSI 基线。通过门槛后由现场操作者使用 `rsi.py promote`。这份含盲测分数的报告形成后，若按结果调模型，要换新的独立留出批。

程序测试生成 `source=fixture` 的文件，通过 `--fixture` 在临时版本库演练。串口采集写入 `source=esp_csi_serial`。报告的来源标签随清单保存，实体证据还需保留现场端口、设备和独立位置记录。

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

### 在线影子评测

现场用 `stream_csi.py` 持续发布同一房间的动作窗。在本机配置 `SENSEHOME_HA_TOKEN`。用先前执行 `rsi.py evaluate` 时的房间和候选版本启动采集。以下示例使用已有的窗帘位置传感器和轮询文件。设置为现场真实参数。

```powershell
python -X utf8 -B sensing_shadow.py --db C:/captures/models.sqlite --area 书房 --version v2 watch --ha-url http://127.0.0.1:8123 --position-sensor sensor.study_curtain_encoder --observations C:/captures/live/study.json
python -X utf8 -B sensing_shadow.py --db C:/captures/models.sqlite --area 书房 --version v2 report --include-windows |
    Set-Content -Encoding UTF8 C:/captures/shadow-v2.json
```

监测进程对同一动作窗分别记录当前版本和候选版本的预测，复用独立 HA 位置读回。传感器应在窗结束后两秒内重新上报。缺少独立读数时记录为 `missing_reference`，CSI 窗质量不足时记录为 `missing_csi`。准确率分母取报告中的 `labeled`。检查 `baseline_correct`、`candidate_correct` 和双方各自独有的正确次数。逐窗记录包含动作时间、CSI 质量、预测版本及独立位置读回时间。按 `revision` 复核每轮，启用或回滚后按新修订重新执行 `rsi.py evaluate`，再记录后续窗口。导出文件保存到现场目录，结合运行日志和实体布置核验。模型启用沿用 `rsi.py promote`。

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
