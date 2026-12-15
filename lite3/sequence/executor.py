"""Run reviewed instructions through one explicit control session."""
import asyncio
from contextlib import contextmanager
from typing import Any, ContextManager, Iterator, List, Optional, Tuple

from lite3.sdk._public_types import ActionResult, SequenceResult
from lite3.sdk.managed._policy import SequenceStatus
from lite3.sdk.managed.session import SettingsScope, WaitCancelled
from lite3.protocol.verification import Decision, decide
from .model import Params, Phase, RunResult, Step


class Runner:
    """A fixed copy of the reviewed steps and the evidence for this run."""

    def __init__(self, control: Any, steps: Tuple[Step, ...], constraints: Params) -> None:
        self._control = control
        self._steps = steps
        self._constraints = constraints
        self._scope: Optional[SettingsScope] = None
        self._index = 0
        self._end = 0
        self._pause = False
        self._phase: Phase = 'ready'
        self._reason: Optional[str] = None
        self._trace: List[Optional[ActionResult]] = [None] * len(steps)

    @property
    def result(self) -> RunResult:
        return RunResult(self._phase, self._index, tuple(self._trace), self._reason)

    def pause(self) -> None:
        """Stop at the next instruction boundary. A continuous group has one boundary."""
        self._pause = True

    def confirm(self) -> RunResult:
        """Acknowledge one checkpoint without submitting the next instruction."""
        if self._phase != 'checkpoint':
            raise RuntimeError('No checkpoint is awaiting confirmation')
        self._trace[self._index] = ActionResult('completed', reason=self._reason)
        self._index += 1
        self._reason = None
        self._phase = 'paused' if self._index < len(self._steps) else 'completed'
        return self.result

    def run(self) -> Any:
        """Run to completion, a pause, a checkpoint or a blocking outcome."""
        return self._async() if self._control.asynchronous else self._sync()

    def step(self) -> Any:
        """Submit at most one instruction, including inside a continuous group."""
        return self._async(single=True) if self._control.asynchronous else self._sync(single=True)

    def reconcile(self) -> Any:
        """Collect the outstanding result after Cancel waiting. Leave progression paused."""
        if self._phase != 'pending':
            raise RuntimeError('No pending operation to confirm')
        return self._async(pending=True) if self._control.asynchronous else self._sync(pending=True)

    @contextmanager
    def _progress(self, pending: bool) -> Iterator[bool]:
        if self._phase == 'running':
            raise RuntimeError('The current instruction is still running')
        if self._phase not in ('ready', 'paused') and not (pending and self._phase == 'pending'):
            yield False
            return
        self._phase, self._reason, self._pause = 'running', None, False
        try:
            yield True
            if self._phase == 'running':
                self._phase = 'completed' if self._index == len(self._steps) else 'paused'
        except WaitCancelled as error:
            self._phase, self._reason = 'pending', str(error)
        except asyncio.CancelledError:
            self._phase = 'cancelled'
            raise
        except Exception as error:
            self._reason = str(error)
            self._phase = 'blocked' if isinstance(error, ValueError) else 'failed'
            evidence = getattr(error, 'result', None)
            if isinstance(evidence, SequenceResult):
                self._trace[self._index:self._end] = evidence.trace
            elif self._index < len(self._steps):
                self._trace[self._index] = (evidence if isinstance(evidence, ActionResult)
                                            else ActionResult('fault', reason=self._reason))

    def _step_settings(self) -> ContextManager[None]:
        if self._scope is None:
            self._scope = self._control.check_requirements(self._constraints)
        return self._scope()

    def _requests(self, single: bool, pending: bool) -> Iterator[Any]:
        if pending:
            yield self._control.pending_result()
            return
        while self._index < len(self._steps) and self._phase == 'running' and not self._pause:
            step = self._steps[self._index]
            if step.method == 'checkpoint':
                self._phase, self._reason = 'checkpoint', step.args['label']
                return
            self._end = self._index + 1
            if not single and step.group:
                while self._end < len(self._steps) and self._steps[self._end].group == step.group:
                    self._end += 1
            if self._end > self._index + 1:
                yield self._control.continuous([(item.method, item.args)
                                                for item in self._steps[self._index:self._end]])
            elif step.method == 'wait':
                yield self._control.wait(step.args['seconds'])
            else:
                device, method = step.method.split('.')
                yield getattr(getattr(self._control, device), method)(**step.args)
            if single:
                return

    def _accept(self, outcome: Any) -> None:
        if isinstance(outcome, SequenceResult):
            self._trace[self._index:self._end] = outcome.trace
            passed = outcome.status == SequenceStatus.FINISHED
        else:
            self._trace[self._index] = outcome
            strict = getattr(getattr(self._control, 'settings', None), 'strict', True)
            passed = decide(outcome.phase, outcome.reason_code, strict) in (Decision.PROCEED, Decision.WARN)
        if passed:
            self._index = self._end
        else:
            self._phase, self._reason = 'failed', outcome.reason

    def _sync(self, single: bool = False, pending: bool = False) -> RunResult:
        with self._progress(pending) as proceed:
            if proceed:
                with self._step_settings():
                    for request in self._requests(single, pending):
                        self._accept(request)
        return self.result

    async def _async(self, single: bool = False, pending: bool = False) -> RunResult:
        with self._progress(pending) as proceed:
            if proceed:
                with self._step_settings():
                    for request in self._requests(single, pending):
                        self._accept(await request)
        return self.result
