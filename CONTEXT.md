# Lite3 Development Control

This context covers shared control and observation of the Lite3 dog and R5 arm, including camera capture.

## Language

**Camera source**:
The camera that supplies frames to a capture session, identified by its unique serial number when available. For cameras without serial numbers, an explicit port assignment lets a compatible replacement retain the same source identity.

**Capture session**:
The server's shared capture of one camera source, including its latest frame and lifetime. A session can start before the source identity is known.

**Control lease**:
Time-limited exclusive ownership of robot control, shared by the dog and R5 arm. Expiry revokes ownership and starts stop handling.

**Idle control**:
The state in which no control lease is active, the dog is disarmed, and the R5 arm has no active operation. Arm movement and elasticity changes count as active from preparation through stopping.

**Deployment reservation**:
A short period of idle control that the server reserves for release activation. The server blocks new control leases until activation or expiry.

**Managed execution**:
One action or ordered sequence that a managed client coordinates from validation through cleanup. Each action has an independent execution time limit.

**Sequence policy**:
A rule for advancing to the next step once the current outcome is known and required cleanup has succeeded. The default stops on cancellation or fault and permits completion, an unverified command, failure, or timeout.

**Unverified command**:
A command that the server confirms it sent but whose physical effect it cannot confirm.

**Step outcome**:
The phase, reason, and available evidence for one requested action. Preparation can time out before submission. In that case the step has a result without an action ID. A known ID stays with its step through cleanup.

**Sequence outcome**:
The overall status and ordered step trace of a managed sequence, including its lease cleanup. The status can remain uncertain even when every attempted step reports completion.

**Stop recovery**:
The control lifecycle after a stop request while the server finishes its stop commands and reaches a disarmed or error state. Completion describes the software lifecycle; physical stopping remains unverified.
