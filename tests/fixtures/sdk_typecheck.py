"""Static consumer fixture. Copy outside the checkout to check the installed SDK."""
from typing import Optional, Tuple, Union
from lite3.sdk import (
    ArmCapabilities, ArmJoint, ArmJointValues, ArmOperation, ArmTargets, ControlStatus, DevClient, DevClientError,
    DogActionName, DogActionStatus, DogFeedback, DogPhase,
    Environment, ActionResult, ArmJog, AsyncManagedClient, Deg, DogAction, DogPosture, SetAutonomous, SetAdaptiveElasticity, SetHolding, Stall, ToggleCrawl, ManagedClient, ManagedPhase, SequenceResult,
    ExecutionError, VerificationError, ReasonCode, SequenceStatus, get_default_strict, set_default_strict,
    PreflightError, PreflightResult, TargetTransport, check_preflight, validate_dog_action,
    validate_velocity, validate_arm_jog, BUILD_INFO, BuildInfo, ArmCachedFeedback,
    CleanupError, DevClientTimeout, CameraClient, CameraClientError, CameraFrame, CameraFrameUnavailable,
    CameraHealth, CameraHealthStatus, CameraKind, CameraSource, CameraSourceCatalog, CameraStream, DepthFrame,
    ArmState, ArmStatus, DogStatus, Angle, get_default_tolerance, set_default_tolerance,
)


def stall_actions(robot: ManagedClient) -> SequenceResult:
    robot.run(Stall(.01))
    return robot.run_sequence([Stall(.01), DogAction('move_forward')])


async def async_stall_actions(robot: AsyncManagedClient) -> SequenceResult:
    await robot.run(Stall(.01))
    return await robot.run_sequence([Stall(.01), DogAction('move_forward')])


def status_phase(url: str) -> Optional[DogPhase]:
    with DevClient(url) as robot:
        state = robot.status()
        if state.mode == 'disabled':
            return None
        return state.dog.phase


def jog_in_hardware(robot: DevClient, joint: ArmJoint) -> Optional[ControlStatus]:
    state = robot.status()
    if state.mode != 'hardware' or not state.arm.motion_enabled:
        return None
    current_environment: Environment = state.environment
    if current_environment not in ('dev', 'dist'):
        return None
    acquired = robot.acquire('typed-client')
    if acquired.status.arm.motion_enabled:
        return robot.arm_jog(joint, delta=Deg(0.5))
    return robot.release()


def arm_elbow(robot: DevClient) -> Optional[float]:
    try:
        state = robot.arm_state()
    except DevClientError as error:
        if error.status == 503:
            return None
        raise
    if state.observed:
        return state.position_deg.elbow
    return None


def arm_diagnostics_capabilities(robot: DevClient) -> Optional[ArmCapabilities]:
    state = robot.status()
    if state.mode == 'hardware' and state.environment == 'dev':
        return state.arm.capabilities
    return None


def poll_arm_operation(robot: DevClient, operation_id: str) -> ArmOperation:
    operation = robot.arm_operation(operation_id)
    if operation.phase in ('preflight', 'moving') and robot.lease is not None:
        robot.heartbeat()
    return operation


def cancel_arm_operation(robot: DevClient) -> Optional[ArmOperation]:
    return robot.arm_stop().arm.hardware_operation


def start_dog_action(robot: DevClient, name: DogActionName) -> Optional[DogActionStatus]:
    state = robot.status()
    if state.mode != 'hardware':
        return None
    feedback: DogFeedback = state.dog.feedback
    if not state.dog.actions_enabled or not feedback.fresh:
        return None
    return robot.dog_action(name, duration=1.0).dog.action


def lookup_dog_action(robot: DevClient, action_id: str) -> DogActionStatus:
    return robot.dog_action_status(action_id)


def default_dog_action(robot: DevClient, name: DogActionName) -> ControlStatus:
    if name == 'move_forward':
        return robot.move_forward()
    if name == 'move_backward':
        return robot.move_backward()
    if name == 'move_left':
        return robot.move_left()
    if name == 'move_right':
        return robot.move_right()
    if name == 'turn_left':
        return robot.turn_left()
    return robot.turn_right()


def managed_dog_action(url: str, name: DogActionName) -> ActionResult:
    with ManagedClient(url, owner='typed-managed-client', lease_policy='wait', startup_hook=None) as robot:
        result: ActionResult = robot.run(DogAction(name, duration=0.5, timeout=15))
        return result


async def async_managed_actions(url: str, name: DogActionName) -> SequenceResult:
    async with AsyncManagedClient(url, lease_policy='wait', startup_hook=None) as robot:
        result: ActionResult = await robot.run(DogAction(name, timeout=15))
        if result.phase != 'completed':
            robot.cancel()
            await robot.aclose()
            status = SequenceStatus.INTERRUPTED if result.phase == 'cancelled' else SequenceStatus.FAILED
            return SequenceResult(status, (result,), result.reason, result.reason_code)
        sequence: SequenceResult = await robot.run_sequence(
            [ArmJog('elbow', Deg(.5), timeout=15), ArmJog('elbow', Deg(-.5), timeout=15)])
        return sequence


