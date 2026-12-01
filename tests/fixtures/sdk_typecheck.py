"""Static consumer fixture. Copy outside the checkout to check the installed SDK."""
from typing import Optional, Tuple
from lite3_dev_server import (
    armCapabilities, armJoint, armJointValues, armOperation, armTargets, controlStatus, devClient, devClientError,
    dogActionName, dogActionRequest, dogActionStatus, dogActionStatusRequest, dogFeedback, dogPhase,
    environment, actionResult, armJog, asyncManagedClient, deg, dogAction, dogPosture, managedClient, managedPhase, sequenceResult,
    preflightError, preflightResult, targetTransport, check_preflight, validate_dog_action,
    validate_velocity, validate_arm_jog, BUILD_INFO, buildInfo, armCachedFeedback, armCommissioning,
    armActionRequest, devClientTimeout, cameraClient, cameraClientError, cameraFrame, cameraFrameUnavailable,
    cameraHealth, cameraHealthStatus, cameraKind, cameraSource, cameraSourceCatalog, cameraStream, depthFrame,
    setSpeed, setSpeedRequest, speedLevel, validate_speed_level, armState, armStatus, dogStatus,
)
from lite3_dev_server_tools.testing import simulated_server


def isolated_simulation() -> controlStatus:
    with simulated_server(startup_timeout=10.0) as url, devClient(url) as robot:
        return robot.status()


def status_phase(url: str) -> Optional[dogPhase]:
    with devClient(url) as robot:
        state = robot.status()
        if state.mode == 'disabled':
            return None
        return state.dog.phase


def jog_in_simulation(robot: devClient, joint: armJoint) -> Optional[controlStatus]:
    state = robot.status()
    if state.mode != 'hardware':
        return None
    current_environment: environment = state.environment
    if current_environment != 'dev' or not state.arm.simulated:
        return None
    acquired = robot.acquire('typed-client')
    if acquired.status.arm.motion_enabled:
        return robot.arm_jog(joint, delta=deg(0.5))
    return robot.release()


def arm_elbow(robot: devClient) -> Optional[float]:
    try:
        state = robot.arm_state()
    except devClientError as error:
        if error.status == 503:
            return None
        raise
    positions = state.position_deg
    if state.observed and positions is not None:
        return positions.elbow
    return None


def arm_diagnostics_capabilities(robot: devClient) -> Optional[armCapabilities]:
    state = robot.status()
    if state.mode == 'hardware' and state.environment == 'dev' and not state.arm.simulated:
        return state.arm.capabilities
    return None


def poll_arm_operation(robot: devClient, operation_id: str) -> armOperation:
    operation = robot.arm_operation(operation_id)
    if operation.phase in ('preflight', 'moving') and robot.lease is not None:
        robot.heartbeat()
    return operation


def cancel_arm_operation(robot: devClient) -> Optional[armOperation]:
    return robot.arm_stop().arm.operation


def start_dog_action(robot: devClient, name: dogActionName) -> Optional[dogActionStatus]:
    state = robot.status()
    if state.mode != 'hardware':
        return None
    feedback: dogFeedback = state.dog.feedback
    if not state.dog.actions_enabled or not feedback.fresh:
        return None
    return robot.dog_action(name, duration=1.0).dog.action


def dog_action_request(lease: str, seq: int, name: dogActionName) -> dogActionRequest:
    speed = .2 if name in ('turn_left', 'turn_right') else None
    return dogActionRequest(lease=lease, seq=seq, name=name, duration=1.0, speed=speed)


def lookup_dog_action(robot: devClient, action_id: str) -> dogActionStatus:
    request = dogActionStatusRequest(id=action_id)
    return robot.dog_action_status(request.id)


def default_dog_action(robot: devClient, name: dogActionName) -> controlStatus:
    if name == 'forward':
        return robot.forward()
    if name == 'backward':
        return robot.backward()
    if name == 'turn_left':
        return robot.turn_left()
    return robot.turn_right()


