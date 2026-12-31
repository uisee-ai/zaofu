# Stable viewport units in Main Agent HTML preview

> 状态: active

- Replay the original Papertrail response -> verify: reproduce the rejection before making changes and retain the original HTML for comparison.
- Open an inline HTML preview with viewport height units -> verify: preserve CSS viewport behavior, constrain the viewport, keep long content reachable and prevent feedback between content and frame height.
- Check preview boundaries -> verify: retain sandbox, CSP, message boundaries and existing safety guards. Recheck ordinary auto-sized content.
- Open Preview HTML from the same Main Agent turn in the in-app browser -> verify: no source editing, keyboard cancellation and successful partial archive with the locked file retained.
