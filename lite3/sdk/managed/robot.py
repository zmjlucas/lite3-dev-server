"""Shared managed-client resources. No API here acquires a lease implicitly on connect."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Tuple, Type, TypeVar, Union, cast

from lite3._compatibility import Compatibility
from lite3.connection import Connection, Profile, load_profile
from .. import api
from .._conversion import _arm_reconnect_record
from .._records import from_wire
from ..settings import ExecutionSettings, requirements

if TYPE_CHECKING:
    from lite3.recording import Recorder
    from lite3.sequence import Sequence

T = TypeVar('T', bound='Robot')
Result = TypeVar('Result')


class Robot:
    _engine: Any
    _session: Any = None
    _connection: Optional[Connection] = None
    _recorder: Any = None

    @classmethod
    def from_profile(cls: Type[T], name: str, **options: Any) -> T:
        return cls.connect(load_profile(name), **options)

    @classmethod
    def from_ssh(cls: Type[T], *, host: str = '192.168.1.103', jump: Optional[str] = None,
                 **options: Any) -> T:
        return cls.connect(Profile(host=host, jump=jump), **options)

    @classmethod
    def connect(cls: Type[T], profile: Profile, **options: Any) -> T:
        requirements(profile.constraints)
        password = options.pop('password', None)
        connection = (Connection.open(profile, password=password) if password is not None
                      else Connection.open(profile))
        try:
            robot = cls(connection.url, **options)  # type: ignore[call-arg]
            robot._connection = connection
            return robot
        except BaseException:
            connection.close()
            raise

    @property
    def _robot(self) -> Robot:
        return self

    @property
    def compatibility(self) -> Optional[Compatibility]:
        return cast(Optional[Compatibility], self._engine._client.compatibility)

    @property
    def constraints(self) -> Dict[str, Any]:
        return requirements(self._connection.profile.constraints) if self._connection else {}

    def _independent(self) -> None:
        if self._session is not None:
            raise RuntimeError('Use the current control session for this command')

    def _drive(self, path: str, args: Dict[str, Any]) -> Any:
        raise RuntimeError('Continuous input requires an explicit control session')

    def _read(self, method: str, *args: Any) -> Any:
        client = self._engine._observer
        result = getattr(client, method)(*args)
        if method == 'arm_reconnect':
            return _arm_reconnect_record(result)
        if method in ('estop', 'reset'):
            return from_wire(api.ControlStatus, result)
        if method == 'speaker_status':
            return from_wire(api.SpeakerStatus, result)
        return result

    def _record_call(self, steps: List[Tuple[str, Dict[str, Any]]], settings: ExecutionSettings,
                     send: Callable[[], Result]) -> Result:
        recorder = self._recorder
        if recorder is None:
            return send()
        return cast(Result, recorder.capture(steps, settings, send))

    def record(self, name: str, mode: str = 'teaching', **options: Any) -> Recorder:
        from lite3.recording import Recorder
        return Recorder(self, name, mode, **options)

    def sequence(self, *, constraints: Optional[Dict[str, Any]] = None) -> Sequence:
        from lite3.sequence import Sequence
        return Sequence(constraints=requirements(self.constraints, constraints or {}))

    def load_sequence(self, path: Union[str, Path]) -> Sequence:
        from lite3.sequence import Sequence
        return Sequence.load(path)
