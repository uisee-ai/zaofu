# 从第一次登录到项目对话

[English](01-quickstart.en.md) · [手册首页](00-index.md) · [安装与远程连接](getting-started/install.md) · [视频目录](showcases/README.md)

示例使用浏览器操作工作台。安装在新 Ubuntu 机器上验证，助手对话在本机的独立示例仓库中完成。截图采用英文界面，正文保留按钮原文。可以在 **Settings → Language** 切换界面语言。已有项目的用户可以直接跳到[用 Main Agent 读项目](#用-main-agent-读项目)。

## 第一次登录

1. 按[安装说明](getting-started/install.md)启动工作台。打开终端输出的地址。新建的独立工作区首次登录时，用户名和密码均为 `zaofu`。
2. 在 **Choose a coding assistant** 中选一项显示 **CLI detected** 的助手。单助手即可开始。要用 **Mixed team**，需再提供一个可用的 CLI。检测结果来自服务器的 `PATH`。
3. 点 **Continue →**。在 **Environment check** 查看 tmux 的结果，再点 **Enter workspace**。用 **Skip all** 跳过向导后，还可以在 **Settings → Providers** 查看助手。
4. 进入 **Settings → Security → Password**，输入旧密码和两次新密码，点 **Update password**，重新登录。请在接入项目之前完成这一步。

[![向导列出服务器检测到的助手](assets/tour/setup-assistant.png)](assets/tour/setup.mp4)

[观看首次设置](assets/tour/setup.mp4) · [查看改密表单](assets/tour/setup-security.png)

## 添加一个项目

在**运行工作台的机器**上选择一个已有 Git 提交的测试仓库。也可以用下面的命令准备一个新的示例。请先配置好 Git 提交身份，并使用空闲路径。

```bash
mkdir -p "$HOME/zf-lab" &&
mkdir "$HOME/zf-lab/word-count" &&
cd "$HOME/zf-lab/word-count" &&
git init -b main &&
cat > README.md <<'EOF' &&
# Word count

Count words in standard input. A word is a run of non-whitespace characters.
Write the count as a decimal integer on a line of its own. Do not print a prompt.

## Acceptance examples

| Input | Output |
|---|---|
| empty | 0 |
| `red  blue   green` | 3 |
| `sun\tmoon\nstar  sky` | 4 |

Use Python 3 and the standard library. The entry point will be `src/counter.py`.
EOF
git add -- README.md &&
git commit -m "docs: describe the word counter" -- README.md &&
pwd
```

在工作区点 **Add Project**。把 `pwd` 的输出粘贴到 **Server project path**，点 **Inspect**。已有项目时从左上角的项目选择器添加或切换。录像中使用独立的临时目录，路径和你的机器会有差别。

| 检查结果 | 接下来做什么 |
| --- | --- |
| 没有 `zf.yaml` | 检查名称，选择 **Python**，填写可选的项目简介，确认 **Primary provider**（录像中选 Codex），点 **Initialize & Open**。 |
| 有配置，缺运行状态 | 确认配置和状态目录确属这个项目，再按提示初始化。 |
| 可以注册或已注册 | 用 **Register** 或 **Open** 的相应操作打开，保留已有配置。 |
| **Blocked** 或需要解锁 | 展开诊断，核对服务端路径、文件权限、Git 状态及当前会话的写权限。 |

[![Inspect 返回项目路径、配置、技术栈和助手选择](assets/tour/project-inspect.png)](assets/tour/project.mp4)

初始化后进入 **Overview**。工作台可能生成配置、角色说明、Skill 和 Git 钩子。请在项目目录执行 `git status --short` 和 `zf validate`，审阅生成文件。按 `zf.yaml` 的 `project.state_dir` 识别运行数据，逐项选择要提交的源码文件。此时任务数为零很正常。

## 用 Main Agent 读项目

1. 点击左侧 **Chat**，确认项目名和下方的 Git 分支。点 **New chat** 可以另开会话。原会话的需求卡片保留在原来的对话里。
2. 打开输入框旁的权限菜单。第一次阅读项目选 **Plan**。**Ask** 允许在项目规则约束下写入指定路径。**Full Access** 可以在当前项目运行命令和修改文件，请先检查工作树。读取其他目录还要单独授权。
3. 点击 **@ Files** 或输入 `@READ`，选择 `@README.md`。**/ Commands** 可查看当前助手支持的命令。用模型选择器确认助手、模型和推理强度。
4. 已完成模型登录时，输入下面的请求并点 **Send message**。检查助手的答复是否列出两个可执行的例子。看到自己的提问或 **Thinking** 只能说明请求已提交。

> 参考 @README.md，为从标准输入统计单词数的 Python 命令行工具列出两个验收用例，分别覆盖空输入和连续空格。先不要修改文件，也不要启动工作流。

[![Chat 的权限菜单，包含 Plan、Ask 和 Full Access](assets/tour/chat-permissions.png)](assets/tour/chat.mp4)

[查看项目对话](assets/tour/project-chat.png) · [查看文件选择](assets/tour/chat-files.png) · [观看准备提问](assets/tour/chat.mp4)

## 核对真实回复

可以用上面 README 的例子检验助手，确认读到了正确的文件后再考虑开放写入。这两段录像在已登录 CLI 的本机工作台完成。可用模型以你的账号为准。

### Codex

另开对话，在模型菜单选 **Codex**、模型和推理强度，确认权限为 **Plan**。引用 `@README.md`，发送「只读。用两行列出前两个验收例子和对应的输出。」空输入应得到 `0`，`red  blue   green` 应得到 `3`。比较提问前后的 `git status --short`。这次只读对话应保留初始化后的文件状态。

[![Codex 在项目对话中返回前两个例子的计数](assets/tour/codex-answer.png)](assets/tour/codex.mp4)

[查看模型菜单](assets/tour/codex-picker.png) · [观看提问和回复](assets/tour/codex.mp4)

### Antigravity

选择 **Antigravity** 和账号可用的模型。用 **Plan** 提问「只读 README.md。最后一个例子覆盖哪些分隔符？预期输出是多少？」打开 **Conversations**，选择对话，展开 **Worked for …**，点击 **File README.md** 核对原文。制表符、换行和连续空格分隔了四个单词。

[![展开 Antigravity 的文件读取记录，对照原文和回答](assets/tour/antigravity-file.png)](assets/tour/antigravity.mp4)

[回看回复和文件记录](assets/tour/antigravity.mp4) · [查找对话](assets/tour/antigravity-threads.png)

录像里的 `Whitespace review` 通过已认证的 Main Agent `chat-orchestrator` 操作发起，使用 `antigravity-headless`、`gemini-3.8-flash-medium` 和 `read_only`。录像从重新打开对话开始。输入框旁显示的是**下一条消息**的模型。示例中这里显示 Neon，实际请求时该账号无权使用它。

如果选择器里找不到模型或请求返回 `403`，在运行工作台的主机上执行 `agy models`。[模型列表查询](../../src/zf/web/main_bot_runtime.py)超时后，选择器可能显示备用列表。请用账号有权调用的模型试发一条简短请求。下面的独立 CLI 检查会消耗额度，请在示例仓库里运行，按需替换模型 ID。

```bash
agy --mode plan --model gemini-3.8-flash-medium \
  --print 'Read only README.md and report the three expected counts. One short line. No changes.'
```

如果遇到 `401`，用运行工作台的用户重新登录助手。遇到 `bwrap: loopback` 请检查[项目命令隔离](getting-started/install.md)。

## 选下一步

- 已有需求文本，或暂时没有可用模型，直接[手写 PRD 并生成待审批的方案](getting-started/first-verified-delivery.md)。
- 需要多人澄清范围，先[创建 Channel](workflows/channel-to-prd.md)。要给多位智能体分工，查看 [Team 与 Swarm](workflows/team.md)。
- 已有任务或运行记录，从[工作项与 Loop](06-web-observability-e2e.md)查进度和证据。需要原生 CLI 界面时打开 [Web Terminal](24-web-terminal.md)。
- 偏好命令行，可以[在独立仓库预览一条路线](../../README.zh-CN.md#预览工作流)，再看[项目配置和启动选项](20-project-bootstrap-workflow-ignition.md)。
