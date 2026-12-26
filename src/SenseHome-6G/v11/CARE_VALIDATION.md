# 照护投递与感知复测

本次按 2026 年 12 月 26 日的开发工作树测试。默认沿用本地收件箱。视频、语音、烟感回放和 Web 演练按钮均无法排入外部通知队列。没有联系值班室、急救机构或真实住户。候选事件需要人工核实，不能作为生命安全保障。

## 独立投递进程

Web 仍按既有 [Home Assistant 接入方式](README.md) 读取 care_sources.json。接收方须是已有授权的家庭私有服务。单独进程选择一个已配置的 binary_sensor，收到该传感器的新 HA SOS 后才具备外发资格。首次使用先用本机单元测试检查链路。只运行 Web 不会发起任何新增 HTTPS 请求。

```powershell
python -B -X utf8 -m unittest discover -s tests -p 'test_care*.py'
python -B care_delivery.py status --home demo/web
```

status 显示订阅数与各状态计数。serve 需要通过本机环境变量 SENSEHOME_SOS_URL 和 SENSEHOME_SOS_TOKEN 显式指定私有 HTTPS 接口和至少 16 字符的 Bearer 令牌。URL 禁止使用内联凭据、查询串和片段，投递不跟随重定向。下面仅说明部署命令，本次未启动外发服务。替换为实际已获授权的传感器，并确保 --home 与 Web 进程相同。

```powershell
python -B care_delivery.py serve --home demo/web --sensor binary_sensor.bedside
python -B care_delivery.py disarm --home demo/web --sensor binary_sensor.bedside
```

- serve 持续运行，Ctrl+C 停止消费，订阅保留。停用时先停止相应进程，再执行 disarm。已在途的 HTTP 请求无法撤回。换接收地址前必须停用旧订阅。
- 首次订阅不补历史记录。事件超过 120 秒或比本地时钟提前超过 15 秒不进入队列。SQLite 触发器与事件创建、升级处于同一事务。用户确认取消待投递消息，超时后初次通知失效，升级消息使用独立投递编号并在原截止时间后 180 秒失效。
- 每次 POST 含 type=ha_sos、event_id、kind、delivery_id 和 expires_at，未附房间、设备名称、图像或音频。HTTP Idempotency-Key 与 delivery_id 相同。接收方须先检查有效期，按 delivery_id 持久去重，重复消息复用已存回执。有效回执为 HTTP 200/201/202 加 JSON 对象 `{"accepted":true,"delivery_id":"同一编号"}`。accepted 只表示接收端受理，不代表家属已读，家属确认仍由原 Web 流程完成。
- 网络发送在 SQLite 写事务外进行。20 秒租约支持崩溃恢复，重试延迟 1、2、4、8 秒，最多 5 次。出现 failed 或 expired 需检查传感器与接收服务。投递模型为有限重试，不能保证必达或全链路恰好一次。
- 本次实测 22 个 test_care*.py 测试通过，包含本机 127.0.0.1 的 HTTPS 服务、临时测试证书与真实 TLS 握手。接收端首次受理后故意断开，重发 2 次请求共 1 个唯一编号。测试依赖 cryptography，缺失时该 TLS 用例会跳过。未验证家庭公网接收端或实际联络人。

## 离线数据复现

在 v11 目录运行，使用本机临时缓存。首次加下载开关，后续可省略。下载脚本需要 requests。只取公开骨架数字文件，CSV 校验不通过会报错。仓库内只附聚合结果和误差列表。

```powershell
$cache = Join-Path $env:TEMP 'sensehome-care-cache'
python -B evaluate_care.py --upfall $cache --download-upfall
python -B evaluate_care_adl.py --cache $cache --download
python -B evaluate_care_adl.py --cache $cache --download --breakfast
```

### 姿态序列

