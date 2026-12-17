"""The worker owns a single viewer connection and at most one control session."""
from dataclasses import asdict
import threading
import time
from lite3.connection import Profile, list_profiles, save_profile
from lite3.sdk import ManagedClient, Deg, ExecutionSettings, __version__

from .commands import Commands
from .files import Files
from .frames import Frames
from .maintenance import maintain


class Session(Commands, Files):
    def __init__(self, emit):
        super().__init__()
        self.emit = emit
        self.frames = Frames(emit)
        self.robot = self.control = self.profile = self.status = None
        self.busy = self.error = self.recorder = self.review = None
        self.sources = []
        self.profiles = list_profiles()
        self.progress = None
        self.cursor = None
        self.record_info = {}
        self.review_info = {}
        self.export_settings = ExecutionSettings()
        self.init_files()
        self.guard = threading.Lock()
        self.closed = threading.Event()

    def log(self, value):
        self.emit(event='log', data=str(value))

    def state(self):
        features = self.robot.compatibility if self.robot else None
        return dict(profile=self.profile, profiles=self.profiles, connected=bool(self.robot),
                    controlling=bool(self.control and self.control.active),
                    status=self.status, sources=self.sources, sdk=__version__, exportSettings=self.export_settings,
                    service=features.release.server if features else None,
                    recording=self.recorder.mode if self.recorder else None, reviewing=self.review is not None,
                    busy=self.busy, error=self.error, target=self.target,
                    armHistory=self.arm_history, pendingArm=self.pending_arm,
                    cameraCompatible=bool(features and features.camera),
                    controlCompatible=bool(features and features.control), sequence=self.sequence.to_dict(),
                    path=self.path, modified=self.modified, recent=self.recent,
                    evidence=self.runner.result if self.runner else None, cursor=self.cursor,
                    recordInfo=self.record_info, reviewInfo=self.review_info)

    def update(self):
        self.emit(event='state', data=self.state())

    def monitor(self):
        while not self.closed.wait(.2):
            robot = self.robot
            if self.recorder:
                self.record_info.update(size=self.recorder.size_bytes)
            if robot is None:
                continue
            if robot.compatibility and robot.compatibility.control:
                try:
                    status = asdict(robot.status())
                except Exception as error:
                    if self.robot is robot:
                        self.status = None
                        self.error = str(error)
                else:
                    if self.robot is robot:
                        self.accept_status(status)
            if self.robot is robot:
                if self.control and not self.control.active and not self.busy:
                    try:
                        self.release()
                    except Exception as error:
                        self.log(error)
                self.update()

    def require_control(self):
        if self.review or not self.status or not self.control or not self.control.active:
            raise RuntimeError('Take control of the live robot first')
        return self.control

    def release(self):
        control, self.control = self.control, None
        self.pending_arm = False
        if control:
            try:
                return control.stop_and_release()
            finally:
                self.runner = None

    def disconnect(self):
        try:
            self.release()
        finally:
            robot, self.robot = self.robot, None
            self.frames.set_robot(None)
            self.target = {}
            self.arm_history = []
            self.profile = self.status = self.error = None
            self.sources = []
            if robot:
                robot.close()

    def connect(self, profile, password=None):
        if self.robot or self.review:
            raise RuntimeError('Disconnect the current target or close playback first')
        selected = Profile(**profile)
        robot = ManagedClient.connect(selected, owner='Lite3 Studio', password=password, startup_hook=None)
        try:
            robot.__enter__()
            if robot.compatibility.control:
                self.accept_status(asdict(robot.status()))
            if robot.compatibility.camera:
                try:
                    self.sources = robot.camera.sources().sources
                except Exception as error:
                    self.log(error)
            self.profile, self.robot = selected, robot
            self.export_settings = ExecutionSettings(constraints=robot.constraints)
            if not self.sequence.steps and not self.path and not self.sequence.poses:
                self.sequence = robot.sequence()
            self.frames.set_robot(robot if robot.compatibility.camera else None)
            if robot.compatibility.release.warning:
                self.log(robot.compatibility.release.warning)
        except BaseException:
            robot.close()
            self.status = self.robot = self.profile = None
            self.arm_history = []
            raise
        self.log('Viewing ' + selected.name)
        return self.state()

    def handle(self, method, params):
        if method == 'state':
            return self.state()
        if method in ('subscribe', 'unsubscribe', 'snapshot'):
            return getattr(self.frames, method)(**params)
        if method == 'estop':
            if self.review or not self.robot:
                raise ValueError('Connect to a live robot')
            status = self.robot.emergency_stop()
            self.accept_status(asdict(status))
            try:
                self.release()
            except Exception as error:
                self.log(error)
            return status
        if method == 'release':
            return self.release()
        if method == 'cancel_wait':
            return self.require_control().cancel_wait()
        if method == 'files' and params['op'] in ('preview', 'pause'):
            return self.files(**params)
        if method == 'preview':
            return self.command(params['text'], False)
        if method == 'execute' and params['method'] == 'dog.end_drive':
            return self.execute(**params)
        if not self.guard.acquire(blocking=False):
            raise RuntimeError('Wait for the current operation')
        quiet = method == 'execute' and params['method'] == 'dog.velocity'
        try:
            if not quiet:
                self.busy = method
                self.update()
            return self.dispatch(method, params)
        finally:
            self.busy = None
            self.guard.release()

    def dispatch(self, method, params):
        if method == 'connect':
            return self.connect(**params)
        if method == 'disconnect':
            if self.recorder:
                raise RuntimeError('Finish the recording first')
            return self.disconnect()
        if method == 'save_profile':
            save_profile(Profile(**params['profile']))
            self.profiles = list_profiles()
            return self.profiles
        if method == 'service':
            selected = Profile(**params['profile'])
            if self.review or self.control or self.recorder or (self.profile and selected != self.profile):
                raise RuntimeError('End control and recording before maintenance on this target')
            return maintain(selected, params['action'], params.get('password'),
                            lambda msg: self.emit(event='progress', data=msg))
        if method == 'files':
            return self.files(**params)
        if method == 'recording':
            from .recordings import recordings
            return recordings(self, **params)
        if method == 'save_pose':
            return self.save_pose(**params)
        if self.review or not self.robot:
            raise RuntimeError('Connect to a live robot')
        if method == 'take_control':
            if self.control:
                if self.control.active:
                    raise RuntimeError('Already controlling')
                self.release()
            control = self.robot.control(strict=params.get('strict', True),
                                         tolerance=Deg(params.get('tolerance', 5)))
            self.control = control.__enter__()
            try:
                self.accept_status(asdict(self.robot.status()))
                self.export_settings = control.settings
            except BaseException:
                self.release()
                raise
            return True
        if method in ('sample', 'reconnect_arm'):
            result = self.robot.arm.sample() if method == 'sample' else self.robot.arm.reconnect()
            self.accept_status(asdict(self.robot.status()))
            return result
        if method == 'sync':
            return self.sync()
        if method == 'command':
            return self.command(params['text'], True)
        if method == 'execute':
            return self.execute(**params)
        if method == 'pending_result':
            if self.runner and self.runner.result.phase == 'pending':
                return self.runner.reconcile()
            if self.pending_arm:
                control = self.require_control()
                self.pending_arm = False
                return self.arm_result(control.pending_result)
            return self.require_control().pending_result()
        if method == 'reset':
            return self.robot.reset(params['revision'])
        raise ValueError('Unknown operation ' + method)

    def shutdown(self):
        self.closed.set()
        try:
            self.release()
        finally:
            try:
                if self.recorder:
                    self.recorder.__exit__(None, None, None)
            finally:
                self.disconnect()
