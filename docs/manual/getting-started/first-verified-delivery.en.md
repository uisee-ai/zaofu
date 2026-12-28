# Verify a real delivery

[简体中文](first-verified-delivery.md) · [Manual](../00-index.en.md) · [Watch the delivery](../assets/tour/outcome.mp4)

A task passed. Did the code reach the branch? Compare two separate word counter runs to find out. To begin with a new requirement, follow the [quick search tour](../workflows/quick-search.en.md).

## Identify the version under review

In the recording, Codex delivered a Python word counter through a light PRD workflow in a separate repository named `counter-proof`. Only `src/counter.py` and `tests/test_counter.py` were in scope. The program counts whitespace-separated words and prints one integer.

| Input | Expected | What this checks |
| --- | ---: | --- |
| Empty input | 0 | No phantom word |
| `red  blue   green` | 3 | Repeated spaces separate words |
| `sun\tmoon\nstar  sky` | 4 | Tabs, newlines and spaces all work |
| Only spaces and tabs | 0 | Whitespace alone produces zero |

Here `\t` and `\n` represent an actual tab and newline. The first three examples have automated tests. The fourth is an additional input/output check.

## Read a task in progress

Filter **Work items → Workflows** by status. Open the goal and inspect its attempts in **Activity**. Note the project, task ID and run ID so you can find the same timeline in **Loop**.

[![Implementation and verification attempts on one task with the parent requirement on a separate row](../assets/tour/verified-verification.png)](../assets/tour/verified.mp4)

In the separate `counter-lab` project, a 720-second limit interrupted candidate verification on the parent after the child task passed. Only the child task had passed at that point. [Follow the run](../06-web-observability-e2e.en.md#follow-a-running-prd) to see where it stopped.

## Verify the delivered commit

1. Switch to `counter-proof`, open **Work items → Workflows → Completed** and select the finished word counter. Use your own names and IDs when reviewing your project.
2. In **Artifacts**, check the **Shipped commit · main** entry and **Completion receipt**. For projects that require merge approval, check the [delivery policy](../workflows/controlled-workflow-start.en.md) first.
3. Select **View loop timeline**. On the `PRD-COUNTER` row, open `verify-lane-0` and `judge-prd`. Inspect the source events for verification and final review. The parent shows **Goal complete**.
4. Compare the target branch with the delivery record. In this run the branch pointed to the recorded commit. Only the two agreed files changed. The candidate and the delivered version each passed three unit tests and four output checks.

[![Artifacts showing the shipped commit on main and the completion receipt](../assets/tour/outcome-artifacts.png)](../assets/tour/outcome.mp4)

[Final review](../assets/tour/outcome-final.png) · [Watch a run in progress](../assets/tour/running.mp4) · [Watch verification](../assets/tour/outcome.mp4)
