# Verify the shipped scene

Collect browser evidence from the delivery build. For comparisons keep the prior build intact and record version, seed, tick, viewport and camera. If a lens or composition changes, identify it. Keep reference images separate from observed renders.

| Probe | Check | Common correction |
| --- | --- | --- |
| Opening and hero frame | A viewer can locate the protagonist and action without reading | Align camera and leading lines, reduce competing HUD and highlights |
| Motion | Lamps, shadows, tires and water track the same movement | Share world coordinates and tick, fix sliding reflections |
| Sensor sweep at a paused tick | Stable pose and measurements at both endpoints and midpoint | Separate camera and visualization state, share depth and projection |
| Event boundary and seek | Causality remains legible at normal speed, paused and reversed | Use actor IDs and derive presentation from current tick |
| Director and manual controls | No jump to another time, unwanted camera reset or clipped foreground | Rework shot keys, give manual choices precedence |
| Small screen and reduced motion | Subject and events remain operable, text fits | Recompose controls and pause autoplay |
| Stress frame | Measure frame intervals during motion, label test device and conditions | Reduce fill rate or sampling density, retain deterministic simulation |

Run the relevant probes with actual browser controls. Retest after changing rendering. Preserve full-resolution screenshots or application exports, explicitly distinguishing the latter from screenshots of the complete interface. Verify sample captures contain real rendered pixels and match the replay. Describe untested cases and limitations. A schema check or a visually plausible still alone cannot establish temporal correctness.

## Evidence format

For offline media run `node scripts/visual-check.mjs evidence.json`. Use video (relative filename), width, height, fps, seconds, and optional requireMotion. For constant-rate delivery, set constantRate to true to check presentation times within 2 ms. A moving shot may opt into maxRepeatedFrames, the longest allowed run of identical adjacent 128×72 luma samples. Disable this condition for planned holds or imperceptibly slow motion. Inspect the frames with the greatest changes, a quiet patch, all cuts, and the first and last frame. The script checks decoded count and average rate. Inspect artistic quality independently. Supply optional anchors and materials as in the two eval fixtures. Observed coordinates must come from the delivery image. Record unknowns rather than substituting targets. See [evaluation protocol](../evals/comparison.md).