def managed_dog_action(url: str, name: dogActionName) -> actionResult:
    with managedClient(url, owner='typed-managed-client', lease_policy='wait') as robot:
        result: actionResult = robot.run(dogAction(name, duration=0.5), timeout=15)
        return result


async def async_managed_actions(url: str, name: dogActionName) -> sequenceResult:
    async with asyncManagedClient(url, lease_policy='wait') as robot:
        result: actionResult = await robot.run(dogAction(name), timeout=15)
        if result.phase != 'completed':
            robot.cancel()
            await robot.aclose()
            return sequenceResult(result.phase, (result,), result.reason)
        sequence: sequenceResult = await robot.run_sequence(
            [armJog('elbow', deg(.5)), armJog('elbow', deg(-.5))], policy='completed_only', timeout=15)
        return sequence


def managed_arm_pair(url: str, joint: armJoint) -> Tuple[managedPhase, Tuple[actionResult, ...]]:
    with managedClient(url) as robot:
        sequence: sequenceResult = robot.run_sequence(
            [armJog(joint, delta=deg(0.5)), armJog(joint, delta=deg(-0.5))],
            policy='completed_only', timeout=10,
        )
        phase: managedPhase = sequence.phase
        results: Tuple[actionResult, ...] = sequence.results
        return phase, results


def managed_evidence(result: actionResult) -> Tuple[
        managedPhase, Optional[str], Optional[controlStatus], Optional[armOperation]]:
    return result.phase, result.action_id, result.status, result.operation


def guarded_action(url: str, target: targetTransport) -> preflightResult:
    with devClient(url, target=target) as robot:
        decision = robot.preflight('acquire')
        if not decision.ok:
            return decision
        acquired = robot.acquire('guarded-client')
        decision = robot.preflight('dog/stand', status=acquired.status)
        if decision.ok:
            robot.stand()
        return decision


def direct_postures(robot: devClient) -> Tuple[controlStatus, controlStatus, controlStatus, controlStatus]:
    return robot.stand_up(), robot.stand_up_if_not(), robot.lie_down(), robot.lie_down_if_not()


def managed_postures(robot: managedClient) -> Tuple[actionResult, actionResult, actionResult, actionResult]:
    return robot.stand_up(), robot.stand_up_if_not(), robot.lie_down(), robot.lie_down_if_not()


async def async_postures(robot: asyncManagedClient) -> sequenceResult:
    await robot.stand_up()
    await robot.stand_up_if_not()
    await robot.lie_down()
    await robot.lie_down_if_not()
    return await robot.run_sequence([dogPosture('standUpIfNot'), dogPosture('lieDown')],
                                    policy='completed_only')


def offline_cli_rules(state: controlStatus, name: dogActionName) -> preflightResult:
    validate_dog_action(name, duration=1., capabilities=state.dog.capabilities,
                        limits=state.dog.limits, speed_level=state.dog.speed_level)
    validate_velocity(vx=.1, limits=state.dog.limits)
    validate_arm_jog('elbow', 1., capabilities=state.arm.capabilities)
    speed = .2 if name in ('turn_left', 'turn_right') else None
    parameters = dogAction(name, speed=speed, duration=1.)
    return check_preflight(state, 'dog/action', 'simulation', owns_lease=True, parameters=parameters)


def error_details(error: devClientError) -> Optional[str]:
    if isinstance(error, preflightError):
        return error.result.reasons[0].code
    code: Optional[str] = error.code
    return code


def installed_build() -> buildInfo:
    commit: Optional[str] = BUILD_INFO.source_commit
    dirty: Optional[bool] = BUILD_INFO.source_dirty
    return buildInfo(BUILD_INFO.version, commit, dirty, BUILD_INFO.build_id)


