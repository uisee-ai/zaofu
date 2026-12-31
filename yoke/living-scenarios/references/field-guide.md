# From a sentence to a replay

## Try an original scene

Use this brief with a coding agent in a browser project.

> 生成一座夜间的荧光海湾。先让我近距离看一只水母收缩、推进和漂移。第 8 秒让一艘小艇穿过画面。让同一股尾流推开水母、弯曲海草，激起一条随扰动衰减的蓝色浮游生物光带。镜头跟随同一只水母缓慢升高，直到看清整条波纹。固定种子 6307，允许在同一时刻撤掉小艇，比较水母的位移。给我能直接操作的场景和验证记录。

Start with a shared velocity field and one tracked body. Sample the field for drag, frond deflection and local luminescence. Give each a distinct response time. Check that switching the boat off removes its wake and preserves ambient drift. For a second edit, request “保留水母、海草和当前镜头，只把小艇改到第 14 秒出现”. Check that both branches agree through the start of second eight. A simple field is an illustrative approximation. Use a validated fluid solver for quantitative flow predictions.

## Run the bridge example

Use Node.js 22 or equivalent. Run these commands from the skill directory.

```sh
node scripts/check.mjs
node scripts/replay.mjs references/bridge.json
printf '%s' '{"seed":6307,"seconds":65,"events":[{"tick":150,"closed":true},{"tick":450,"closed":false}]}' | node scripts/replay.mjs -
```

The example includes a headless simulator, a command-line replay and tests. A coding agent can import `init`, `step`, `HZ`, `LANES`, `STOP` and `stats` from [bridge.mjs](../scripts/bridge.mjs) in a browser renderer. Use each vehicle's lane and serial number as its stable ID. Render its front bumper at `d` metres, orienting lanes 0 and 1 towards increasing distance and 2 and 3 towards decreasing distance. Key brake lights to negative acceleration and low speed. Draw the gate from the latest event at or before the displayed tick.

### Generate a different intervention

Give a model [the JSON schema](bridge.schema.json), [the original recipe](bridge.json) and this edit prompt.

> 把进城方向的封道时间从 25 秒缩短到 10 秒，仍在第 5 秒开始。保持种子和总时长不变。每秒 30 个 tick。闸门初始开启，事件必须按时间严格递增，且每次都要改变开关状态。仅返回符合给定 schema 的完整 JSON，不生成代码或预测值。

Expected changed field is `events[1].tick = 450` instead of 900. For an app, use [structured outputs](https://developers.openai.com/api/docs/guides/structured-outputs/) where supported, and run [the semantic checks](../scripts/replay.mjs) even if schema checks succeed. Verify that only requested fields changed before replacing a saved recipe. On invalid input, keep the last valid scene and explain what failed. The bundled example runs entirely offline and does not include a model client.

### Reproduce the contrast

Both runs start with seed 6307. The gate changes at tick 150. For the longer closure, it opens at tick 900. The displayed gate changes at that exact instant. A new vehicle position requires another integration step.

| At 30 seconds | Slow vehicles | Gate crossings | Crossings lost |
| --- | ---: | ---: | ---: |
| Open throughout | 0 | 30 | 0 |
| Closed for 10 seconds | 7 | 19 | 11 |
| Closed for 25 seconds | 31 | 6 | 24 |

Slow counts city-bound vehicles travelling below 2 metres per second in the 144 metres up to the gate. Crossings count front bumpers going past the gate since the start. Slow traffic can clear while the cumulative deficit remains. Traffic follows a simplified [Intelligent Driver Model](https://traffic-simulation.de/info/info_IDM.html) with a hard stop constraint, fixed lanes and synthetic arrivals. Sudden gate changes can cause unrealistically rapid braking. This example is for visual explanation only.

## Select a method

- **Interactive browser scene.** [OpenAI's Three.js Skill](https://github.com/openai/plugins/blob/main/plugins/game-studio/skills/three-webgl-game/SKILL.md) covers the render and camera loop. [Building games with Astra](https://developers.openai.com/blog/how-to-build-games-with-astra) describes coupling water rendering and buoyancy.
- **Living ecosystems.** Study the progression from individual motion to environmental response and close observation in [Abyss](https://developers.openai.com/showcase/abyss). For architectural lighting, study the limited initial room and baked illumination in [Afterlight](https://developers.openai.com/blog/building-afterlight-with-astra).
- **Robotics.** Use [MuJoCo spec editing](https://github.com/google-deepmind/mujoco/blob/main/doc/skills/spec_editing/SKILL.md) to build bodies, constraints and sensors. Use [MuJoCo Python](https://github.com/google-deepmind/mujoco/blob/main/doc/skills/python/SKILL.md) to run and measure the model.
- **Many scenario variants.** [Scenic](https://docs.scenic-lang.org/en/3.x/tutorials/dynamics.html) supports dynamic actor behaviors and interrupts. [Waymo World Model](https://waymo.com/blog/2026/02/the-waymo-world-model-a-new-frontier-for-autonomous-driving-simulation/) illustrates separate controls for driving, scene layout and natural language. The research example is a design reference, with no runtime dependency here.
