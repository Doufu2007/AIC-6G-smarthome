# SenseHome 华为云主机与 AgentArts 部署教程

更新日期：2026-12-06

适用项目版本：`codex/assessment-ppt-20261129`，部署基线提交 `9ed1186b080c646cb4fc2511d05a841374864956`

本教程把 SenseHome 的软件模拟网关部署到华为云 Linux 主机，再接入 AgentArts/MaaS。目标是完成可重复的 HTTPS、MCP 和工作流联调。当前部署包使用软件模拟设备；Home Assistant（HA）仍留在本机，不通过公网暴露。

你目前没有主机和域名，建议先完成第 2—4 节的账号、费用核对和云主机准备，再完成第 6 节的网关部署。HTTPS 有两个入口：已有域名时按第 5 节配置 Caddy；没有域名时先看第 10 节的临时入口。取得可用 HTTPS 地址后，再做第 7—8 节的 AgentArts 接入和验收。

## 1. 部署完成后的链路

```mermaid
flowchart LR
    Operator[操作员浏览器] -->|HTTPS / 独立操作员密钥| Caddy[Caddy TLS 入口]
    Caddy -->|127.0.0.1:8765| SenseHome[SenseHome v11 软件模拟网关]
    SenseHome -->|Runtime URL / AgentArts API Key| AgentArts[AgentArts 工作流]
    AgentArts -->|HTTPS POST /mcp / 工具密钥| SenseHome
    LocalGateway[本机 SenseHome 网关] -->|独立的本地验收链路| HA[本机 Home Assistant]
```

AgentArts 的工作流负责理解任务并生成候选，SenseHome 校验候选并生成确认卡。MCP 只提供查询和候选校验工具；实际执行仍由操作员在 SenseHome 页面明确确认。云主机按本教程运行时使用软件模拟数据，不连接 HA 或真实家电。

## 2. 先核对费用与账号资格

华为云活动页在 **2026-12-01** 显示一款可用于本项目的参考规格：Flexus L，2 核 2G、2Mbps、40GB 系统盘、北京四、1 年 ¥36，活动卡片列有固定带宽和 100G/月用量；页面同时列出 ¥395.28 原价。活动规则把 V0 新客定义为未购买过华为云资源且客户等级为 V0 的用户，并限购 1 台。库存、资格和活动内容会变化；下单前必须以你的账号结算页和活动规则为准。

预算至少核对这些项目：

- Flexus L 活动价、年付到期后的续费价和退订规则。
- 套餐所含公网 IPv4、2Mbps 带宽和 100GB/月流量是否都出现在订单明细中；超出流量后的价格。
- 域名是否另购。没有域名时可暂用 Cloudflare Quick Tunnel 的随机 HTTPS 地址，但地址会变化，进程停止后失效。
- AgentArts/MaaS 模型的调用费用和额度。
- 任何额外勾选的云硬盘、备份、安全服务、共享带宽或弹性公网 IP。

**不要依据首页促销价直接确认订单。** 如果结算页总价超过你能接受的金额，先退出订单，按控制台显示的实际总额重新评估。年付资源停机不等于自动退款；到期后是否续费、是否保留数据，也要按订单的当前规则确认。

## 3. 创建云主机