[UP-Fall 骨架记录，Koffi，2024](https://zenodo.org/records/12773013) 包含 5 个压缩包，按原记录 MD5 核对，共 82 个跌倒场景视角文件。使用主体 1 的数据检查开发逻辑，主体 2 至 5 用于对照。肩、髋坐标采用 MediaPipe 顺序。在 CSV 缺少时间戳、长宽比和关节可见度时，按文件行顺序以指定速率回放，不启用依赖踝部可见度的过滤器。比较的是每文件是否产生至少一次候选，未用撞击标签判断时间对齐。部分机位记录同一动作。结果不能解释为摄像头实测准确率。

|主体 2 至 5 共 62 个视角文件、42 个试次|旧版 e8d3c01|改进的躯干与髋部判据|
|---|---:|---:|
|假设 10 Hz，4∶3|15|39|
|假设 15 Hz，4∶3|3|9|
|假设 10 Hz，16∶9|15|39|

频率假设对结果影响明显，仍有漏检。新版把肩部下降距离按近期躯干长度归一化，并要求髋关节一起下降，增加朝镜头方向倒下的候选检测。连续静止姿态不足以触发。可见的双脚踝距离髋部仍有较大垂直间隔时，抑制站立弯腰引起的候选。躯干筛选和脚踝筛选都需在更多独立完整视频中检验。

[MAmI Research Lab 日常活动数据，2025](https://zenodo.org/records/15642257) 只读取 ZIP 索引和选定的骨架 CSV 字节区间。按目录内原始顺序选取每位参与者前 12 段洗衣动作和前 8 段早餐动作。两组人物有重叠，属于活动划分。假设 16∶9，分别以 25 和 30 Hz 回放。

|活动|视角段数|25 Hz 下可见不足 1 秒|旧版候选|改进后|
|---|---:|---:|---:|---:|
|洗衣，16 人，已见开发回归|192|29|1|0|
|早餐，15 人，固定规则后选取|120|28|0|0|

洗衣中的放衣物动作曾误触发，新版增加了上文的脚踝条件。30 Hz 下两组分别有 33 和 29 段有效可见时间不足 1 秒，候选数不变。短片、场景集中和同人多视角都限制了结果的外推。禁止将零候选描述为家庭误报率为零。

原始指标见 [骨架、视频和语音](../../../docs/verification/care_offline_20261226.json)、[洗衣活动](../../../docs/verification/care_adl_20261226.json)、[早餐活动](../../../docs/verification/care_breakfast_20261226.json)。

### 本地视频与语音

复用此前演练目录中的文件。本机解释器为 `C:\Program Files\Python313\python.exe`（CPython 3.13.7 x64）。主环境未安装 MediaPipe，以下命令只在当前进程临时添加 .review/fix/perception，结束后还原。实测版本为 mediapipe==1.4.0、opencv-python==5.0.0.93、numpy==2.4.2、requests==2.34.2、cryptography==49.0.0。语音使用 Windows 上的 pwsh 7.7 和 System.Speech 中文识别器，降噪另需 Python 和 NumPy。仅处理已授权的本地文件。命令不启用麦克风、摄像头或事件投递。

```powershell
$fix = (Resolve-Path '../../../../.review/fix').Path
$savedPythonPath = $env:PYTHONPATH
try {
    $env:PYTHONPATH = Join-Path $fix 'perception'
    & 'C:\Program Files\Python313\python.exe' -B evaluate_care.py --video-root $fix --speech-root $fix
    ./voice_help.ps1 -Wave (Join-Path $fix 'help.wav') -Denoise
} finally {
    $env:PYTHONPATH = $savedPythonPath
}
```

- 需要 lite.task、sampleRepo/video/ 下的两段视频，以及 help.wav、normal.wav、n0.wav 到 n23.wav。数据文件没有纳入交付仓库。模型、视频出处及原始演练见 [本地照护演练](VIRTUAL_CARE.md)。
- fall.mp4 在 5.25 秒出现一个候选，dusme_1.mp4 在 1.25 秒出现一个。逐帧缩为 64×36 灰度，短片 176 帧与长片从偏移 96 帧开始的后缀对齐，平均绝对差由 40.50 降到 1.97（满量程 255）。保守按 1 起动作计算，不能将两段当作独立事件。
- 语音新增明确求救表达与否定、引用、普通命令等干扰短语。-Denoise 对最长 60 秒单声道 16 位 PCM 文件执行频域滤波。临时 WAV 在处理完成后清理。只识别一段话，未启用常驻监听。
- 本次将同一句合成求救和同一句普通指令分别加入固定种子 1215 的白噪声，覆盖干净、20、10、5、0 dB，再加入 24 段解说负例。未滤波求救触发 3/5，滤波后 4/5，5 dB 得到改善，0 dB 仍未触发。两种处理在 29 个负例上均无触发。重复加噪不能代替多说话人、口音、远场和混响测试。
