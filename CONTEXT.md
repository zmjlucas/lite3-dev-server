# Lite3 Development Control

This context covers shared control and observation of the Lite3 dog and R5 arm, including camera capture.

## Language

**Capture session**:
The server's shared capture of one camera source, including its latest frame and lifetime. A session can start before the source identity is known.

**Control lease**:
Time-limited exclusive ownership of robot control, shared by the dog and R5 arm. Expiry revokes ownership and starts stop handling.

**Managed execution**:
One caller-requested action or ordered sequence coordinated by a managed client, from validation and preparation through its outcome and cleanup.

**Sequence policy**:
A selection of step outcomes that lets an ordered managed sequence continue after required cleanup. The default permits failed and timed-out steps and stops on cancellation or fault.

**Step outcome**:
The phase, reason, and available evidence for one requested action. Preparation can time out before submission. In that case the step has a result without an action ID. A known ID stays with its step through cleanup.

**Sequence outcome**:
The overall status and ordered step trace of a managed sequence, including its lease cleanup. The status can remain uncertain even when every attempted step reports completion.

**Stop recovery**:
The control lifecycle after a stop request while the server finishes its stop commands and reaches a disarmed or error state. Completion describes the software lifecycle; physical stopping remains unverified.
