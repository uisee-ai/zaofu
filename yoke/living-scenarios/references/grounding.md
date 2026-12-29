# Photo to World and Map to Drive

First decide what the input establishes. A mood image can guide lighting. A measured rectangle can locate points on one ground plane. A track can establish a directed path. A road network can support replanning. Keep these claims separate.

## Photo to World

1. Orient the source consistently with its EXIF rotation. Keep uncropped dimensions and store points as fractions of the visible image, with the origin at top left. Exclude letterboxing. Record evidence for scale, lane boundaries, visible turns, overlaps, vanishing directions and upright objects. Label each important dimension as supplied, inferred or assumed.
2. Pick a rectangle **on the ground** and obtain its width W and length L in metres. Click near left, near right, far right, far left. Reject folds, nearly collinear points and a rectangle crossing a change of grade. If measurements are unavailable, use a clearly labeled illustrative scale and offer dimension controls. Do not report measured distances, velocities or operational predictions.
3. Match these points to `(0,L), (W,L), (W,0), (0,0)`. Fit an image-to-ground homography. For each source pair `(u,v)` and target `(x,z)` solve two linear constraints on eight coefficients.

   ```text
   a*u + b*v + c = x*(g*u + h*v + 1)
   d*u + e*v + f = z*(g*u + h*v + 1)
   ```

   Use pivoting and reject an unstable solve or a near-zero denominator. Fit the reverse transform as well. Trace lane centres and ground contacts inside the calibrated area. For a forward pass, move from near to far. Centre the world at `(W/2,L/2)` and use +Y up. A roof or a treetop cannot be localized by this ground transform.
4. Build a mesh from measured borders, extrude independent curbs and landmarks at ground contacts and instance vehicles with real footprints. Keep heights and occluded geometry in a separate assumptions layer. For a camera match, use supplied intrinsics or solve pose against known control geometry. Verify the near edge, skyline and a vertical line. Without intrinsics, use the reverse projection for ground points and label the inspection camera as synthetic.
5. Show the source beside the 3D view. Reproject a moving wheel contact or path into the photo. Hold out at least one **independently located** ground point and report its Euclidean error in metres and pixels at source resolution if available. Fitting the four corners only tests the solver. Rotate off-axis and inspect parallax, bends, occlusion and contact. For slopes, scale drift or unseen turns, request another view, a surveyed track or a depth source.

Example request — “按这张园区道路照片搭建可驾驶的三维场景。地面矩形实测宽 8 米、长 60 米。用路边白线中点作独立校验，保留原图回投。标出推测区域，再切换跟车视角。”

Synthetic check — for the corners `[[.1,.87],[.9,.87],[.6,.33],[.4,.33]]` and 8 × 60 m, the held-out image point `[.6,.51]` maps to `[6,40]` before centring. This is a mathematical fixture. A real survey needs its own held-out point.

## Map to Drive

- Confirm datum, units, direction and a continuous track. For WGS84 GeoJSON read LineString positions as `[longitude, latitude]`. For GPX read explicit `lon` and `lat` attributes from one route or track segment. Reject missing coordinates and external XML declarations. Keep discontinuities separate. For a raster plan, use a scale bar and orientation plus traced control points. A screenshot alone does not supply geographic coordinates.
- For the short, flat example use the first point as the origin, radians and `R=6371008.8 m`. Use `x=R*(lon-lon0)*cos(lat0)` and `z=R*(lat0-lat)`. Ignore altitude explicitly. Outside the local approximation use an appropriate geospatial projection, handle longitude wrap and model elevation. Check distance, north direction and at least one turn.
- Split at vertices, preserve order and assign stable road IDs. Connect only explicit shared vertices. Keep bridges and crossing ramps separate. A recorded traverse gives no evidence of adjacent lanes, legal turns or reverse access. A branch needs a separate supplied path or an explicitly authored alternative.
- For photo plus map, align measured common landmarks in the local frame. Hold one back for validation. If the fit fails, keep separate layers and explain the mismatch. The bundled viewer accepts one geometry source at a time.
- Build a continuous surface along the route and drive by travelled metres. Use a bounded look-ahead for yaw, obey width and turn-radius limits where required, and test a disconnected destination. Distinguish kinematic waypoint previews from validated vehicle dynamics.

Example request — “沿附件 GPX 生成跟车回放。先展示全程和起终点，再进入第三个弯道。若路线缺段请停住，列出缺失区间。提供同一时刻的俯视与感知对照。”

The optional studio accepts up to 64 directed lines, 256 shared nodes and 384 edges. The first line fixes the endpoints. Vertex keys use centimetre rounding. The local radius and nominal route are each limited to 2 km, latitude to ±80° and each edge to at least 1 m. Simplify dense traces while preserving junctions before importing. For the photo preview supply W from 2 to 50 m and L from 5 to 500 m. The path joins the near and far midpoints through up to 128 optional guides separated by at least 1 m of forward progress. Its surroundings and road furniture are procedural. The exported recipe includes route coordinates and calibration points. Share it with the same care as the source route.
