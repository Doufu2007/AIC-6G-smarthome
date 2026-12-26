# SenseHome 本地照护演练

本页视频、语音及烟感回放仅到本机 SQLite 模拟收件箱，模拟部门不对应实际应急机构。不要依赖本演示保障人身安全。未开启后台摄像、录音或外发。新版本另有独立的 [HA 私有 SOS 投递进程和离线复测说明](CARE_VALIDATION.md)，必须显式订阅指定传感器才可启用。

在 v11 目录打开两个 PowerShell 终端，使用相同的本机 SENSEHOME_OPERATOR_KEY，不把值写入 Git。第一个终端运行 `python web_demo.py --planner local`，打开 http://127.0.0.1:8765/ 的照护页。第二个终端按需选择以下输入。省略 --replay 或 -Replay 可只运行识别。

## 本地文件

在隔离 Python 环境安装 mediapipe、opencv-python 和 numpy。下载 [Pose Landmarker Lite](https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/latest/pose_landmarker_lite.task) 为 lite.task。本次模型 SHA256 为 59929E1D1EE95287735DDD833B19CF4AC46D29BC7AFDDBBF6753C459690D574A。

```powershell
python fall_demo.py --model lite.task --video sample.mp4 --replay
./voice_help.ps1 -Wave help.wav -Replay
```

视频入口也支持显式指定 --camera 0 代替 --video，限单人、固定机位。脚本只输出帧计数和候选时间。语音入口使用 Windows 中文桌面识别器和有限短语表。显式使用 -Microphone 代替 -Wave 可识别一次，默认等待开始讲话 15 秒。启用设备前请取得在场人员同意。文件模式不需要设备权限。

2026-12-15 测试使用 [公开样本](https://github.com/koesan/Mediapipe-Fall-Detector/tree/fe5b9865b72562d335bc3752c7171a852e5e40ff/video)。fall.mp4 首次漏报，经调整后在 272 帧中产生 1 个候选（5.25 秒）。另一个 dusme_1.mp4 在 176 帧中产生 1 个候选（1.29 秒）。重复静态姿态 20 帧无候选。微软慧慧合成 16 kHz 单声道 WAV，求救句触发，开灯句未触发。第一段视频和求救句经本地 HTTP 接口分别写入两条模拟通知。未做独立大样本精度测量。

## 虚拟烟感

在隔离环境安装 huaweicloudsdkiotda。配置 IOTDA_REGION、IOTDA_PROJECT_ID、IOTDA_INSTANCE_ID、IOTDA_VIRTUAL_DEVICE_ID 和本机 SDK 凭据 HUAWEICLOUD_SDK_AK、HUAWEICLOUD_SDK_SK。限定为只读测试设备。运行 `python smoke_bridge.py --samples 6`，每 5 秒查询一次设备影子，仅接收 30 秒内的新数据。轮询可能遗漏短时状态。恢复报文不能替代人工确认。

显式加 --agent 才在本地受理后请求一次只读照护 SOP，可能产生推理费用，需要 AGENTARTS_WORKFLOW_URL 和 AGENTARTS_RUNTIME_KEY。该查询不发送家庭媒体或设备标识。此接口仅做过本地模拟输入测试，云端在线调试记录见 [虚拟验收](../../../docs/verification/virtual-care-1215.md)。