def managed_arm_pair(url: str, joint: ArmJoint) -> Tuple[SequenceStatus, Tuple[Optional[ActionResult], ...]]:
    with ManagedClient(url, startup_hook=None) as robot:
        sequence: SequenceResult = robot.run_sequence(
            [ArmJog(joint, delta=Deg(0.5), timeout=10), ArmJog(joint, delta=Deg(-0.5), timeout=10)],
        )
        status: SequenceStatus = sequence.status
        trace: Tuple[Optional[ActionResult], ...] = sequence.trace
        return status, trace


def managed_evidence(result: ActionResult) -> Tuple[
        ManagedPhase, Optional[str], Optional[ControlStatus], Optional[ArmOperation]]:
    return result.phase, result.action_id, result.status, result.operation


def managed_evidence_from_error(error: Union[CleanupError, ExecutionError, VerificationError]) -> Tuple[
        Union[ActionResult, SequenceResult], Optional[ReasonCode]]:
    return error.result, error.result.reason_code


def configure_verification(strict: bool) -> bool:
    previous: bool = get_default_strict()
    set_default_strict(strict)
    return previous


def guarded_action(url: str, target: TargetTransport) -> PreflightResult:
    with DevClient(url, target=target) as robot:
        decision = robot.preflight('acquire')
        if not decision.ok:
            return decision
        acquired = robot.acquire('guarded-client')
        decision = robot.preflight('dog/stand-up', status=acquired.status)
        if decision.ok:
            robot.stand_up()
        return decision


def direct_postures(robot: DevClient) -> Tuple[ControlStatus, ControlStatus, ControlStatus, ControlStatus]:
    return robot.stand_up(), robot.stand_up_if_not(), robot.lie_down(), robot.lie_down_if_not()


def managed_postures(robot: ManagedClient) -> Tuple[ActionResult, ActionResult, ActionResult, ActionResult]:
    return (robot.run(DogPosture('standUp')), robot.run(DogPosture('standUpIfNot')),
            robot.run(DogPosture('lieDown')), robot.run(DogPosture('lieDownIfNot')))


async def async_postures(robot: AsyncManagedClient) -> SequenceResult:
    await robot.run(DogPosture('standUp'))
    await robot.run(DogPosture('standUpIfNot'))
    await robot.run(DogPosture('lieDown'))
    await robot.run(DogPosture('lieDownIfNot'))
    return await robot.run_sequence([DogPosture('standUpIfNot'), DogPosture('lieDown')])


def offline_cli_rules(state: ControlStatus, name: DogActionName) -> PreflightResult:
    validate_dog_action(name, duration=1., capabilities=state.dog.capabilities,
                        limits=state.dog.limits)
    validate_velocity(vy=-.5, limits=state.dog.limits)
    validate_arm_jog('elbow', 1., capabilities=state.arm.capabilities)
    parameters = DogAction(name, duration=1.)
    return check_preflight(state, 'dog/action', 'hardware', owns_lease=True, parameters=parameters)


def error_details(error: DevClientError) -> Optional[str]:
    if isinstance(error, PreflightError):
        return error.result.reasons[0].code
    code: Optional[str] = error.code
    return code


def installed_build() -> BuildInfo:
    commit: Optional[str] = BUILD_INFO.source_commit
    dirty: Optional[bool] = BUILD_INFO.source_dirty
    return BuildInfo(BUILD_INFO.version, commit, dirty, BUILD_INFO.build_id)


def cached_arm_feedback(robot: DevClient) -> Optional[ArmCachedFeedback]:
    arm = robot.status().arm
    if arm.closed or arm.reconnect_required:
        return None
    return arm.cached_feedback


def wait_arm_targets(robot: DevClient) -> Optional[ArmOperation]:
    previous_tolerance: Angle = get_default_tolerance()
    set_default_tolerance(Deg(5))
    set_default_tolerance(previous_tolerance)
    accepted: ControlStatus = robot.arm_action(ArmTargets(base=Deg(10.), shoulder=Deg(0.), elbow=Deg(-5.), wrist=Deg(0.), hand=Deg(0.)),
                                               tolerance=Deg(2.))
    operation = accepted.arm.hardware_operation
    assert operation is not None
    try:
        return robot.wait_arm_operation(operation.operation_id, timeout=5., renew_lease=True)
    except DevClientTimeout as error:
        operation_id: str = error.operation_id
        assert operation_id == operation.operation_id
        return error.operation


def camera_health(camera: CameraClient) -> CameraHealthStatus:
    health: CameraHealth = camera.health()
    return health.status


