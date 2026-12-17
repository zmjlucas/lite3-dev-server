# Autonomous mode during cold startup

Research date: 2026-12-11. This note investigates the default managed startup hook and a captured Lite3 cold-start report. No robot command was sent during this investigation.

The default hooks have since changed to print status only. The investigation and reproduction below record the earlier behavior.

## Finding

With the current server, `SetAutonomous(True)` is rejected while the captured feedback reports `basic_state=98` and `initialization=awaiting_first_stand`. The rejection happens before the autonomous UDP datagram is sent. The available vendor material does not establish whether the motion firmware would accept that datagram before the first stand. Firmware acceptance and mode persistence remain open questions.

At the time of the investigation, the default hook read dog, arm, and camera status, sent `SetAdaptiveElasticity(True)`, then sent `SetAutonomous(True)`. An unsuccessful mode result raised before the application entered the managed context. The arm command had already been sent at that point; its actual effect was unverified. The earlier hook is in commit `25e65c4`. See the [current hook](../src/lite3/sdk/managed/_startup.py), [context entry](../src/lite3/sdk/managed/async_client.py#L57-L68), and [arm result evidence](COMMAND_VERIFICATION_RESEARCH.md#complete-phase-inventory).

The server's mode request requires idle control and calls the posture check without a standing destination. That check accepts fresh, stationary feedback classified as lying or standing. The special state 98 admission applies only to a standing request. [Mode request](../src/lite3/server/dog/transitions.py#L198-L215) and [posture admission](../src/lite3/server/dog/state.py#L28-L44). The earlier managed startup integration test used standing feedback. The [current test](../tests/test_startup_hook.py) also exercises the captured cold-start case.

## Source evidence and limits

- The vendor defines `0x21010C03` as selecting navigation mode, in which the motion host responds to speed commands from the perception host. The online description gives no first-stand requirement. The repository's copy of the vendor interface also says the robot cannot enter autonomous mode in AI state. Neither source describes acceptance of this command when the legacy upload reports 98. [Vendor control-mode table](https://developer.deeprobotics.cn/docs/lite3/interfaces/control/advanced/#控制模式切换接口); [local vendor interface](<Lite3-sdk/绝影Lite3运动主机通讯接口.md#L288-L297>).
- The vendor's Lite3 LiDAR manual describes the first stand command as initializing the joints and then standing up. This describes normal startup; it leaves the timing of a mode switch unspecified. [Vendor manual, PDF page 21](https://www.deeprobotics.us/wp-content/uploads/2025/08/Jueying-Lite3-LiDAR-User-Manual-CE-V1.0.7-0.pdf#page=21).
- The project's earlier firmware inspection recorded that Deeprcs 2.0.153 masks the underlying basic state as 98 until its first-stand flag is set. Thus 98 alone does not establish a physical posture or exclude AI state. The legacy packet layout alone does not identify the firmware version. [Prior firmware record](DEV_SERVER.md#hardware-capabilities); [decoder](../src/lite3/server/dog/state.py#L66-L102). The vendor's online motion-host communication release notes identify `jy_exe_87` as their documented program; applicability to the target firmware needs confirmation. [Vendor release notes](https://developer.deeprobotics.cn/docs/lite3/guide/software/release-notes/#运动主机通信).
- The documented `0x0901` feedback has no established autonomous/manual mode field. A successful managed switch reports `commanded_unverified`: local dispatch succeeded, while the selected firmware mode remains unconfirmed. [Vendor state structure](https://developer.deeprobotics.cn/docs/lite3/interfaces/control/state/#机器人状态信息); [managed result](../src/lite3/sdk/managed/_managed_types.py#L174-L180); [prior readback research](COMMAND_VERIFICATION_RESEARCH.md#dog-control-mode).

## Local reproduction

Before the hook change, a temporary probe passed the repository's captured legacy state through the SDK and control service with controlled HTTP, UDP and arm transport boundaries. It did not connect to a robot. The results were:

| Probe argument | Context entered | Arm writes | Autonomous API calls | Autonomous UDP writes |
| --- | --- | --- | --- | --- |
| `cold` | No: matching posture-preflight fault | 1 | 1 | 0 |
| `cold_no_hook` | Yes | 0 | 0 | 0 |
| `cold_arm_only` | Yes | 1 | 0 | 0 |
| `standing` | Yes | 1 | 1 | 1 |

The `cold` probe exited with an assertion failure because entering the context was the expected behavior for this diagnostic. The standing case used generated feedback; its UDP transport was controlled. These results establish the local software path and do not establish robot behavior. The captured input is stored at [dog-state-sz0udr-ipv4.hex](../tests/fixtures/dog-state-sz0udr-ipv4.hex). The current [cold-start integration test](../tests/test_startup_hook.py) exercises both clients with this input.

## Implications

The default hook now reads and prints dog status, arm status, and the camera source catalog. Applications can send adaptive-elasticity and autonomous-mode commands explicitly when needed. An elasticity change can affect holding torque. The next arm target or jog requests a fresh pose. See [startup hooks](user/startup-hook.md) and [adaptive elasticity](R5_DIAGNOSTICS.md#adaptive-elasticity).

During normal standing preparation the service sends the autonomous mode command after it receives standing feedback. Firmware acceptance remains unverified. See the [command order](../src/lite3/server/dog/transitions.py#L73-L75) and [standing checks](../src/lite3/server/dog/posture.py#L138-L165).

To settle physical acceptance, ask the vendor about the exact firmware and its mode acknowledgement or readback. Any hardware experiment needs a separate controlled procedure and an independent way to observe the selected mode. A successful UDP send alone cannot establish acceptance.