1. 登录[华为云控制台](https://console.huaweicloud.com/)并完成账号实名。活动页若显示 V0 新客专享，还要先核对账户资格。
2. 打开[Flexus L 活动页](https://activity.huaweicloud.com/1111_promotion/index.html#section-3)，检查 2核2G2M 的活动卡片及可用库存。若活动已结束或不符合资格，进入 ECS/Flexus 购买页按实际报价选择小规格 Linux 实例。
3. 按项目用途选择地域。活动规格为北京四；如果你在华为云 AgentArts 控制台使用其他区域，选择前先考虑网络连通和时延。
4. 操作系统选 Ubuntu 24.04 LTS 64 位。存储先使用订单包含的 40GB 系统盘，不额外购买云硬盘。
5. 网络页面确认有公网 IPv4 和公网带宽。若没有，先查看 EIP/带宽报价再决定是否添加，不要默认按需开通。
6. 在华为云控制台的密钥对管理中创建 SSH 密钥对，并下载私钥文件（通常为 `.pem`）。创建实例时，在登录方式中选择这把密钥对；若实例已创建，再按控制台步骤绑定密钥并按要求重启。私钥只保存到本机安全位置；不要上传到仓库或发送到聊天。控制台如果提示私钥仅提供一次，立即保存备份。
7. 配置安全组入方向：

   | 协议/端口 | 来源 | 用途 |
   |---|---|---|
   | TCP 22 | 仅你的当前公网 IP | SSH 管理 |
   | TCP 80 | `0.0.0.0/0`，如需 IPv6 再单独配置 | Caddy 申请/续期证书及 HTTP 跳转 |
   | TCP 443 | `0.0.0.0/0`，如需 IPv6 再单独配置 | HTTPS 访问 |
   | TCP 8765 | 不开放 | SenseHome 只监听本机回环接口 |

   出方向若使用自定义限制规则，至少允许 DNS UDP/TCP 53，以及 TCP 80 和 443：Ubuntu 软件源可能使用 HTTP，GitHub、证书服务和 AgentArts Runtime 使用 HTTPS。若安全组保持华为云默认出方向规则，则确认没有另一个主机防火墙阻断这些连接。SSH 来源 IP 变化时再更新规则；不要为了方便把 TCP 22 或 8765 对所有来源开放。
8. 最后检查订单明细、计费方式、时长、自动续费状态、公网 IP 和流量额度，再由账号持有人完成购买。

官方参考：[Flexus/ECS 购买配置说明](https://support.huaweicloud.com/intl/zh-cn/usermanual-ecs/ecs_03_7002.html)、[EIP 产品说明](https://support.huaweicloud.com/intl/zh-cn/productdesc-eip/overview_0001.html)。

## 4. 登录 Ubuntu 并准备项目

Ubuntu 24.04 等非 CoreOS 公共镜像默认登录用户名为 `root`。Windows PowerShell 可用系统自带 OpenSSH；将 `<私钥路径>` 和 `<公网 IPv4>` 替换为实际值：

```powershell
ssh -i '<私钥路径>' root@<公网IPv4>
```

首次连接前确认目标公网 IP 对应刚创建的实例。首次接受 SSH 显示的主机指纹属于“首次信任”，控制台密钥对指纹并不是服务器主机指纹。需要独立核对时，可先从云控制台远程登录主机，在服务器终端执行：

```bash
sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
```

将输出的 `SHA256:` 指纹与本机 SSH 首连提示比较后再确认。若以后出现主机身份变化警告，先停止并核查，不要直接清理 `known_hosts`。登录后安装 Git 和 Python，并将当前部署分支固定到已验证提交：

如果通过 `root` 登录，下面的准备命令也可使用 `sudo`；使用其他管理员账号时需具有 sudo 权限。

```bash
sudo apt update
sudo apt install -y git python3 curl ca-certificates
sudo install -d -o "$USER" -g "$USER" /opt/sensehome
git clone --branch codex/assessment-ppt-20261129 --single-branch \
  https://github.com/Doufu2007/AIC-6G-smarthome.git /opt/sensehome/repo
cd /opt/sensehome/repo
git checkout 9ed1186b080c646cb4fc2511d05a841374864956
```

确认文件存在：

```bash
test -f agentarts_assets/deploy/linux/sensehome-gateway.service
test -f agentarts_assets/deploy/linux/verify_gateway.py
test -f src/SenseHome-6G/v11/web_demo.py
```

仓库是公开的；若以后改成私有仓库，请用安全的 Git 凭据管理方式，不要把访问令牌写入克隆 URL。

## 5. 安装 Caddy 和配置 HTTPS

本节适用于已持有域名的情况。还没有域名时，先完成第 6 节网关安装，再按第 10 节做短期联调，无需先安装 Caddy 或购买域名。

先在域名 DNS 控制台创建 A 记录，例如主机记录 `demo`、记录值为云主机公网 IPv4，这样完整地址是 `demo.你的域名`。根域名使用 `@` 作为主机记录。没有给主机配置 IPv6 时不要添加指向别处的 AAAA 记录。用 `nslookup demo.你的域名` 检查解析结果。

若使用中国大陆地域和自有域名对公网提供服务，先按[华为云备案服务](https://beian.huaweicloud.com/)核实备案要求；需要备案时，完成后再对外提供服务。

Ubuntu/Debian 上按 [Caddy 官方安装说明](https://caddyserver.com/docs/install#debian-ubuntu-raspbian)添加官方软件源并安装 Caddy。常用命令如下：

```bash
sudo apt install -y debian-keyring debian-archive-keyring apt-transport-https curl gnupg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' \
  | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' \
  | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo chmod o+r /usr/share/keyrings/caddy-stable-archive-keyring.gpg
sudo chmod o+r /etc/apt/sources.list.d/caddy-stable.list
sudo apt update
sudo apt install -y caddy
```

将 Caddy 示例复制到系统配置目录：

```bash
sudo install -o root -g root -m 0644 \
  /opt/sensehome/repo/agentarts_assets/deploy/linux/Caddyfile.example \
  /etc/caddy/Caddyfile
sudoedit /etc/caddy/Caddyfile
```

把 `demo.example.com` 改成自己的完整域名，例如 `demo.你的域名`。配置应保持为：

```caddyfile
demo.your-domain.com {
    reverse_proxy 127.0.0.1:8765
}
```

校验并加载：

```bash
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

Caddy 自动申请和续期证书。公网 TCP 80/443、DNS A 记录和主机时间必须正常；不要在 Caddy 上转发 HA 的 8123 端口。

## 6. 安装 SenseHome 网关

建立无登录权限的服务用户和主机本地密钥文件：

```bash
sudo useradd --system --user-group --home-dir /nonexistent \
  --no-create-home --shell /usr/sbin/nologin sensehome
sudo install -d -o root -g sensehome -m 0750 /etc/sensehome
```

在云主机上分别运行下面命令两次，生成两把不同的随机密钥。先保存在自己的密码管理器中，不要复制到聊天或 Git：

```bash
python3 -c 'import secrets; print(secrets.token_urlsafe(32))'
```

创建密钥配置文件并编辑：

```bash
sudo install -o root -g sensehome -m 0640 \
  /opt/sensehome/repo/agentarts_assets/deploy/linux/gateway.env.example \
  /etc/sensehome/gateway.env
sudoedit /etc/sensehome/gateway.env
```

将两把不同的值分别填入 `SENSEHOME_OPERATOR_KEY` 和 `SENSEHOME_TOOL_KEY`。若 AgentArts 工作流尚未发布，先让 `AGENTARTS_WORKFLOW_URL` 与 `AGENTARTS_RUNTIME_KEY` 保持空值。`sudoedit` 若打开 nano，按 `Ctrl+O` 保存、回车确认、`Ctrl+X` 退出；若打开 Vim，输入 `:wq` 后回车。不要用 `cat` 打印此文件。

安装 systemd 服务并启用：

```bash
sudo install -o root -g root -m 0644 \
  /opt/sensehome/repo/agentarts_assets/deploy/linux/sensehome-gateway.service \
  /etc/systemd/system/sensehome-gateway.service
sudo systemd-analyze verify /etc/systemd/system/sensehome-gateway.service
sudo systemctl daemon-reload
sudo systemctl enable --now sensehome-gateway.service
sudo systemctl status sensehome-gateway.service
curl --fail http://127.0.0.1:8765/healthz
```

健康检查应返回 `{"status": "ok"}`。查询日志：

```bash
sudo journalctl -u sensehome-gateway.service -n 100 --no-pager
```

打开 `https://你的域名/`，用 `SENSEHOME_OPERATOR_KEY` 登录操作员网页。MCP 地址是 `https://你的域名/mcp`。服务只监听 `127.0.0.1:8765`，不要改成 `0.0.0.0`，不要在 systemd 命令上添加 `--ha-url`。

## 7. 接入 AgentArts 和 MaaS

两把 SenseHome 密钥和 AgentArts Runtime 凭据作用不同：

| 凭据 | 存放位置 | 调用方向 |
|---|---|---|
| `SENSEHOME_OPERATOR_KEY` | 云主机 `/etc/sensehome/gateway.env` | 操作员浏览器登录 SenseHome |
| `SENSEHOME_TOOL_KEY` | 同上；另在 AgentArts MCP 工具授权处录入 | AgentArts 调用 SenseHome `/mcp` |
| `AGENTARTS_WORKFLOW_URL` | 云主机环境文件 | SenseHome 请求已部署的 AgentArts 工作流 |
| `AGENTARTS_RUNTIME_KEY` | 云主机环境文件 | SenseHome 调用 AgentArts Runtime 的 API Key |
| MaaS 模型授权 | 华为云 AgentArts/ModelArts Studio 控制台 | AgentArts 模型节点调用 MaaS；不要当成 SenseHome MCP 密钥 |

建议顺序：

1. 在华为云 AgentArts 控制台启用可用的 MaaS 模型授权，并确认当前账号、地域和模型权限。模型名、调用价格和免费体验额度以控制台实时信息为准。
2. 在 AgentArts 知识库管理中创建项目知识库，上传 `agentarts_assets/kb_household_rules.md`、`kb_care_sop.md` 和 `kb_device_manual.md`，做一次召回检查。
3. 按 [`agentarts_assets/workflow_architecture.md`](../agentarts_assets/workflow_architecture.md) 配置工作流、MCP 工具与多智能体。MCP 服务地址填 `https://你的域名/mcp`，鉴权头为 `Authorization: Bearer <SENSEHOME_TOOL_KEY>`。
4. 发布工作流，复制 HTTPS Runtime URL 和 Runtime API Key。配置结束节点输出为结构化提案对象；根据真实返回结构设置结果路径。
5. 编辑云主机 `/etc/sensehome/gateway.env`，填入 `AGENTARTS_WORKFLOW_URL` 和 `AGENTARTS_RUNTIME_KEY`，两项必须同时设置；按真实返回 JSON 配 `AGENTARTS_RESULT_PATH`，默认值是 `proposal`。不要把 MaaS Key 填进 `SENSEHOME_TOOL_KEY`。
6. 重启服务：

   ```bash
   sudo systemctl restart sensehome-gateway.service
   sudo systemctl status sensehome-gateway.service
   ```

7. 在 AgentArts 控制台查看真实运行 Trace，确认有模型响应、知识库检索和 MCP 工具调用。只看到 SenseHome 网页上的本地 Session ID，不能证明 AgentArts 内部节点或 MaaS 已经运行。

**先核对接口契约，再接网页。** 当前项目适配器使用 `Authorization: Bearer <AGENTARTS_RUNTIME_KEY>`，并向 Runtime URL 发送以下结构：

```json
{
  "inputs": {
    "query": "检查门磁状态",
    "context": "当次本地工作流上下文"
  }
}
```

如果运行时返回 `{"proposal": {...}}`，`AGENTARTS_RESULT_PATH` 填 `proposal`；返回 `{"outputs": {"proposal": {...}}}` 时填 `outputs.proposal`。这是项目当前适配器的契约，不是对所有华为云接口格式的承诺。用控制台真实调用样例核对 URL、鉴权头、请求字段和返回层级；若不同，需要调整项目适配器，不能只替换 Key。正式输出对象及各智能体提示词见 [multi_agent_prompts.md](../agentarts_assets/prompts/multi_agent_prompts.md)。

项目现有流程和端点说明：[AgentArts 云边协同手册](../agentarts_assets/workflow_architecture.md)、[华为 MaaS 接入记录](MaaS接入记录.md)。华为 MaaS OpenAI 兼容接口官方说明见[模型调用文档](https://support.huaweicloud.com/model-call-maas/model-call-021.html)。

## 8. 部署验收清单

先从可信的云主机管理终端运行仓库自带的只读验收脚本。按提示输入两把密钥时，终端不回显它们；不要用 shell `source` 环境文件的方式执行验收，也不要把密钥放进命令参数：

```bash
read -r -s -p 'SENSEHOME_TOOL_KEY: ' SENSEHOME_TOOL_KEY; echo
read -r -s -p 'SENSEHOME_OPERATOR_KEY: ' SENSEHOME_OPERATOR_KEY; echo
export SENSEHOME_TOOL_KEY SENSEHOME_OPERATOR_KEY
python3 /opt/sensehome/repo/agentarts_assets/deploy/linux/verify_gateway.py --base-url https://你的域名
unset SENSEHOME_TOOL_KEY SENSEHOME_OPERATOR_KEY
```

若使用 Quick Tunnel，将 URL 换成当前的 `https://……trycloudflare.com` 地址。测试通过后再继续以下联调清单，并保存脱敏证据：

- 也可从仓库根目录运行本地测试：`python3 -m unittest agentarts_assets.deploy.linux.test_verify_gateway -v`。

- `https://你的域名/healthz` 返回 HTTP 200 和 `{"status":"ok"}`。
- AgentArts 使用工具密钥执行 `initialize`、`tools/list` 和 `sensehome_list_devices`；返回 6 个只读/提案工具，列表不含 `confirm` 或 `execute`。
- 匿名 MCP 请求失败；操作员密钥不能访问 MCP 管理工具。
- SenseHome 操作员网页能创建提案；操作员确认后模拟器有回执和状态读回。
- AgentArts 控制台 Trace 有真实模型节点、知识库检索和 MCP 调用记录。
- 所有结果标注为云端编排 + 软件模拟器。没有实体家电或 HA 接入证据时，不写成真实家电控制成功。
- 核对云监控中的公网流量和费用；设置账单/用量告警，定期检查 100GB/月套餐额度和 MaaS 使用量。

项目报告里的 50/50 是本地软件模拟器功能验证结果，不能代替 AgentArts 云端效果或真实设备成功率。

## 9. Home Assistant 的处理边界

当前 HA Container 安装在本机 WSL2。它适合后续验证 SenseHome 的原生 REST 适配和虚拟 helper 读写；本教程的华为云主机继续运行软件模拟器，不接入本机 HA。不要通过 Quick Tunnel、Caddy 或安全组公开 HA 的 `8123` 端口。

完成 HA 首次管理员初始化后，可在本机另行创建只用于验收的长期令牌，并通过本机环境变量 `SENSEHOME_HA_TOKEN` 配合 v11 的 `--ha-url http://127.0.0.1:8123` 接入。令牌只存本机，不上传云主机或 GitHub。验证对象是 HA 虚拟实体时，材料明确标为虚拟实体，不称为真实家电。

## 10. 临时 HTTPS 备选方式

如果还没有域名，可先按 [Cloudflare 官方 Linux 下载说明](https://developers.cloudflare.com/tunnel/downloads/)在云主机安装 `cloudflared`，再临时运行 Quick Tunnel：

采用自定义出站限制时，还需放行到 Cloudflare Tunnel 服务的 UDP 7844（QUIC）和 TCP 7844（HTTP/2），保留 DNS 53 和 HTTPS 443。这里要求的是云主机出方向；不需要在安全组入方向开放 7844 或 8765。按目标地址收紧规则时，使用 [Cloudflare 官方防火墙要求](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/tunnel-with-firewall/)列出的当前目标范围。

```bash
cloudflared tunnel --url http://127.0.0.1:8765
```

官方文档说明 Quick Tunnel 无需 Cloudflare 账号和自有域名，但生成的随机 `trycloudflare.com` 地址会在进程停止后失效，重启后通常会变化，也没有可用性保证。用于短时连通测试可以；答辩或正式运行前应确认地址稳定、预算允许，并考虑改用自有域名 + Caddy。此方案仍只转发 SenseHome 模拟网关，绝不转发 HA。

来源：[Cloudflare Quick Tunnels 官方说明](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/)、[cloudflared 官方下载](https://developers.cloudflare.com/tunnel/downloads/)。

## 11. 常见问题与处理

| 现象 | 先查哪里 | 处理方向 |
|---|---|---|
| 活动页显示 ¥36，订单总价却不同 | 新客资格、地域、购买年限、附加服务、库存 | 以订单为准，先不支付；去掉不需要的附加产品后再核价 |
| SSH 连接超时 | 实例是否运行、目标公网 IP、TCP 22 的来源规则 | 更新为管理员当前公网 IP；不要开放应用端口来修 SSH |
| SSH 提示 `Permission denied (publickey)` | 是否使用绑定到实例的私钥、用户名、密钥文件权限 | Ubuntu 公共镜像先核对 `root` 和实例绑定的密钥；需要时用控制台登录渠道排查 |
| `apt update` 或 Git 下载失败 | DNS、出方向、防火墙、软件源和网络 | 确认 DNS 53 与 HTTP/HTTPS 80/443 可达；不要关闭证书校验 |
| `sensehome-gateway` 启动失败 | `journalctl -u sensehome-gateway.service` | 检查源码目录、Python、环境文件和两把非空且不同的密钥 |
| 本机 `/healthz` 正常，HTTPS 却 502 | Caddy 上游端口和后台网关进程 | 上游应是 `127.0.0.1:8765`；查看 Caddy 和网关日志 |
| HTTPS 证书申请失败 | A/AAAA 记录、80/443、Caddy 日志 | 修正 DNS 与公网入站；证书成功前不要输入密钥或绕过浏览器警告 |
| MCP 返回 401 | `Authorization` 请求头 | 核对使用的是工具密钥，并含 `Bearer ` 前缀 |
| MCP 返回 403 | 是否误用操作员密钥 | 改用独立的 `SENSEHOME_TOOL_KEY`；操作员密钥不授予 MCP 权限 |
| AgentArts 调用失败或没有提案 | Runtime 调用样例、模型权限、结果路径、超时 | 先看真实响应与控制台 Trace，再改配置；不要把本地规则回退当成云端成功 |
| 临时域名打不开或已变化 | `cloudflared` 进程和最新输出 | 重新建立隧道并更新 AgentArts 工具地址；无法保证临时地址的长期可用性 |

## 官方资料

- [华为云 11.11 活动页](https://activity.huaweicloud.com/1111_promotion/index.html#section-3)：活动规格和价格以账号结算页为准。
- [华为云 ECS 自定义购买](https://support.huaweicloud.com/intl/zh-cn/usermanual-ecs/ecs_03_7002.html)。
- [华为云 ECS SSH 密钥登录与公共镜像默认用户名](https://support.huaweicloud.com/intl/zh-cn/usermanual-ecs/zh-cn_topic_0017955380.html)。
- [华为云 EIP 产品说明](https://support.huaweicloud.com/intl/zh-cn/productdesc-eip/overview_0001.html)。
- [华为云 ICP 备案服务](https://beian.huaweicloud.com/)。
- [Caddy 官方 Ubuntu 安装说明](https://caddyserver.com/docs/install#debian-ubuntu-raspbian)。
- [华为云 MaaS 模型调用说明](https://support.huaweicloud.com/model-call-maas/model-call-021.html)。
- [Cloudflare Quick Tunnels](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/)。
