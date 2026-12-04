# R5 elastic torque research

Research date: 2026-12-04. This review records the repository before the adaptive elasticity implementation. See [R5 hardware control](R5_DIAGNOSTICS.md) for current behavior. The review used the local R5 manuals and source code. The vendor PDF copies are excluded from Git. The review did not connect to the robot or send commands.

## Manual evidence

The R5 manuals describe a feature named "机器弹力自适应" (elastic force adaptation). They show `T=112` with `mode=1` to enable it and `mode=0` to disable it. The enable example gives per-joint values `b=60`, `s=100`, `e=35`, `w=35`, and `h=35`. The disable example uses `1000` for each joint. The manuals do not explain the control law, parameter units, parameter limits, default mode, mode persistence across power cycles, or the behavior of this feature during startup. See the [product manual, pages 14-15](<Lite3-sdk/R5机械臂/多轴协作机械臂套件产品说明书-白板0904.pdf>) and the [development manual, page 4](<Lite3-sdk/R5机械臂/机械臂技术开发文档2025.pdf>).

The product manual has an apparent copy error in this section: the sentence below the elastic adaptation heading describes light intensity. It does not explain the `T=112` parameters. The exact phrase "弹性力矩模式" does not occur in the text of either local R5 manual. Confirm with the supplier whether it refers to this feature. [Product manual, page 14](<Lite3-sdk/R5机械臂/多轴协作机械臂套件产品说明书-白板0904.pdf>); [development manual, page 4](<Lite3-sdk/R5机械臂/机械臂技术开发文档2025.pdf>).

The product manual identifies the base, elbow, wrist, and gripper as servo-driven joints. It identifies the shoulder as a stepper-driven joint. Its servo specification mentions current and voltage feedback and adjustable dynamic output torque. These statements do not specify whether elastic adaptation applies to each actuator, or establish the existence of an automatic stall or thermal shutdown. [Product manual, pages 5-6](<Lite3-sdk/R5机械臂/多轴协作机械臂套件产品说明书-白板0904.pdf>).

The manuals also describe a separate `T=210` torque-lock command. The product manual says that a shoulder motor angle command restores the motor torque after release. The documentation does not establish that torque release is a physical emergency stop. A released arm may move under gravity. [Product manual, page 13](<Lite3-sdk/R5机械臂/多轴协作机械臂套件产品说明书-白板0904.pdf>).

The product manual states that the arm normally moves automatically to a default pose after power-on. It asks the operator to clear the work area, inspect cables, avoid manual interference during homing, and disconnect power if startup behaves abnormally. It lists angle ranges of ±180° for the base, ±90° for the shoulder, elbow, and wrist, and ±45° for the gripper. These figures do not establish that the controller enforces mechanical stops or recognizes a stall. [Product manual, page 8](<Lite3-sdk/R5机械臂/多轴协作机械臂套件产品说明书-白板0904.pdf>).

The feedback example includes `torB`, `torS`, `torE`, `torW`, and `torH`. The manual labels their units as N. It does not explain the measurement source or calibration, so treat the physical meaning and reliability of these fields as unverified. [Product manual, pages 10 and 15](<Lite3-sdk/R5机械臂/多轴协作机械臂套件产品说明书-白板0904.pdf>).

## Similar implementation

The [Waveshare RoArm-M3-S documentation](https://www.waveshare.com/wiki/RoArm-M3-S_JSON_Command_Meaning) describes a `T=112` dynamic external-force adaptation feature. On that arm, it describes per-joint maximum output torque limits and a return toward the previous position after the external force is removed. The related [RoArm-M2-GA guide](https://docs.waveshare.com/RoArm-M2-GA/Web-Control) says a lower limit can reduce impact on servo gears during an accidental collision. These are different products. Their behavior, scale, startup defaults, and safety claims are not evidence of the R5 firmware's behavior.

## Current project behavior

The serial worker issues a `T=105` feedback query and parses five joint angles. It does not expose the example `tor*` fields. Its motion write uses `T=122`. The examined R5 control path contains no `T=112` command; the application therefore does not configure this mode. [Serial worker](../src/lite3/server/arm/worker.py).

The worker validates target angles and speed before transmission. These are software limits on commands sent by this project. They do not establish actuator-side protection or control what happens during power-on. [Serial worker](../src/lite3/server/arm/worker.py); [SDK limits](../src/lite3/sdk/limits.py).

Cancellation prevents new target writes from starting. A target already admitted to the transport can still arrive at the controller. The operation reports the hold status as unavailable and physical stopping as unverified. The first action submits the requested five targets directly, so they need careful review against the actual pose. [Arm motion gateway](../src/lite3/server/arm/motion.py); [R5 hardware control](R5_DIAGNOSTICS.md).

## Questions for the supplier

Confirm the exact `T=112` firmware behavior for each joint, parameter scaling and safe range, whether it is active during automatic startup and survives a power cycle, and how it responds to a hard stop or sustained obstruction. Request the separate motor-current, stall-duration, thermal, and emergency-stop specifications. Until those details are verified, the available evidence cannot establish a protective effect for the R5 arm.
