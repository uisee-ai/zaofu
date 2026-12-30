---
name: living-scenarios
description: Build interactive what-if simulations from photos, maps or language, including cinematic 3D driving, perception, traffic, robotics, logistics and ecosystems. Skip static art.
---

# Living scenarios · 4.1

Start with a question the viewer can answer by changing one thing. Pick a scene, one intervention and one visible consequence. Preserve the user's engine and delivery target. For an open brief, deliver one complete, playable experiment.

## Choose the applicable guides

- For a road photo, site plan, GPX or GeoJSON, use [photo and map grounding](references/grounding.md). Identify what fixes scale and connect the traversable route before adding detail. Keep the image available for reprojection checks. If it is only a style reference, skip calibration.
- For editable fleets, disruptions and branch comparisons, use [scenario edits and the airport example](references/scenario-edits.md). This guide includes a minimal recipe for use when only Markdown references are available.
- For a photographic target, start with [reference matching](references/photorealism.md). Choose [the delivery renderer](references/renderer-selection.md) based on the viewer's required degrees of freedom. Use [asset preparation](references/asset-pipeline.md) for close-ups and [light and camera calibration](references/lighting-camera.md) for the shot.
- Deliver a short clean proof before expanding. Lock a reference event and lens. Check a full-resolution crop and adjacent frames. Give visual defects priority over added features. Respect clean-frame requests even when normal scenario defaults would add overlays, controls, alternative outcomes or a new seed. Provide review tools outside the frame.
- For a cinematic 3D brief or visual reference, read [shot design and rendering](references/cinematic.md). Extract the image's spatial cues and lighting hierarchy. Preserve free inspection and real depth.
- For road simulations, autonomous agents or sensing, read [driving and perception](references/driving.md). Keep camera pose, state, overlays and display mode independent.
- For close vehicle shots, towed loads, junction reservations or independent sensors, use [vehicle fidelity checks](references/vehicle-fidelity.md). Keep project code, scene assets, exports and recordings in the delivery project.
- For before/after comparisons or high-fidelity delivery, apply [visual verification](references/visual-review.md). Reuse one scenario seed and comparable ticks.
- For a compact executable example and language-to-event recipe, use [the field guide](references/field-guide.md).

## Build a causal scene

1. **Prove one interaction.** Write the units, tick rate, initial conditions, causal rule and one observable. Make one actor respond correctly in a small environment. In a harbor, the same wave field can drive both the water surface and the roll of a buoy.
2. **Compile the brief into data.** Use a seed, a bounded duration and ordered events with explicit targets, times and allowed values. Reuse stable actor IDs. Keep the original request alongside the validated recipe. If accepting language at runtime, request structured data once per edit and validate it locally. Reject unknown actions, impossible times and missing targets. Never execute generated code from a scene input.
3. **Keep time comparable.** Drive the simulation with fixed ticks independent of frame rate. Key random choices by entity, purpose and tick so camera edits and branch-specific events leave external arrivals unchanged. Fork from the same start or a complete checkpoint, including pending events and random state. Seek by restoring and replaying. When editing a past event, invalidate later checkpoints.
4. **Direct the eye.** Choose a readable silhouette and one direction of motion. Make the intervention visible through the scene itself. Show the local reaction, its propagation, then recovery. Link lights, wakes, compression, sound if requested, and measurements to actual state. Bake static lighting or background layers if needed. Use camera cuts only if the viewer can still track the same actor.
5. **Let the viewer experiment.** Provide a clear first frame, pause, seek, a reversible comparison at the same tick and an explicit way to generate a new seed. Preserve camera and selection across comparisons. Respect reduced motion. Label observed data, simulated output and illustrative assumptions separately.

## Check the result

For photographic briefs report visual, motion, interaction and simulation checks separately. Use the optional evidence format in [visual verification](references/visual-review.md) when evidence spans many frames. The repeatable review fixtures under `evals/` target reference matching, material quality, temporal stability and skill-value comparisons. Only claim measured outcomes.

- Replay twice. Compare a stable state digest or measurements with an explicit numerical tolerance. Before the first intervention, the two branches should match. With interventions removed, they should remain identical.
- Check an invariant every tick, such as no vehicle overlap or inventory conservation. Verify the event boundary, delayed response and recovery. Sample additional seeds and report any failure.
- Inspect the delivered view in its target environment. Scrub backward, switch scenarios and generate another world. Confirm the scene and readouts agree. Check the main subject at a narrow width and in the opening frame.
- Return the runnable scene, the recipe that reproduces the interesting moment, the measured difference and the limits of the model. Distinguish model-authored scenarios from live model calls.

When using a skill reader, request only the relevant Markdown references by their relative paths after reading this method. Implement the recipe in the target project if the optional examples are unavailable.

For the packaged airport, run `node scripts/check-apron.mjs` from this skill directory. The [airport guide](references/scenario-edits.md) also describes building the offline viewer.

For the packaged traffic example, run `node scripts/replay.mjs` and `node scripts/check.mjs` from this skill directory. The example has no package dependencies. Adapt the dynamics to the domain.
