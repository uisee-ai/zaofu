# 安装并打开工作台

[English](install.en.md) · [入门](README.md) · [接入第一个项目](../01-quickstart.md)

个人使用可以将工作台安装在自己的电脑或一台能通过 SSH 访问的服务器上。浏览器可以在另一台电脑上，代码库和编程助手放在运行工作台的机器上。

## 安装

在 Linux 或 macOS 上使用普通用户，准备 Bash、Git、Python 3、curl、tar、tmux 和网络连接。安装目录与交给智能体处理的仓库分开。已有这份源码时，直接在根目录执行最后一行。

```bash
git clone --branch dev_nightly_1225 https://github.com/uisee-ai/zaofu.git
cd zaofu
./install.sh --mode standalone
```

[安装器](../../../install.sh)会复用可用的工具，按需准备 uv、Herdr 和 Node.js，安装锁定的依赖，构建前端，并在用户的 tmux 会话中启动工作台。应用使用 Python 3.11 或更高版本。请保留安装目录。

## 连接并修改密码

看到 `Dashboard ready` 后，在同一台机器上打开[工作台](http://127.0.0.1:8001/)。如果安装在远程主机上，保留默认回环监听。在**运行浏览器的电脑**上执行下面一行，把 `user@your-node` 换为自己的 SSH 登录地址。

```bash
ssh -N -L 127.0.0.1:8002:127.0.0.1:8001 user@your-node
```

保持 SSH 会话，打开[转发后的工作台](http://127.0.0.1:8002/)。服务端使用自定义端口时，替换转发命令最后的 `8001`。

全新独立工作区的用户名和密码都是 `zaofu`。完成或跳过引导后，立即在 **Settings → Security → Password** 修改密码，重新登录。改密会退出已有会话。已有工作区沿用原有登录方式。拥有写入权限的用户可以控制终端，请勿公开访问链接或启动日志。

[![首次设置中的助手选择](../assets/tour/setup-assistant.png)](../assets/tour/setup.mp4)

## 确认已经可以工作

| 你要验证什么 | 怎样检查 |
| --- | --- |
| 工作台可用 | 登录后看见工作区。打不开时，核对端口及工作区目录中的 `install-web-<port>.log`。 |
| 助手可以回答 | 在工作台主机上安装并登录助手，到 **Settings → Providers** 查看。用[只读提问](../01-quickstart.md#核对真实回复)检查账号能否使用所选模型。 |
| 助手可以运行项目命令 | 检查安装时的沙箱探测告警。在可信的测试项目里授权执行一项已知测试，展开对话里的命令和结果。依赖或主机隔离设置可能会阻止执行。 |

安装器检测到 Codex 时会尝试启动沙箱。Linux 上请注意 bubblewrap 相关告警。在 Ubuntu 24.04 上，管理员批准后可以用安装选项 `--setup-sandbox` 安装缺少的系统包并加载 AppArmor 配置。

## 重试、重启和移除

- **下载中断**　保留 uv 和 npm 缓存，联网后重试。若只有下载需要代理，先用 `https_proxy=http://proxy.example.com:9093 ./install.sh --mode standalone --no-start` 构建，再在正常网络环境中用 `./install.sh --mode standalone --skip-deps` 启动。
- **端口占用**　先确认现有服务归属。需要另选端口时在安装命令后加 `--port 18473`，按输出地址访问。安装器不会自动替换原有服务。
- **重启**　在原安装目录执行 `bash tools/start-webkanban.sh --stop --port 8001`，确认服务停止后用 `./install.sh --mode standalone --skip-deps` 复用已有构建。更换源码后请重新完整安装。自定义端口和工作区应保持一致。
- **移除本地运行环境**　结束活动任务和终端会话。在原安装目录运行 `./install.sh`，选 **Remove ZaoFu**，审阅将停止的服务和删除的文件后再确认。项目、工作区、源码、共享工具和助手登录信息会保留。

已有 Controller 绑定的部署应按管理方的流程办理停用和解绑。本地移除不会撤销注册。

<details>
<summary>接入 Controller 的部署</summary>

**Cloud** 打开托管工作区的申请入口，不在本地安装运行环境。**Observed** 用于登记本地实例并上报观测数据。先向管理员取得 Controller 地址、身份签发地址、获批的外部工作区编号和允许上报的项目编号。

```bash
./install.sh --mode observed \
  --endpoint https://controller.example.com \
  --issuer https://identity.example.com/realms/zaofu \
  --workspace-id YOUR_APPROVED_WORKSPACE_ID \
  --project YOUR_LOCAL_REGISTRY_PROJECT_ID
```

用多个 `--project` 指定获批的项目，省略时只上报实例心跳。首次未提供注册码时会生成配置和公钥，以状态码 3 退出，等待注册后再启动服务。将公钥和项目范围交给管理员。拿到注册码后，保存在当前用户拥有的私有文件中。

```bash
chmod 600 /private/enrollment-code
./install.sh --mode observed --skip-deps --code-file /private/enrollment-code
```

自定义工作区和配置路径时，两次都使用相同路径。检查首次同步是否成功，妥善保管私钥和注册码。全面托管需要另行审批和本地接管。

</details>

[添加一个仓库](../01-quickstart.md#添加一个项目) · [无需模型回复的快捷搜索演示](../workflows/quick-search.md)
