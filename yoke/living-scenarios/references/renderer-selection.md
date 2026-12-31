# Delivery decision

Determine what must remain live. Keep the same physical units, camera transforms, event time and actor IDs across paths.

| Viewer need | Candidate | Evidence |
| --- | --- | --- |
| Free orbit, new seeds or runtime decisions | Realtime PBR renderer with a measured device budget | Changed pose, intervention and performance sample |
| Clean directed film with rich reflections | Path-traced sequence with interactive playback | Decoded delivery frames, motion, timing and camera limitations |
| Both | Realtime experience plus matched offline reference shots | Common camera/time and labeled render paths |

Benchmark actual hardware on a representative stress frame. Estimate total rendering and memory from a warm sample. Choose samples, resolution, bounce budget and temporal filtering based on proof frames. Keep dynamic data constant. Use a clear fallback if a renderer or asset is unavailable.

Use constant-rate, integer-indexed frames and locally decodable media. Provide a poster from an actual delivered frame. Ensure pause, frame stepping, seeking, restart, speed and clean viewing work even when autoplay is blocked. Avoid showing app chrome in screenshots. For older browsers provide an ordinary video file. Never present prerecorded camera paths as free 3D navigation or sensor footage.
