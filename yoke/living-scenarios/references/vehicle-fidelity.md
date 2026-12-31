# Vehicle fidelity checks

Select the checks that address the brief. Keep the implementation, scene assets, recordings and raw evidence in the target project. This guide is usable with Markdown-only delivery.

## Make visual changes comparable

- Lock the same vehicle, pose, lens, light and viewport. Vary one material property or environmental condition. If a dynamics change moves the subject, add a frozen-pose comparison and distinguish it from the live run.
- Measure axle spacing, wheel radius, ground contact and hitch location against the scene's stated unit scale. Check seams, brake lights, steering and moving parts from the closest supported lens. Derive wheel rotation from distance traveled so reverse seek restores it.
- Use distinct material responses for paint, rubber, glass and metal. Anchor wear, roughness and water coverage to the ground. Translate the camera and move the subject independently to check reflections, shadow contact and highlights. Inspect a stationary wet shot and a dry control. State what the renderer approximates.

## Test an articulated vehicle

1. Define a body frame, a coupler offset, a trailer axle and a drawbar length from measured dimensions or labeled assumptions. For a single axle, project each small displacement of the hitch onto the trailer's lateral axis. Divide by drawbar length to update yaw in radians. Place the axle one drawbar behind the new hitch. Verify joint length, lateral slip and inside tracking on turns in both directions.
2. Represent tractor, trailer and connecting parts separately. Compare their oriented bounds on both local axes of both bodies. The maximum separating-axis gap is a lower bound on distance when positive. Check unintended overlap within a rig separately from contact at the joint.
3. Project candidate motions from current state and planned paths. Use the same future intervals for contenders. Bound each swept region with time samples and a margin appropriate to speed, curvature and step size. Record the first predicted overlap, priority rule, braking response and eventual clearance. Keep a junction reserved until the final body exits.
4. Delay a crossing vehicle without changing its route. Check that simultaneous and staggered arrivals produce different outcomes when expected. Recheck sharp turns, stopping mid-junction, fault recovery and reverse seek. Report sample spacing and limitations of discrete checks.

## Separate observation from display

- Declare the mount pose, angular pattern, scan period, range, coordinate frame and units. For a spinning sensor, transform the emitter and moving targets at the acquisition time of each column. Identify the geometry used for intersections and any motion approximation.
- Select the nearest valid hit along each beam. Apply seeded measurement error and loss after occlusion. A lost return cannot reveal an occluded object. Test grazing rays, horizontal rays, blocked targets and visibility limits. Identify truth labels and whether observations drive control.
- Freeze one tick, then change only the display camera. Compare world coordinates, per-ray times and ranges. Disable and re-enable noise, repeat the scan and check that the original result returns. Round-trip any exported records and verify units and frame conventions.
- Label display-depth effects as camera-relative. A moving display camera can legitimately change those samples. Reserve sensor claims for models with an independent origin and explicit sampling rules.
