# Driving and perception

Separate the longitudinal traffic model, agent policy, scene graph, cameras and sensor display. Tie each to a stable actor ID and a common, reversible tick.

## Causal decisions

1. Derive speed control from current observations such as clear bumper distance, closing speed and the intended time headway. Record candidate, rejection reason, maneuver and active constraint alongside each tick. If the scenario schedules a maneuver, label it as scripted. Let control rules decide whether the available gap permits it.
2. For lane changes inspect both the nearest vehicle ahead and the one approaching from behind in the target lane. Re-evaluate or explain the simplifications. Draw an alternative only if the model evaluates it or label the path as illustrative.
3. Distinguish the observed past, the projected future and the final recorded path. Use current-state extrapolation or a controller rollout for a prediction. Never use future recorded positions to present predictive ability. Include units and the prediction horizon. Suppress a time-to-contact estimate when the gap is opening.
4. Test decision boundaries. Compare removing one intervention, changing a gap and disabling all events. For a multi-event comparison state exactly which events changed. Report synthetic assumptions and avoid real-world safety conclusions.

## Showing the machine view

Keep the same projection, lens, geometry, stable IDs and tick across the blend. Hold the camera fixed while sweeping through 0, 25, 50, 75 and 100 percent. Use depth or surface samples from the displayed scene and occlude them against nearer objects. Distinguish stylized world-space samples from a true ray sensor, which has a separate origin, scan pattern, time offsets, occlusions, noise and a range limit.

For a spatial display, sample surfaces once in object coordinates. Store local normals, material class, stable actor ID and sample index. Transform them with the actor at the selected tick. Reject backfaces and points hidden by the first visible depth sample from the intended sensor origin. Decimate by angular resolution and range using a stable subset. Moving the camera must not re-seed the cloud. Make returns on glass and dark paint explicitly illustrative unless a sensor response has been calibrated.

Project the eight corners of an oriented 3D box through the same camera, handling near-plane clipping. Match foreground occlusion and display uncertainty only from recorded inputs. Exercise a partially occluded lead vehicle, disocclusion on a bend and a near-plane crossing, followed by a reverse seek. With perception disabled, bypass the pass and verify that no samples, trajectory or framing marks survive.

A spatial wipe works well for cinematic inspection. Feather the boundary and keep the selected actor legible on both sides. Show a restrained set of marks such as one focus bracket, net gap, a selected trajectory and one rejected alternative. Reserve warm accents for meaningful hazards. Make the reason legible in words as well as color.

For a reusable test load the same seed and position the camera beside the ego vehicle. Drag across the front vehicle. For display-depth effects, check that the sampled silhouette stays registered to the rendered image. For an independent sensor, freeze the tick and verify that changing the display camera preserves world-space returns. Use the [vehicle fidelity checks](vehicle-fidelity.md) for timing and occlusion. Scrub backward across an event and check that stale targets, signals, particles and rejected paths disappear.
