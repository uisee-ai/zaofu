# 快速开始

[English](quickstart.en.md) · [首页](../../README.zh-CN.md) · [架构](architecture.md)

先让 Main Agent 读一个文件，再找两位评审检查边界条件，最后核对一次真实的代码改动。
本例的笔记可以归档。我们要加一个撤销操作，并确保重复点击不会产生副本。

## 1. 安装工作台

在 Linux 或 macOS 上准备好 Bash、Git、Python 3、curl、tar、tmux 和网络连接。
用普通账号安装。示例要求 Git 支持 `git init -b`，并已配置提交者姓名和邮箱。

```bash
git clone --branch dev_nightly_1225 https://github.com/uisee-ai/zaofu.git
cd zaofu
./install.sh --mode standalone
```

看到 `Dashboard ready` 后，打开[本机工作台](http://127.0.0.1:8001/)。
全新独立工作区的用户名和密码都是 `zaofu`。完成或跳过向导，立即到 **Settings → Security → Password** 修改密码并重新登录。
本文采用英文界面，可在 **Settings → Language** 切换。

保留本机监听。远程使用时，在浏览器所在的电脑运行
`ssh -N -L 127.0.0.1:8002:127.0.0.1:8001 user@your-node`，替换登录名和主机，
保持连接并打开[转发地址](http://127.0.0.1:8002/)。
下文的仓库、命令和助手都在工作台主机上。

本例使用 Codex。用运行工作台的账号安装并登录 Codex，在 **Settings → Providers** 核对。
调用助手会消耗模型额度。请只接入可信仓库，智能体能按授予的权限执行命令和修改文件。

## 2. 接入一个仓库

**已有测试仓库**可以直接在左上角选择 **Add Project**，输入服务端绝对路径，点击 **Inspect**。
检查默认分支和助手，按提示 **Open** 或 **Initialize & Open**。初始化可能写入配置、角色说明和 Git 钩子。
可以直接进入第 3 节，用自己项目里的问题替换示例。后续命令仅用于下面新建的示例仓库。

**跟做笔记示例**时，请在 ZaoFu 安装目录下打开一个 Bash 终端，用同一终端执行后续命令。
下面的命令会为 Notes 创建一个独立的临时 Git 仓库，并保存安装目录的路径。

```bash
export ZAOFU_ROOT="$PWD"
export PATH="$ZAOFU_ROOT/.venv/bin:$PATH"
demo=$(mktemp -d "$HOME/zaofu-notes.XXXXXX") && cd "$demo" || exit 1
git init -b main
mkdir src tests
printf '__pycache__/\n/run-data/\n' > .gitignore
cat > README.md <<'END'
# Notes

Undo restores an archived note to its original position within 10 seconds.
A second click must never create a duplicate. At 10 seconds the note stays archived.
END
cat > src/notes.py <<'END'
def archive(notes, index, now):
    return (notes.pop(index), index, now)
END
cat > tests/test_notes.py <<'END'
import unittest

from src.notes import archive


class NotesTest(unittest.TestCase):
    def test_archive(self):
        notes = ["A", "B", "C"]
        self.assertEqual(archive(notes, 1, 0), ("B", 1, 0))
        self.assertEqual(notes, ["A", "C"])
END
cat > undo.md <<'END'
# Undo an archived note

## Goal
Implement undo(notes, ticket, now) in src/notes.py. The ticket comes from archive.
Each note is a unique string. Timestamps are seconds. Use Python 3, no dependencies.

## Acceptance criteria
- AC-1. Restore the note to its original position before 10 seconds and return True.
- AC-2. A second click returns False and never duplicates the note.
- AC-3. At 10 seconds or later return False and keep the note archived.

## Scope
Only src/notes.py and tests/test_notes.py. Keep archive unchanged.

## Verification
Add unittest cases for all three criteria. Run python3 -m unittest discover -s tests
END
git add -- .gitignore README.md undo.md src tests
git commit -m "test: document the archive behavior" -- .gitignore README.md undo.md src tests
python3 -m unittest discover -s tests
```

应该看到一个测试通过。用轻量 PRD 工作流接入这个仓库，并登记到当前工作区。

```bash
zf project init --root . --name Notes --kind prd --tier light \
  --backend codex --stack python --state-dir run-data --workspace-register
git status --short
```

检查新增文件。示例配置把运行数据放在已忽略的 `run-data/`，其他项目以 `zf.yaml` 的 `project.state_dir` 为准。
仅在新建的示例仓库中提交刚生成的配置与说明。完成后工作树应当干净。

```bash
git add -- AGENTS.md CLAUDE.md app controllers docs src tests yoke zf.yaml
git diff --cached --stat
git commit -m "chore: initialize the isolated workflow example" -- AGENTS.md CLAUDE.md app controllers docs src tests yoke zf.yaml
git status --short
```

## 3. 在同一条对话里评审

> 第 1 节安装的是 `dev_nightly_1225`。如果你的工作台仍显示 **Team** 面板，第 4 步请用 **Team → Assign** 派工，在 **Team progress** 查看结果。下文的 `/swarm lite` 和 HTML 对比预览适用于第 1 节安装的版本。

1. 刷新工作台，选择 **Notes → Chat**。确认分支是 `main`，选择可用的 Codex 模型和 **Plan** 权限。
2. 输入 `@READ` 并选中 `README.md`，提问「按这个文件的约定，撤销归档应该怎么工作？用一句话回答，先不要改文件。」
3. 对照文件核实回复。不到 10 秒才能恢复原位，重复点击不会生成副本，到第 10 秒就已超时。
4. 在对话框输入 `/assign` 和问题，选择 **评审 · 只读**。只读委托沿用当前对话的工作树，在 **更多设置** 中确认执行工具为 **Codex**。按下表分别派工，点 **派给成员** 后就能指派下一位。

| 名称 | 问题 |
| --- | --- |
| Edge cases | 读 README.md。怎样测试重复点击撤销？ |
| Timing | 读 README.md。正好过去 10 秒时笔记应在哪里？ |

在对话的 **Subagents** 等两位成员都显示 **Replied**。检查回复和 **Net file changes: 0**。
预期一条笔记最多恢复一次，过期后仍处于归档状态。这时还没有实现撤销。

也可以输入 `/swarm lite 请两位成员阅读 README.md 并评估撤销规则`，确认只读范围后打开看板。Lite 直接汇总两份意见，需要独立复核时用 `/swarm`。验收后，在原对话和工作树中输入「按刚才验收的方案实现」，发送前可以移除自动附上的引用。

## 4. 审批并启动开发

打开示例仓库的 `undo.md`，核对三条验收条件。在刚才的终端中记录基线，再提交方案供审阅。

```bash
baseline=$(git rev-parse HEAD)
```

```bash
zf workflow run --kind prd --from undo.md --task PRD-UNDO \
  --scope src/notes.py --scope tests/test_notes.py \
  --verification 'python3 -m unittest discover -s tests' --propose
```

回到 **Notes → Chat**，选择项目的默认对话（初始名称为 **Agent**）。
命令行提交的方案会出现在这里。依次点击 **Review workflow → Preview Workflow → Prepare execution plan**。
在 **Work items → Workflows** 里也可以找到生成的方案。此时还没启动开发。

- 核对任务编号 `PRD-UNDO`，确认修改范围仅包含 `src/notes.py` 和 `tests/test_notes.py`。
- 确认有独立验证和最终评审。阅读 **Launch impact**，检查配置变更和交付策略。
  范围或策略不合适时，先用 **Ask Agent to revise** 修订并重新审阅。
- 示例路线交付候选代码，可能自动合入本地 `main`。确认同意后点 **Approve and start**。
  如出现 Codex 的目录信任提示，先核对路径确实属于这个示例。

## 5. 验收交付

如果 Main Agent 回复了 HTML，点卡片上的 **预览** 即可交互，切换到 **源码** 可以复制或下载原文。用 **编辑副本 → 预览更改** 比较版本。副本只保留在当前页面和对话工作树中，刷新或切换上下文后会清除。**反馈** 会把版本引用放入草稿，确认后再发送。下载后在浏览器直接打开的文件不受预览沙箱保护。

打开 **Work items → Workflows**，选择对应运行。用 **Activity** 跟踪执行，通过 **View loop timeline** 进入 **Loop**。
先看子任务的开发和验证，再看父级 `PRD-UNDO` 的候选验证与最终评审。
如果路线要求单独批准合并，先核对候选提交、测试和目标分支，再决定是否批准。

交付后，在 **Artifacts** 中找到 **Shipped commit · main** 和 **Completion receipt**。
在同一终端确认当前分支是 `main`，且源码和测试没有未提交的改动，再检查交付版本。

```bash
git branch --show-current
git diff --exit-code HEAD -- src tests
git log -1 --oneline main
git diff --name-only "$baseline" main
python3 -m unittest discover -s tests
```

提交应和交付记录一致，差异只涉及约定的两个文件，所有测试都应通过。
尤其要检查连续撤销两次只恢复一份笔记，第 10 秒撤销失败。

## 排查与停止

- **没有回复**。确认实际运行工作台的账号已登录 Codex。沙箱探测失败时运行 `zf doctor provider --backend codex`。
  在 Ubuntu 24.04 上也可从安装目录运行 `bash scripts/setup-codex-sandbox.sh --check`，请管理员检查缺失的依赖和 AppArmor 配置。
- **任务停住**。到 **Inbox** 或 **Loop → Conditions** 检查审批、失败原因和重试条件。单个任务通过还需核对父级验收和交付记录。
- **停止**。确认工作已结束，在示例项目目录执行 `zf stop --include-run-manager` 停止仍活跃的运行时。
  在安装目录执行 `bash tools/start-webkanban.sh --stop --port 8001` 停止工作台。自定义端口时按实际端口替换。

[了解工作流如何调度和验证](architecture.md)
