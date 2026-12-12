# 华为 IoTDA 低压灯与温度台架

台架使用一台运行 Raspberry Pi OS 的 Raspberry Pi、一颗低压 LED、一块带数字输出的 3.3 V 光电传感器和一颗 DS18B20。树莓派作为独立 MQTT 设备连接 IoTDA。同一个设备 ID 上报灯光和温度两个服务。

## 接线和产品模型

| 部件 | 示例接线 | 现场检查 |
| --- | --- | --- |
| 低压 LED | BCM GPIO17 串联 330 Ω 电阻到 LED 正极，负极接 GND | GPIO17 拉高时 LED 发光 |
| 光电反馈 | 光电模块以 3.3 V 供电并与树莓派共地，模块的 3.3 V 数字输出接 BCM GPIO27 | 将模块对准 LED 并遮挡环境光，分别检查灭灯和亮灯时输出可区分 |
| DS18B20 | 电源接 3.3 V，地线接 GND，数据线接 BCM GPIO4 并通过 4.7 kΩ 电阻上拉到 3.3 V | 在 `raspi-config` 启用 1-Wire 并重启，找到 `/sys/bus/w1/devices/28-*/w1_slave` |

引脚编号采用 BCM。按具体元件数据手册核对引脚。程序通过独立光电模块读取 LED 是否发光。

在所使用的 IoTDA 实例里创建 MQTT 密钥鉴权产品，按下表填入大小写一致的字段，注册一个直连设备。记录设备 ID、设备密钥、区域、项目 ID、实例 ID 和 MQTT **设备接入域名**。程序连接 MQTTS 8883 并校验服务器证书。[设备密钥鉴权](https://support.huaweicloud.com/devg-iothub/iot_02_0203.html) · [证书资源](https://support.huaweicloud.com/devg-iothub/iot_02_1004.html#section3)

| 服务 ID | 属性或命令 | 类型 |
| --- | --- | --- |
| `Light` | `Power` | 只读布尔属性 |
| `Light` | `StateId` | 只读字符串属性，允许 32 个字符 |
| `Light` | `SetPower` | 命令，入参 `Power` 为布尔值 |
| `Environment` | `Temperature` | 只读数值属性，单位 °C |

光电反馈观测到状态变化或设备端重启时，`StateId` 会变化。灯状态保持时，只有周期上报的 `event_time` 推进，已有控制提案仍可正常复核。网关独立检查命令发出后的新上报。

## 启动设备端

在树莓派安装 Raspberry Pi OS 对应版本的 `python3-gpiozero` 和 GPIO 后端。在项目的 `v11` 目录运行以下命令，替换域名、设备 ID 和传感器路径。终端会隐藏输入的 IoTDA 设备密钥。非交互启动时通过设备私有环境变量 `SENSEHOME_IOTDA_DEVICE_SECRET` 配置密钥。

```bash
python3 -m venv --system-site-packages .venv-iotda
.venv-iotda/bin/python -m pip install 'paho-mqtt>=2,<3'
.venv-iotda/bin/python iotda_bench_device.py \
  --host YOUR_IOTDA_MQTT_HOST --device-id YOUR_IOTDA_DEVICE_ID \
  --journal ~/sensehome-iotda/commands.sqlite \
  --output-pin 17 --feedback-pin 27 \
  --temperature-file /sys/bus/w1/devices/28-REPLACE/w1_slave
```

光电模块见光时输出低电平，请加 `--feedback-active-low`。如果系统信任库没有 IoTDA 服务器所需的根证书，下载该端点对应的官方 CA，启动时加 `--ca-file /path/to/iotda-ca.pem`。只为每个直连设备运行一个进程。SQLite 文件记录请求 ID 和结果，进程重启时继续使用同一个文件。

启动后在控制台检查设备在线，再检查设备影子的 `Light.Power`、`Light.StateId` 与 `Environment.Temperature`。台架默认每两秒采样上报。LED 的命令应答取决于光电反馈，温度只在 DS18B20 读数通过 CRC 时上报。[设备命令主题](https://support.huaweicloud.com/api-iothub/iot_06_v5_3014.html) · [属性上报格式](https://support.huaweicloud.com/api-iothub/iot_06_v5_3010.html)

## 从 SenseHome 执行和核验

在运行 SenseHome 的电脑上，复制 [IoTDA 配置样例](examples/iotda.example.json)，修改区域、项目、实例和两个条目的设备 ID。两条使用刚注册的同一个设备 ID。将 `HUAWEICLOUD_SDK_AK` 和 `HUAWEICLOUD_SDK_SK` 配置在本机私有环境。

```powershell
python -m pip install huaweicloudsdkiotda
python -X utf8 -B cli.py --home iotda_bench_data --iotda-config .\iotda.local.json status
python -X utf8 -B cli.py --home iotda_bench_data --iotda-config .\iotda.local.json propose "打开测试灯"
```

在有效时间内核对提案并填入该次返回的 ID 和摘要，随后保留同一个请求 ID用于重放和补查。

```powershell
$benchRequest = [guid]::NewGuid().ToString('N')
python -X utf8 -B cli.py --home iotda_bench_data --iotda-config .\iotda.local.json confirm --proposal-id PROPOSAL_ID --digest DIGEST --request-id $benchRequest --confirm
python -X utf8 -B cli.py --home iotda_bench_data --iotda-config .\iotda.local.json reconcile $benchRequest
```

1. 关灯后发出一条新的开灯提案，确认前观察 LED 仍熄灭。
2. 确认后观察 LED 发光，对照云端命令记录以及派发之后的 `reported`，并记录该次请求的派发时间、上报时间和现场观察。
3. 用原提案、摘要和请求 ID 重放确认，检查返回原回执。停掉设备后等待报告过期，检查状态显示为不可用。若在命令派发后中断设备上报，本地无法及时完成读回时应显示 `unknown`，恢复上报后用 `reconcile` 补查。

## 本机 MQTT 回环

Windows 上可以用 Paho MQTT 连接接受 `$oc/` 主题的回环代理，例如 Aedes。用回环地址启动设备端后，可以发送 MQTT 命令并观察开关属性、温度、命令回应和重启去重。该模式使用模拟数据，监听与回环验证留在本机。

```powershell
python -m pip install "paho-mqtt>=2,<3"
python -X utf8 -B iotda_bench_device.py --host 127.0.0.1 --port 1883 --device-id bench-local --journal .\iotda_bench_data\mqtt-local.sqlite --simulate
```
