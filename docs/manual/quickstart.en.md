# Quickstart

[中文](quickstart.md) · [Home](../../README.md) · [Architecture](architecture.en.md)

Ask Main Agent to read a file, invite two reviewers to check the edge cases, then verify the delivered code.
The example app can archive a note. You’ll add Undo and check that clicking it twice restores just one copy.

## 1. Install the Dashboard

Use a regular account on Linux or macOS with Bash, Git, Python 3, curl, tar, tmux and internet access.
The example needs Git with `git init -b` support and a configured author name and email.

```bash
git clone --branch dev_nightly_1225 https://github.com/uisee-ai/zaofu.git
cd zaofu
./install.sh --mode standalone
```

When you see `Dashboard ready`, open the [local Dashboard](http://127.0.0.1:8001/).
A fresh standalone workspace uses `zaofu` for both username and password. Finish or skip the wizard,
immediately change the password under **Settings → Security → Password**, then sign in again.
This guide uses the English labels available under **Settings → Language**.

Keep the default loopback binding. For a remote installation, run
`ssh -N -L 127.0.0.1:8002:127.0.0.1:8001 user@your-node` on the computer running your browser.
Replace the login and host, keep the tunnel open and visit the [forwarded address](http://127.0.0.1:8002/).
Run the remaining commands and the coding assistant on the Dashboard host.

This example uses Codex. Install and sign in to Codex as the Dashboard user, then check **Settings → Providers**.
Agents use model quota and can run commands and edit files with the permissions you grant. Only connect trusted repositories.

## 2. Connect a repository

**Already have a test repository?** Choose **Add Project** in the top left, enter the absolute path on the host and click **Inspect**.
Check the branch and assistant, then select **Open** or **Initialize & Open**. Initialization can add configuration, role instructions and Git hooks.
Skip to step 3 and ask a question about your own project. The commands below are for a new example repository only.

**To try the Notes example**, start in the ZaoFu installation directory and keep using the same Bash terminal.
These commands save the installation path and create a separate temporary Git repository for Notes.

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

You should see one passing test. Initialize the lightweight PRD workflow and register the repository with your workspace.

```bash
zf project init --root . --name Notes --kind prd --tier light \
  --backend codex --stack python --state-dir run-data --workspace-register
git status --short
```

Inspect the generated files. This example stores runtime data in the ignored `run-data/` directory.
Other repositories use the `project.state_dir` setting in their own `zf.yaml`.
Commit the generated setup files only in the fresh example. Check that the working tree is clean.

```bash
git add -- AGENTS.md CLAUDE.md app controllers docs src tests yoke zf.yaml
git diff --cached --stat
git commit -m "chore: initialize the isolated workflow example" -- AGENTS.md CLAUDE.md app controllers docs src tests yoke zf.yaml
git status --short
```

## 3. Review the behavior in one conversation

> Step 1 installs `dev_nightly_1225`. If your Dashboard shows a **Team** panel, use **Team → Assign** in step 4 below and check **Team progress** for replies. The `/swarm lite` and HTML comparison examples use the version installed in step 1.

1. Refresh the Dashboard and open **Notes → Chat**. Check that the branch is `main`, choose an available Codex model and select **Plan**.
2. Type `@READ` and select `README.md`. Ask “How should Undo work? Summarize the rules in one line. Leave the files unchanged.”
3. Check the answer against the file. Undo restores the note to its original position before ten seconds, never duplicates it and expires at exactly ten seconds.
4. Type `/assign` followed by the question in Chat. Select **Review · Read only**. The review uses the current chat worktree. Check that **Settings** shows **Codex**. Dispatch each assignment below. You can start the second as soon as you click **Dispatch** for the first.

| Name | Question |
| --- | --- |
| Edge cases | Read README.md. How would you test a double click on Undo? |
| Timing | Read README.md. Where should the note be at exactly ten seconds? |

Wait for both members to show **Replied** under **Subagents** in Chat. Check the answers and **Net file changes: 0**.
Expect one restored note at most, with expired notes staying archived. The implementation still lies ahead.

Alternatively, send `/swarm lite Review the Undo rules in README.md with two workers`. Confirm the read-only scope and open the board. Lite combines both answers without independent QA. Use `/swarm` for a separate review. After accepting the delivery, type “Use the accepted plan” to see the removable quote in the same chat and checkout.

## 4. Review and start the workflow

Read the three acceptance criteria in `undo.md`. In the same terminal, save your baseline and submit a proposal for review.

```bash
baseline=$(git rev-parse HEAD)
```

```bash
zf workflow run --kind prd --from undo.md --task PRD-UNDO \
  --scope src/notes.py --scope tests/test_notes.py \
  --verification 'python3 -m unittest discover -s tests' --propose
```

Return to **Notes → Chat** and select the project’s default conversation, initially named **Agent**.
That’s where the CLI proposal appears. Select **Review workflow → Preview Workflow → Prepare execution plan**.
You can also find the prepared plan under **Work items → Workflows**. Development hasn’t started yet.

- Match the task ID `PRD-UNDO` and check that only `src/notes.py` and `tests/test_notes.py` are in scope.
- Look for independent verification and final review. Read **Launch impact** for configuration changes and delivery policy.
  If the scope or policy is wrong, select **Ask Agent to revise** and review the new version.
- This route delivers a code candidate and may merge it into local `main` automatically. If you agree, click **Approve and start**.
  If Codex asks you to trust a folder, check that it belongs to this example first.

## 5. Verify the delivery

If Main Agent returns HTML, select **Preview** on the card to interact with it. Use **Source** to copy or download the original. Choose **Edit copy → Preview changes** to compare versions. Copies last only until you reload or switch conversations or worktrees. **Feedback** adds a reference to your draft for review before sending. Downloaded files open outside the preview sandbox.

In **Work items → Workflows**, open the matching run. Follow **Activity** and select **View loop timeline** to open **Loop**.
Check the implementation and verification of the child task, then inspect candidate verification and final review for the parent `PRD-UNDO`.
If the route requires separate merge approval, inspect the candidate commit, tests and target branch before deciding.

After delivery, open **Artifacts** and look for **Shipped commit · main** and **Completion receipt**.
In the same terminal, confirm you’re on `main` with no uncommitted changes to the tracked source and tests, then check the delivery.

```bash
git branch --show-current
git diff --exit-code HEAD -- src tests
git log -1 --oneline main
git diff --name-only "$baseline" main
python3 -m unittest discover -s tests
```

Match the commit to the delivery record. Only the two agreed files should have changed and all tests should pass.
Check that two clicks restore a single copy and that Undo fails at ten seconds.

## Troubleshooting and shutdown

- **No reply.** Check the Codex login for the Dashboard user. For a restricted sandbox failure, run `zf doctor provider --backend codex`.
  On Ubuntu 24.04, run `bash scripts/setup-codex-sandbox.sh --check` in the installation directory and ask an administrator to check dependencies and AppArmor configuration.
- **Run stalled.** Look in **Inbox** or **Loop → Conditions** for approvals, failures and retry conditions. When a task passes, check the parent requirement and the delivery record too.
- **Shutdown.** Once work has ended, run `zf stop --include-run-manager` from the example project if its runtime is still active.
  To stop the Dashboard, run `bash tools/start-webkanban.sh --stop --port 8001` in the installation directory. Substitute your own port if needed.

[How ZaoFu schedules and verifies work](architecture.en.md)