def camera_snapshot(camera: CameraClient) -> Optional[bytes]:
    try:
        return camera.snapshot()
    except CameraFrameUnavailable as error:
        health: CameraHealth = error.health
        status: CameraHealthStatus = health.status
        if status in ('starting', 'stale', 'error'):
            return None
        raise


def first_camera_frame(camera: CameraClient) -> bytes:
    with camera.stream() as frames:
        stream: CameraStream = frames
        for jpeg in stream:
            return jpeg
    return b''


def select_camera(camera: CameraClient, source: CameraSource) -> CameraSourceCatalog:
    try:
        return camera.select_source(source.id)
    except CameraClientError as error:
        status: Optional[int] = error.status
        if status == 409:
            return camera.sources()
        raise


def read_depth(camera: CameraClient, robot: ManagedClient) -> Optional[float]:
    kind: CameraKind = 'depth'
    frame: CameraFrame = camera.get_frame(kind)
    image: bytes = frame.image
    assert image
    other: CameraFrame = robot.get_camera_frame('arm')
    assert other.image
    by_id: CameraFrame = robot.get_camera_frame(source_id='camera-id')
    catalog: CameraSourceCatalog = robot.camera_sources()
    assert by_id.image and catalog.sources
    depth: Optional[DepthFrame] = frame.depth
    return None if depth is None else depth.distance_m(0, 0)


async def read_async_camera(robot: AsyncManagedClient) -> bytes:
    frame: CameraFrame = await robot.get_camera_frame('wide_angle')
    other: CameraFrame = await robot.get_camera_frame(source_id='camera-id')
    catalog: CameraSourceCatalog = await robot.camera_sources()
    assert other.image and catalog.sources
    return frame.image


def numeric_speed_actions(robot: DevClient, managed: ManagedClient, speed: float) -> SequenceResult:
    robot.move_forward(duration=.5, speed=speed)
    robot.move_backward(speed=speed)
    robot.move_left(duration=.5, speed=.5)
    robot.move_right(speed=speed)
    robot.turn_left(duration=1., speed=.3)
    robot.turn_right(speed=speed)
    robot.velocity(vx=-speed)
    return managed.run_sequence([DogAction('move_forward', speed=speed, duration=.5),
                                 DogAction('turn_left', speed=.2)])


async def async_numeric_speed_actions(robot: AsyncManagedClient, speed: float) -> SequenceResult:
    return await robot.run_sequence([DogAction('move_backward', speed=speed),
                                     DogAction('move_left'), DogAction('move_right', speed=.5),
                                     DogAction('turn_right', speed=.2)])


async def set_autonomous_mode(robot: AsyncManagedClient, enabled: bool) -> ActionResult:
    return await robot.run(SetAutonomous(enabled))


def configure_managed(robot: ManagedClient, enabled: bool) -> None:
    robot.run(SetHolding(enabled))
    robot.run(SetAutonomous(enabled))
    robot.run(SetAdaptiveElasticity(enabled))
    robot.run(ToggleCrawl())
    robot.run_sequence([ToggleCrawl(), DogPosture('standUpIfNot')])


async def configure_async_managed(robot: AsyncManagedClient, enabled: bool) -> None:
    await robot.run(SetHolding(enabled))
    await robot.run(SetAutonomous(enabled))
    await robot.run(SetAdaptiveElasticity(enabled))
    await robot.run(ToggleCrawl())
    await robot.run_sequence([ToggleCrawl(), DogPosture('standUpIfNot')])


def managed_observations(robot: ManagedClient) -> None:
    status: ControlStatus = robot.get_status()
    dog: DogStatus = robot.get_dog_status()
    arm: ArmStatus = robot.get_arm_status()
    sample: ArmState = robot.get_arm_state()
    action: DogActionStatus = robot.get_dog_action_status('action-id')
    operation: ArmOperation = robot.get_arm_operation('operation-id')
    assert status and dog and arm and sample and action and operation


async def async_managed_observations(robot: AsyncManagedClient) -> None:
    status: ControlStatus = await robot.get_status()
    dog: DogStatus = await robot.get_dog_status()
    arm: ArmStatus = await robot.get_arm_status()
    sample: ArmState = await robot.get_arm_state()
    action: DogActionStatus = await robot.get_dog_action_status('action-id')
    operation: ArmOperation = await robot.get_arm_operation('operation-id')
    assert status and dog and arm and sample and action and operation


def sync_startup_result(robot: ManagedClient) -> bool:
    return robot.get_dog_status().motion_enabled


async def async_startup_result(robot: AsyncManagedClient) -> bool:
    return (await robot.get_dog_status()).motion_enabled


def startup_hook_types(url: str) -> None:
    ManagedClient(url, startup_hook=sync_startup_result)
    AsyncManagedClient(url, startup_hook=async_startup_result)


def logging_configuration() -> bool:
    from lite3.sdk import configure_logging, flush_logging
    configure_logging(level='DEBUG', color=False)
    return flush_logging(timeout=1.0)
