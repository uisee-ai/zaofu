# 安装 ZaoFu 并登录

[English](install.en.md) · [入门](README.md) · [第一个项目](../01-quickstart.md)

## 在一台机器上安装

个人使用选 **standalone**，工作台、终端和命令行都在同一台机器上运行。把 ZaoFu 源码和要交给智能体处理的项目放在不同目录。在 Linux 或 macOS 上使用普通用户，确认 Bash、Git、Python 3、curl、tmux 和 tar 在 `PATH` 中。Ubuntu 缺少工具时，可由管理员运行 `sudo apt install python3 curl git tmux tar`。ZaoFu 需要 Python 3.11 或更高版本。

```bash
git clone --branch dev_nightly_1225 https://github.com/uisee-ai/zaofu.git
cd zaofu
./install.sh --mode standalone --yes
.venv/bin/zf --version
curl -fsS http://127.0.0.1:8001/readyz
```

已有这份源码可以从根目录的 `./install.sh` 开始。单独运行脚本可打开交互菜单。`--yes` 适合无人值守安装。脚本复用现有工具，按需将 uv 和 Herdr 安装到 `~/.local/bin`。如果找不到 Node.js 22+ 和 npm，会在用户目录准备 Node.js 22。使用 nvm 时，先在当前终端加载所需版本。

[安装器](../../../install.sh)会同步锁定的 Python 依赖，检查 Herdr 协议，执行 `npm ci` 并构建前端，最后通过用户的 tmux 会话启动工作台。请保留源码目录。若 `~/.local/bin/zf` 未被占用，安装器会将它链接到当前安装。要在当前终端使用 `zf`，可以执行 `source .venv/bin/activate`。

## 打开工作台并修改密码

