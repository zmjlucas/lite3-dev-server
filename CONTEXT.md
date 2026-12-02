# Lite3 Development Control

This context covers shared control and observation of the Lite3 dog and R5 arm, including camera capture.

## Language

**Capture session**:
The server's shared capture of one camera source, including its latest frame and lifetime. A session can start before the source identity is known.

**Control lease**:
Time-limited exclusive ownership of robot control, shared by the dog and R5 arm. Expiry revokes ownership and starts stop handling.

**Managed execution**:
One caller-requested action or ordered sequence coordinated by a managed client, from validation and preparation through its outcome and cleanup.

**Completed-only sequence policy**:
An explicit policy for an ordered managed sequence to advance only after a completed step. Every other step outcome halts the sequence.

**Step outcome**:
The available evidence for one action attempted in a managed sequence. A step can report completion while the sequence's lease cleanup remains uncertain.

**Sequence outcome**:
The overall outcome of a managed sequence, including its lease cleanup. It can remain uncertain even when every attempted step reports completion.

**Stop recovery**:
The control lifecycle after a stop request while the server finishes its stop commands and reaches a disarmed or error state. Completion describes the software lifecycle; physical stopping remains unverified.
