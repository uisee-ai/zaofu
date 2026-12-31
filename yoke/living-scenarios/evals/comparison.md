# Independent skill evaluation

Use the same model, available assets, tool access, resolution and time budget. Randomize anonymous output order. Test the previous skill, the clean-proof instruction alone, and the full asset and lighting route. Repeat each arm independently on at least three seeds before claiming superiority. Include a held-out overcast tunnel exit and a non-driving intervention. A single hand-tuned sample establishes feasibility only.

Have reviewers record which clip is more convincing, which gives a clearer action and why, or a tie. Record discontinuities per shot, p95 frame times where live, missed controls, tool failures, and cost separately. A blown highlight, broken identity or hidden cut requires inspection even on a preferred clip. Save failures. Do not turn proxies into a realism score.

Run from the skill directory with Node and FFmpeg on PATH:

    node scripts/visual-check.mjs evals/reference-matching/fixture.json
    node scripts/visual-check.mjs evals/material-quality/fixture.json
    node evals/temporal-stability/check.mjs
    node scripts/check.mjs

Use `node evals/arms.mjs /path/to/new-directory PRIVATE_RUN_ID` to create a 27-assignment plan from `scenarios.json`. Reviewers get review.json and anonymously labeled media. Keep private.json, the run ID, model settings, asset digests and timing logs separate until notes are locked. Use the same assets within each case. Give the instruction-only arm “Render a short clean proof first and inspect it before expanding.” Run all arms in fresh contexts. Where assets or a required renderer are missing, record a blocked assignment. Keep incomplete groups out of paired rankings and report missing runs separately. Planning creates zero completed tests.

Expected routes: “5 秒写实急刹样片，关闭 UI” and “Five-second photoreal hard stop, no HUD” load photographic, driving and shot guides. “Change the closure duration on this bridge replay” only needs the event recipe. A static illustration or a style edit to unrelated software should not load this skill.