看到 `Dashboard ready` 和 `{"ok":true}` 后，在同一台机器上打开[工作台](http://127.0.0.1:8001/)。如果在另一台机器上安装，保留默认回环地址。在**运行浏览器的电脑**上打开终端，将 `user@your-node` 替换成自己的 SSH 登录地址。

```bash
ssh -N -L 127.0.0.1:8002:127.0.0.1:8001 user@your-node
```

保持这个 SSH 会话，打开[转发后的页面](http://127.0.0.1:8002/)。若安装时指定 `--port 18473`，把转发命令最后的 `8001` 换成 `18473`。添加项目时填写运行 ZaoFu 那台机器上的路径。

独立安装的新工作区首次登录时，用户名和密码均为 `zaofu`。登录后可以完成或跳过首次设置向导。**立即在「设置 → 安全 → 密码」修改密码**，然后重新登录。改密会退出已有会话。默认密码无效时，先检查端口和工作区。已有工作区可能沿用密码或令牌。忘记本地密码时，先停止工作台，在相同的工作区环境中运行 `.venv/bin/zf web --reset-password`，然后重新启动。拥有写权限的会话可以控制终端。请妥善保管可能含访问链接的启动日志。

## 分三步检查安装

| 检查 | 成功说明 | 失败时先检查 |
| --- | --- | --- |
| 请求 `/readyz` 并登录 | 可以打开工作区 | 端口和工作区目录内的 `install-web-<port>.log` |
| 运行 `.venv/bin/python -m zf.web.project_sandbox` | 主智能体可以在隔离环境执行测试命令 | 检查启动告警和 Linux 的 bubblewrap 支持 |
| 登录模型 CLI，在[项目对话](../01-quickstart.md)发送一句只读请求 | 所选模型在该项目能回复 | 编程助手、账号、网络和模型，参见[模型预检](../16-real-codex-provider-preflight.md) |

请在工作台所在主机安装并登录所需的 CLI。Codex 可用 `codex login status` 查看登录状态，Antigravity 可用 `agy models` 查看模型。再[用文件问题核对实际回复](../01-quickstart.md#核对真实回复)。安装器发现 Codex 后会探测沙箱启动。Ubuntu 24.04 上如需授权修复，可以用 `./install.sh --yes --setup-sandbox` 安装缺失的系统包并加载发行版的 AppArmor 配置。已完成构建时可加 `--skip-deps --no-start`。单独使用 `--yes` 会保留宿主机设置。探测失败时，工作台仍可能可用，但项目命令会受限。

## 网络受限与安装重试

网络恢复后保留 uv 和 npm 缓存，重复原命令。如果自定义过 `UV_CACHE_DIR` 或 `npm_config_cache`，请保持路径一致。下载命令最多尝试三次。构建、服务启动和注册失败需要单独排查。

- 只有下载依赖需要代理时，用 `https_proxy=http://proxy.example.com:9093 ./install.sh --mode standalone --yes --no-start`，替换为自己的代理地址。构建完成后，在没有临时代理的环境中执行 `./install.sh --mode standalone --yes --skip-deps`，让服务继承正常的运行环境。
- 已有兼容的 Claude Code CLI，但 Claude SDK 预编译包下载停滞时，可在安装命令前加 `UV_NO_BINARY_PACKAGE=claude-agent-sdk`，用锁定的源码包构建 SDK。请另行检查 CLI 能否工作。
- `--pypi-mirror HTTPS_URL` 只从指定镜像获取和锁文件哈希匹配的 wheel。其他依赖仍需访问各自的下载源。不要把凭据写进 URL。必要时用 `UV_PYTHON` 选定解释器。
- [Herdr 安装脚本](../../../tools/install_herdr.py)会对固定版本 0.9.5 校验 SHA256 并探测协议。已有兼容版本会被复用，不兼容版本需要用户修复。`--skip-deps` 仍检查 Herdr，并要求已有完整构建。

## 将本地节点注册到 Controller

先在 Controller 完成登录、准入和 **external Workspace** 审批。安装器不申请管理员权限，
不把邮箱/用户密码传给节点，不代替后台审核。获取 Controller HTTPS origin、Keycloak realm
issuer 和已批准 Workspace ID 后执行：

```bash
./install.sh --mode observed \
  --endpoint https://controller.example.com \
  --issuer https://identity.example.com/realms/zaofu \
  --workspace-id YOUR_APPROVED_WORKSPACE_ID \
  --project YOUR_LOCAL_REGISTRY_PROJECT_ID
```

`--project` 可以重复；省略表示空项目授权，只采集实例心跳，不扫描所有项目。
`--model-mode self_managed_cli` 是默认模型接入方式，也可明确选择 `self_managed_api`
或 `managed_cpa`；模型来源不改变 observed 管理权限，也不会自动注入 CPA 凭据。

首次执行生成 `<workspace-home>/controller/zf.yaml` 和安装公钥。将公钥及明确的项目范围提交给
Controller 所有者签发注册码。未给注册码时退出码为 **3**，明确显示待注册，不启动进程，
也不声称节点上线。将注册码存入当前用户拥有的 0600 普通文件后继续：

```bash
# /private/enrollment-code 由用户安全保存，不在命令行粘贴其内容
chmod 600 /private/enrollment-code
./install.sh --mode observed --skip-deps --code-file /private/enrollment-code
```

若使用自定义 `--workspace-home` 或 `--workspace-config /path/to/zf.yaml`，每次都传相同路径。
配置只使用现有 WorkspaceConfig，不建立第二份安装模式配置。已有配置保持原样；改变目标、
计量模式或项目集合的冲突参数会被拒绝。注册码的消费、私钥、凭据和 ACK 由现有
`zf controller installation-key/enroll/status/sync` 处理；同步成功后启动 `sync --watch`。
注册失败、凭据失效、Controller 不可达或未确认同步均返回非零，不自动改为 standalone。

observed 只增加观测，不获得执行限额等全面托管权限。全面托管仍需服务端授权与本地显式
`takeover`，绑定与接管行为见 [managed 验证用例](../../../tests/test_controller_managed.py)。已有 managed
绑定、云端机器身份或受保护的系统配置会阻止本脚本启动，损坏绑定也不会被当成 standalone。

## 重复执行、停止和更新

- 重复安装保留 Workspace、配置、安装身份和 Provider 登录。不会拉取新源码、清理数据或覆盖配置。
- 默认不替换已有 tmux 会话或占用端口的服务；启动冲突会返回非零。`--no-start` 适合只更新依赖和构建。
- Web 使用 `zf-web-<port>`，observed Connector 使用 `zf-controller-<port>`；均是用户 tmux 会话，
  独立安装时可以用 `--autostart` 启用 Linux 用户登录自启动。停止采集会保留 Controller 注册。
- 要更换模式或撤销纳管，沿用 `zf controller drain/unenroll`，不要删除绑定文件来绕过权限。
- 本机断网后的 observed/managed 行为由现有 Connector 决定，安装器不实现新恢复策略。

```bash
# 查看状态、停止、重新启动独立工作台。自定义端口时替换 8001。
bash tools/start-webkanban.sh --status --port 8001
bash tools/start-webkanban.sh --stop --port 8001
./install.sh --mode standalone --yes --skip-deps --port 8001
```

诊断使用 `<workspace-home>/install-web-<port>.log`、`webkanban-<port>.log` 和
`controller-<port>.log`。这些文件可能包含访问链接，应按私有文件处理。CLI/配置详细合同见
[Connector 配置](../../../src/zf/core/config/controller_workspace.py)和[命令实现](../../../src/zf/cli/controller_workspace.py)。

## 卸载 ZaoFu

菜单选择 **4) Remove ZaoFu**，或在要卸载的源码目录中执行：

```bash
./install.sh remove                         # 先显示计划，交互确认默认 No
./install.sh remove --yes                   # 自动化：确认执行卸载
./install.sh --mode remove --yes            # 等价形式
```

自定义 Workspace 需传原来的 `--workspace-home PATH`。卸载会停止该源码目录启动并标记归属
的 Dashboard/Connector tmux 服务（包括不同端口），删除该目录的 `.venv`、`web/node_modules`
和 `web/dist`。源码、Project、Workspace、访问令牌、Provider 登录和共享的 uv、Node、Herdr
全部保留；不会删除 checkout 或执行系统包卸载。重新运行 `./install.sh` 可以恢复运行环境。

卸载不下载/安装依赖，重复执行不会删除保留数据。非交互缺少 `--yes` 时仅输出计划并返回
非零；交互选择 No 时没有停止/删除副作用。正常完成才输出 `ZaoFu runtime removed`。

为保护仍在使用的安装，发现活跃 Project runtime、未 Stop CLI 的 Web Terminal、其他使用该
checkout 的进程、符号链接目标或项目/Workspace 数据落入待删目录时会拒绝删除。状态目录按
Project `zf.yaml` 解析，不假设 `.zf`。旧启动器创建且没有归属标记的服务应先明确停止，再卸载；
脚本不会仅凭相似的 session 名称终止进程。

managed/cloud 绑定仍需先完成既有 Controller 生命周期；本地卸载不绕过纳管边界。observed
卸载只停止本地采集，保留注册凭据和待发送数据，不会自动撤销 Controller 中的身份。
