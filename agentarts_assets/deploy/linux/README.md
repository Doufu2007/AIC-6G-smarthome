# Linux 云主机部署

此部署包用于 Ubuntu 24.04 LTS 云主机上的独立 SenseHome 软件模拟器，供华为云 AgentArts 通过 HTTPS 调用。它不连接 Home Assistant、家庭局域网或真实设备。

第一次开通华为云主机、选择计费规格和配置安全组时，先看[华为云真实联调操作指南](../../../docs/华为云真实联调操作指南.md)（按 10 步顺序执行）与[华为云主机与 AgentArts 部署教程](../../../docs/华为云主机与AgentArts部署教程.md)。

部署完成后，先用 `verify_gateway.py` 验收网关与 MCP 边界。在 AgentArts 发布工作流后，用 `verify_agentarts.py` 预检 Runtime 响应和结果路径。默认巡检要求显式返回 `read_only_report`、`actions=[]`，并列出入户门磁和客厅温度两个观测对象。自定义查询可重复传入 `--expect-observation` 指定对象。再用 `capture_evidence.py --base-url` 从隔离软件模拟网关导出脱敏包，并到云控制台匹配同一请求。

网关由 systemd 以无登录权限的 `sensehome` 用户运行，只监听 `127.0.0.1:8765`。Caddy 负责 TLS 和公网反向代理。程序数据保存在 `/var/lib/sensehome`；操作员密钥和 MCP 工具密钥保存在主机 `/etc/sensehome/gateway.env`，不放进仓库。

## 前置条件

- Ubuntu 24.04 LTS x86-64 云主机，具备 sudo 权限。
- 一个指向该主机公网 IP 的域名 DNS 记录。
- 云安全组和主机防火墙允许公网 TCP 80、443 入站。
- 管理用 SSH 端口只允许管理员自己的来源 IP；不要将应用端口 `8765` 开放到公网。
- Python 3.10 或更新版本、Git；本项目运行时只用 Python 标准库。
- Caddy 已按其官方文档从官方软件源安装。

先将包含此部署包的项目版本放到主机 `/opt/sensehome/repo`。下面的 systemd 单元按此路径运行。

## 配置凭据和服务

创建专用系统用户与密钥目录：

```bash
sudo useradd --system --user-group --home-dir /nonexistent --no-create-home --shell /usr/sbin/nologin sensehome
sudo install -d -o root -g sensehome -m 0750 /etc/sensehome
sudo install -o root -g sensehome -m 0640 \
  /opt/sensehome/repo/agentarts_assets/deploy/linux/gateway.env.example \
  /etc/sensehome/gateway.env
sudoedit /etc/sensehome/gateway.env
```

在云主机上分别生成两把不同的随机密钥，并填入 `SENSEHOME_OPERATOR_KEY` 与 `SENSEHOME_TOOL_KEY`：

```bash
python3 -c 'import secrets; print(secrets.token_urlsafe(32))'
```

`AGENTARTS_WORKFLOW_URL` 和 `AGENTARTS_RUNTIME_KEY` 在 AgentArts 工作流部署后一起填写；URL 必须使用 HTTPS。未配置时网关仍可运行本地演示。不要把密钥写入 Git、命令参数、演示视频或聊天记录。

安装并启动服务：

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

systemd 启动前会检查两把访问密钥均已设置且彼此不同。服务不传 `--ha-url`，并通过 `ProtectSystem` 等 systemd 限制保护主机文件系统。

## 配置 HTTPS

先把 `Caddyfile.example` 中的 `demo.example.com` 替换为自己的域名，再安装配置并重载 Caddy：

```bash
sudo install -o root -g root -m 0644 \
  /opt/sensehome/repo/agentarts_assets/deploy/linux/Caddyfile.example \
  /etc/caddy/Caddyfile
sudoedit /etc/caddy/Caddyfile
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

Caddy 需要从公网取得证书，因此 DNS 必须先指向云主机，TCP 80 和 443 必须可达。外部检查 `https://你的域名/healthz` 应返回 `{"status": "ok"}`。

在 AgentArts 中登记 MCP 服务地址 `https://你的域名/mcp`，使用 `Authorization: Bearer <SENSEHOME_TOOL_KEY>`。MCP 只暴露只读查询和候选校验工具；设备执行确认仍由操作员页面完成。操作员页面使用独立的 `SENSEHOME_OPERATOR_KEY`。

查看服务日志：

```bash
sudo journalctl -u sensehome-gateway.service -n 100 --no-pager
```

### 部署后验收

从受信任的云主机管理终端执行只读检查。按提示从 `/etc/sensehome/gateway.env` 输入两把密钥；终端输入不回显，命令和结果也不会显示密钥：

```bash
read -r -s -p 'SENSEHOME_TOOL_KEY: ' SENSEHOME_TOOL_KEY; echo
read -r -s -p 'SENSEHOME_OPERATOR_KEY: ' SENSEHOME_OPERATOR_KEY; echo
export SENSEHOME_TOOL_KEY SENSEHOME_OPERATOR_KEY
python3 /opt/sensehome/repo/agentarts_assets/deploy/linux/verify_gateway.py --base-url https://你的域名
unset SENSEHOME_TOOL_KEY SENSEHOME_OPERATOR_KEY
```

脚本检查 HTTPS 健康接口、匿名访问拒绝、MCP 初始化、工具列表、软件模拟设备只读查询，以及操作员密钥不能调用 MCP。脚本拒绝 HTTP 重定向，避免认证请求携带的工具密钥被转发到其他地址。所有检查通过时退出码为 0；任一检查失败会输出不含凭据的错误摘要并以非零状态退出。若只是本机回环测试，可加 `--allow-local-http` 且将 URL 设为 `http://127.0.0.1:8765`；该选项不允许远程 HTTP。

运行本地验收脚本测试（需要仓库副本和 Python 3.10+）：

```bash
cd /opt/sensehome/repo
python3 -m unittest agentarts_assets.deploy.linux.test_verify_gateway -v
```

公网演示只使用软件模拟数据。不要添加 `--ha-url`，不要把家庭 HA、真实实体、家庭网络或 HA 令牌暴露给公网 AgentArts。