def cached_arm_feedback(robot: devClient) -> Optional[armCachedFeedback]:
    arm = robot.status().arm
    commissioning: Optional[armCommissioning] = arm.commissioning
    if commissioning is None or arm.reconnect_required:
        return None
    return arm.cached_feedback


def wait_simulated_targets(robot: devClient) -> Optional[armOperation]:
    accepted: controlStatus = robot.arm_action(armTargets(base=deg(10.), elbow=deg(-5.)), duration=3.,
                                               tolerance=deg(2.))
    operation = accepted.arm.operation
    assert operation is not None
    try:
        return robot.wait_arm_operation(operation.operation_id, timeout=5., renew_lease=True)
    except devClientTimeout as error:
        operation_id: str = error.operation_id
        assert operation_id == operation.operation_id
        return error.operation


def arm_action_request(lease: str, seq: int) -> armActionRequest:
    return armActionRequest(lease=lease, seq=seq, targets=armJointValues(base=5., hand=-3.), duration=2.)


def camera_health(camera: cameraClient) -> cameraHealthStatus:
    health: cameraHealth = camera.health()
    return health.status


def camera_snapshot(camera: cameraClient) -> Optional[bytes]:
    try:
        return camera.snapshot()
    except cameraFrameUnavailable as error:
        health: cameraHealth = error.health
        status: cameraHealthStatus = health.status
        if status in ('starting', 'stale', 'error'):
            return None
        raise


def first_camera_frame(camera: cameraClient) -> bytes:
    with camera.stream() as frames:
        stream: cameraStream = frames
        for jpeg in stream:
            return jpeg
    return b''


def select_camera(camera: cameraClient, source: cameraSource) -> cameraSourceCatalog:
    try:
        return camera.select_source(source.id)
    except cameraClientError as error:
        status: Optional[int] = error.status
        if status == 409:
            return camera.sources()
        raise


def read_depth(camera: cameraClient, robot: managedClient) -> Optional[float]:
    kind: cameraKind = 'depth'
    frame: cameraFrame = camera.get_frame(kind)
    image: bytes = frame.image
    assert image
    other: cameraFrame = robot.get_camera_frame('arm')
    assert other.image
    depth: Optional[depthFrame] = frame.depth
    return None if depth is None else depth.distance_m(0, 0)


async def read_async_camera(robot: asyncManagedClient) -> bytes:
    frame: cameraFrame = await robot.get_camera_frame('wide_angle')
    return frame.image
def speed_level_actions(robot: devClient, managed: managedClient, level: speedLevel) -> sequenceResult:
    validate_speed_level(level)
    request = setSpeedRequest(lease='lease', seq=1, level=level)
    assert request.level is not None
    robot.set_speed(request.level)
    managed.set_speed()
    return managed.run_sequence([setSpeed(level), dogAction('forward', duration=.5)],
                                policy='completed_only')


async def async_speed_level_actions(robot: asyncManagedClient, level: speedLevel) -> sequenceResult:
    await robot.set_speed(level)
    return await robot.run_sequence([setSpeed(), dogAction('backward')], policy='completed_only')


async def set_autonomous_mode(robot: asyncManagedClient, enabled: bool) -> actionResult:
    return await robot.set_autonomous(enabled)


async def managed_observations(robot: managedClient, async_robot: asyncManagedClient) -> None:
    for observer in (robot, async_robot):
        status: controlStatus = await observer.get_status()
        dog: dogStatus = await observer.get_dog_status()
        gear: speedLevel = await observer.get_speed()
        arm: armStatus = await observer.get_arm_status()
        sample: armState = await observer.get_arm_state()
        action: dogActionStatus = await observer.get_dog_action_status('action-id')
        operation: armOperation = await observer.get_arm_operation('operation-id')
        assert status and dog and gear and arm and sample and action and operation


def logging_configuration() -> bool:
    from lite3_dev_server import configure_logging, flush_logging
    configure_logging(level='DEBUG', color=False)
    return flush_logging(timeout=1.0)
