# Main Agent timeline dividers
> 状态: done
> 实现 commit: fd815bd2 fix: restore Main Agent conversation dividers after reload

Approved in webchat 01a21ba3-943a-7942-8fcd-2a1208fe2b6e. Limit changes to Main Agent timeline history.

- Reproduce compact and clear in the in-app browser -> verify: original records exist while both markers disappear on reload.
- Restore scoped history -> verify: correct summary per action, exact order and no duplicates, including existing threads. Leave provider inputs untouched.
- Rebuild and redeploy -> verify: reload, switch threads, return and restart the isolated service. Compare original browser screenshots and check the existing dashboard.

## Verification · 2026-12-20 UTC

- Baseline 8ce3b0aa lost each marker on reload. With the same database, upgrading and reloading restored both markers and the original summary without reissuing the commands.
- The in-app browser and real Codex in Plan mode verified two independent summaries (北辰 17 and 云帆 23), two clear markers in order, zero duplicate entries on empty compact, an empty sibling thread, return, repeated refresh, service restart, navigation and a fresh tab. A post-clear recall probe returned UNKNOWN. Provider input isolation is also asserted in tests.
- The local 8001 dashboard was redeployed and passed readiness and login-page checks. Chat actions ran on an isolated project with the same source and Web build. Docker was unavailable. The browser exercise used the requested built-in browser.
- Both added regression tests failed on the baseline. All 97 focused Python tests passed on the fix. Web type checking, unit tests, build and bundle checks passed. Premerge checks passed 55 with 1 skipped.
- Broader dev-verify run against HEAD before committing returned nonzero with 1,943 passed, 1 skipped and 11 failed. A clean baseline rerun of the four affected modules returned 86 passed and the identical 11 failures in candidate host binding, project integrations, task host actions and reader snapshots. Several require Linux procfs.
- Local evidence bundle main-agent-dividers-20261220T021643Z contains main-agent-history.html, 26 original JPEGs, evidence.json and SHA256SUMS. Verified image hashes, archive contents and report controls in a model test. The browser disallowed direct file URL preview.
