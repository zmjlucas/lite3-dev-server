# Lite3 crawl-height research

Date: 2026-12-04

This note records the investigation before implementation. See the [current control documentation](DEV_SERVER.md) for the SDK operation and its limits.

## Scope and result

This note evaluates the vendor's Lite3 motion-control interface and the current dev-server integration. The checkout is detached at `d8fa2c2`. This research used documents and source code only. It made no robot connection and sent no motion commands.

The vendor documents a low-height walking gait and a command that toggles between that gait and normal slow walking. The command is a strong candidate for adding crawl support to this SDK. Its current-state feedback and interaction with the existing movement preparation still need verification before a directional `crawl` or `normal` API can give reliable results.

## Vendor evidence

1. [Lite3 product introduction: flat-ground gait](https://developer.deeprobotics.cn/docs/lite3/guide/product-introduction/) describes two body-height settings, normal and crawl. It says crawl uses the default movement speed, while the low, medium and high speed settings apply at normal height. The page lists dimensions for standing and lying down; it gives no crawl-height clearance in the reviewed section.
2. [Lite3 motion-control state interface: gait switching](https://developer.deeprobotics.cn/docs/lite3/interfaces/control/state/) describes `0x21010406` as a simple, type-`0` command with no meaningful value. It switches from the current gait to low-speed crawl, or from low-speed crawl to ordinary low-speed walking. The same table places gait switching in movement mode. The locally supplied [motion-host communication manual](Lite3-sdk/绝影Lite3运动主机通讯接口.md) lines 247–268 adds the condition that AI mode is inactive.
3. The local vendor manual lines 34–68 defines the 12-byte little-endian simple command: three unsigned 32-bit values for code, value, and type. A command with no meaningful value uses zero in that field. Therefore the documented crawl toggle is represented as `06 04 01 21 00 00 00 00 00 00 00 00`. The manual gives motion-host destination UDP port `43893` and a heartbeat of at least 2 Hz (lines 36–40, 192–200).
4. The [motion-control state interface](https://developer.deeprobotics.cn/docs/lite3/interfaces/control/state/) describes `0x21010D06` as movement mode and `0x21010300` as slow flat gait. It describes `0x21010102` as a stationary-mode body-height axis; stationary-mode axis expiry returns the dog to normal standing. The local manual states the same at lines 222–230 and 247–265. The documented crawl command is the relevant candidate for movement through a low passage.
5. The local manual specifies movement-mode joystick axes and their timing at lines 216–245. It specifies complex double-precision velocity commands for autonomous mode at lines 378–386. Neither section establishes that autonomous velocity is accepted while the crawl setting is active, or how velocity is limited in that setting.
6. The vendor's [Lite3 Motion SDK overview](https://developer.deeprobotics.cn/docs/lite3/sdk/motion-sdk/preparation/overview/) describes a separate low-level 12-joint UDP interface. The high-level communication manual already documents a gait switch, so joint-level control requires separate justification for this task.

The vendor's [release notes](https://developer.deeprobotics.cn/docs/lite3/guide/software/release-notes/) associate the online motion-host communication documentation with motion program `jy_exe_87 (20230531)`. The firmware version and compatibility of the target robot remain to be checked.

## State and command semantics

The [local vendor manual](Lite3-sdk/绝影Lite3运动主机通讯接口.md) lines 418–491 describes `RobotStateUpload` at 50 Hz, including `robot_basic_state`, `robot_gait_state`, and `robot_motion_state`. Lines 512–522 map `gait_state=0` to low-speed flat gait, then list other gait codes. The table has no identified crawl-height value. The vendor's [online communication example](https://developer.deeprobotics.cn/docs/lite3/examples/software/communication-example/) likewise omits a distinct crawl entry from its state lookup table. The reviewed Lite3 sources give no documented explicit crawl-height flag or query.

This omission leaves several possibilities open: crawl could share gait value `0`, use another value absent from the table, or be indicated elsewhere. The reviewed sources do not establish which. `gait_state=0` alone therefore does not prove either body height. A delivered UDP datagram also does not establish that the physical change occurred.

The documented command is a toggle. A second dispatch could undo the first. It should not be presented as an idempotent directional setter, and delivery uncertainty should not trigger a blind resend. A normal-speed gait selection may or may not reset crawl height; this interaction needs evidence.

The local manual also says that the motion host can receive `0x2***` commands from multiple controllers (lines 186–190). A local command history alone therefore cannot establish the current physical height.

Do not transfer X30 protocol semantics to Lite3. The vendor's [X30 advanced-control interface](https://developer.deeprobotics.cn/docs/x30/interfaces/control/advanced/) gives `0x21010406` explicit values and uses `0x11050F08` as a height-status code. The Lite3 manual instead calls `0x21010406` a value-free toggle and assigns `0x11050f08` to speaker-state replies (lines 344–354).

## Current dev-server integration

- [`src/lite3/server/dog/transitions.py`](../src/lite3/server/dog/transitions.py) lines 20–48 defines `MOVE`, `LOW_GAIT`, `MANUAL`, and `AUTONOMOUS`; `_command` packs `<III`, which matches the vendor's simple-command format.
- When a stand transition prepares movement, the writer sends `MOVE`, `LOW_GAIT`, `MANUAL`, and `AUTONOMOUS`, then requires fresh standing feedback with `gait_state == 0` (lines 396–417). During drive preparation, it can send `MOVE`, `LOW_GAIT`, and `AUTONOMOUS` again (lines 445–481). The effect of `LOW_GAIT` on an already crawling robot remains unknown.
- For an individual managed dog action, [`_managed_step.py`](../src/lite3/sdk/managed/_managed_step.py) calls `dog/stand-up-if-not` as part of preparation (lines 104–118 and 141–143). Depending on current server readiness, that request can enter the standing preparation above. Crawl support must account for this path.
- Raw velocity requires `motion_ready`, `gait_state == 0`, and autonomous output (lines 291–304). Running actions stop if gait feedback changes away from `0` after drive preparation (lines 313–326). Crawl operation may pass or fail these checks depending on actual firmware feedback.
- [`src/lite3/server/dog/state.py`](../src/lite3/server/dog/state.py) lines 44–80 decodes basic, gait, and motion state. Lines 209–243 derive motion readiness and standing from state, balance, and freshness. The exposed result has no documented crawl marker. Its `standing` result alone cannot confirm body height.
- The writer sends autonomous complex velocity commands during normal actions (transition lines 502–512). Compatibility of those commands with crawl is an open question, including actual motion, default speed, direction, turns, stopping, and mode persistence.
- The vendor documents `0x0902` as 12 joint angles in radians at 100 Hz ([joint-state interface](https://developer.deeprobotics.cn/docs/lite3/interfaces/device/joint-state/); [local manual](Lite3-sdk/绝影Lite3运动主机通讯接口.md) lines 658–685). The current receiver accepts only `0x0901` as posture state and filters out the joint channel ([state.py](../src/lite3/server/dog/state.py) lines 260–267). Its passive capture BPF also accepts only `0x0901` ([state_capture.py](../src/lite3/server/dog/state_capture.py) lines 65–92). A joint-observation implementation would need to change both filters for the passive capture path.

## Investigated paths

| Path | Evidence and assessment |
| --- | --- |
| **Vendor crawl toggle — preferred** | `0x21010406` directly selects the documented low walking gait, using the existing command transport. The actual starting and resulting height need an observation method; the command is not a directional setter. |
| Stationary-mode height axis | `0x21010102` adjusts body height in stationary mode. Axis expiry returns the body to normal standing after roughly one second. The reviewed sources do not establish a low walking mode through this axis. |
| Joint-level motion control | The [Motion SDK overview](https://developer.deeprobotics.cn/docs/lite3/sdk/motion-sdk/preparation/overview/) offers 12-joint control. Developing and validating a walking controller would require much more work than using the built-in gait. |
| Joint-angle telemetry as an observation aid | Vendor channel `0x0902` supplies joint angles. Inference of body height from it is a hypothesis that needs calibration against physical measurements, including moving gait, surface, load, and the installed arm. No reviewed source establishes reliable crawl discrimination from these values. |

A first SDK interface can describe the documented toggle and distinguish command dispatch from verified outcome. Directional `crawl` and `normal` operations need dependable height feedback or an explicit external observation method. The final API and physical acceptance criteria remain decisions for the implementation phase.

## Future supervised verification matrix

Run these checks only after the ongoing robot work ends. Start on clear, level ground. Confirm firmware and record all installed equipment first.

| Stage | Observation to record | Open question |
| --- | --- | --- |
| Normal stationary → one toggle → observe crawl → one toggle → observe normal | Capture `0x0901` and `0x0902` before and after each transition; observe posture, transition time, and the highest point of the complete assembly. | Can the two heights be distinguished through telemetry, and does each toggle behave as documented? |
| Crawl → movement → stop → normal | After stationary behavior is understood, observe low-speed movement and stopping in a clear area. Compare joystick-axis and autonomous velocity commands as needed. | Do existing drive paths preserve crawl, accept velocity, and stop as expected? |
| Crawl with `LOW_GAIT` and mode changes | Capture fresh feedback and observe the body after the existing preparation commands and manual/autonomous changes. | Does preparation preserve or reset the lower height? |
| Loaded clearance | Measure peak height and body movement with the actual arm, sensors, wiring, and load; repeat during the permitted gait. | What passage height is usable with the actual assembly and an appropriate margin? |

The vendor's lying-down dimensions do not establish crawl clearance. These steps are proposed for a later session; none were performed during this research.
