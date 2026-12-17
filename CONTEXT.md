# Lite3 Studio

This context covers shared control and observation of the Lite3 dog and R5 arm, including camera capture.

## Products

**Lite3 Studio** is the desktop application. Its worker uses the public Python SDK for robot operations. **Lite3 Service** runs on the perception host and controls the devices.

A **profile** is a named set of connection settings and motion requirements. A **control session** is the period in which a Robot client requests and uses a shared lease. Observers can read status without a session.

The **release version** identifies a coordinated set of client and service artifacts. A **protocol revision** applies to the control or camera messages. A **build ID** identifies a particular set of files and its source commit. The ZIP checksum covers the complete archive.

See [architecture decisions](docs/adr/README.md) and [common operations](docs/development/cli.md).

## Language

**Camera source**
The camera that supplies frames to a capture session, identified by its unique serial number when available. For cameras without serial numbers, an explicit port assignment lets a compatible replacement retain the same source identity.

**Capture session**
The server's shared capture of one camera source, including its latest frame and lifetime. A session can start before the source identity is known.

**Control lease**
Time-limited exclusive ownership of robot control, shared by the dog and R5 arm. Expiry revokes ownership and starts stop handling.

**Idle control**
The state in which no control lease is active, the dog is disarmed, and the R5 arm has no active operation. Arm movement and elasticity changes count as active from preparation through stopping.

**Deployment reservation**
A short period of idle control that the server reserves for release activation. The server blocks new control leases until activation or expiry.

**Managed execution**
One action or ordered sequence that the SDK coordinates from validation through cleanup. Each action has an independent execution time limit.

**Strict mode**

The default SDK setting. Each managed execution uses the setting captured at its start. A failed required check stops the execution. Commands that have no supported readback can still finish.

**Relaxed mode**

The SDK can continue after a failed check if the server sent the complete command and control remains available. A missing input that is necessary to construct the command still blocks it. For example, a relative arm jog needs a fresh starting position. Confirmed loss of balance stops ordinary dog movement in both modes.

**Unverified command**
A command that the server confirms it sent but whose physical effect it cannot confirm.

**Step outcome**
The phase, reason code, and available evidence for one requested action. Preparation can time out before submission. In that case the step has a result without an action ID. A known ID stays with its step through cleanup.

**Sequence outcome**
The overall status and ordered step trace of a managed sequence, including its lease cleanup. A finished sequence can include a failed check. Each step that has no result keeps an empty trace entry.

**Stop recovery**
The control lifecycle after a stop request while the server finishes its stop commands and reaches a disarmed or error state. Completion describes the software lifecycle. Physical stopping remains unverified.
