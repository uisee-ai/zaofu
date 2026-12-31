# Local defects

Reproduce in isolation with a minimal failing test. Record command, environment, expected vs observed behavior and the causal file/line. For high risk or a product tradeoff, report frequency, cause, risk and proposal for owner confirmation before changing production.

Keep existing checks and hooks intact. Run the new and affected tests after a minimal fix. Give red/green evidence and the exact `tested_sha` in the Delivery Receipt. Report a blocker if unverified. Only a dispatched worker may checkpoint, using `phase="reproduce"` only when required.
