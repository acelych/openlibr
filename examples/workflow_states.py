"""Application-level WorkflowRunner example driven by the real task channel.

Run from the project root with ``python -m examples.workflow_states``.

The business controller is a small stand-in for the knowledge controller: it
keeps a state/task queue and implements the same ``task``/``submit`` contract
used by WorkflowChannel. ``WorkflowRunner`` opens a real WorkflowChannel for
each business state and creates one Agent for that state.

The adapter subclass implements only ``Harness.execute``. Inside the run it
reads ``self.context.environment()`` and uses the same ``taskGet``/``taskSet``
client as ``openlibr task --get`` and ``openlibr task --set``. Every
submission happens while the Agent is running and carries the taskId bound by
``taskGet``, so the context records the work as part of the run. The stand-in
controller rejects the very first submission once; the adapter retries the
same bound task and the state continues.
"""

import json
import os
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from openlibr import Config
from openlibr.agent import Agent, AgentConfigBuilder
from openlibr.cli.knowledge import WorkflowClientError, taskGet, taskSet
from openlibr.pipeline import createWorkflowAgent
from openlibr.workflows.controller import (
    SubmissionResult, WorkflowError, WorkflowTask,
)
from openlibr.workflows.runner import WorkflowRunner

from .dummy_harness import DummyHarness


@dataclass(frozen=True)
class _State:
    activity: str
    actions: tuple[str, ...]


class _ChannelHarness(DummyHarness):
    """Dummy adapter that drives the documented task client from ``execute``."""

    name = "workflow-dummy"

    def execute(self) -> None:
        environment = self.context.environment()
        task = taskGet(environment)
        retried = False
        while not isinstance(task, SubmissionResult):
            receipt = self._submit(environment, task, retried)
            retried = True
            self.context.appendAssistant(receipt.text)
            print(f"  {task.taskId} {task.action}: {receipt.text}")
            task = taskGet(environment)
        if not (task.stateComplete and not task.finished):
            raise AssertionError("the state did not finish cleanly")
        print(f"  context entries kept: {len(self.context.entries())}")
        self.complete("state complete")

    def _submit(self, environment, task, retried):
        payload = {"action": task.action}
        try:
            return taskSet(environment, payload)
        except WorkflowClientError as error:
            if retried:
                raise
            print(f"  rejected (expected): {error}")
            return taskSet(environment, payload)


class _ChannelController:
    """Minimal controller with the taskId-binding contract of the channel."""

    def __init__(self, states) -> None:
        self._states = tuple(_State(*state) for state in states)
        self._stateIndex = 0
        self._served = 0
        self._sequence = 0
        self._task: WorkflowTask | None = None
        self._receipts: dict[str, tuple[str, SubmissionResult]] = {}
        self._stateComplete = False
        self._stateEndConfirmed = False
        self._finished = False
        self._rejectNext = True
        self.derivedVisible = False
        self.answer = None
        self.request = None
        self.consumed: list[tuple[str, str, str]] = []
        self._createTask()

    def _createTask(self) -> None:
        if self._finished or self._stateComplete:
            self._task = None
            return
        self._sequence += 1
        self._task = WorkflowTask(
            taskId=f"task-{self._sequence}",
            activity=self.activity,
            action=self._states[self._stateIndex].actions[self._served],
            itemId=f"item-{self._served + 1}",
            instruction=f"{self.activity}/{self.action} item {self._served + 1}",
        )

    def _currentAction(self) -> str:
        return self._states[self._stateIndex].actions[
            min(self._served, len(self._states[self._stateIndex].actions) - 1)
        ]

    @property
    def activity(self) -> str:
        return self._states[self._stateIndex].activity

    @property
    def action(self) -> str:
        return self._currentAction()

    @property
    def stateComplete(self) -> bool:
        return self._stateComplete

    @property
    def stateEndConfirmed(self) -> bool:
        return self._stateEndConfirmed

    @property
    def finished(self) -> bool:
        return self._finished

    def task(self) -> WorkflowTask | None:
        return self._task

    def submit(self, payload, taskId=None) -> SubmissionResult:
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        cached = self._receipts.get(taskId or "")
        if cached is not None:
            if cached[0] != canonical:
                raise WorkflowError(
                    "The task was already completed with a different answer"
                )
            return cached[1]
        if self._finished or self._stateComplete or self._task is None:
            raise WorkflowError("No current task; the state is complete")
        if taskId != self._task.taskId:
            raise WorkflowError(
                "Submission is not bound to the current task; run task --get"
            )
        if payload.get("action") != self._task.action:
            raise ValueError("answer action does not match the current task")
        if self._rejectNext:
            self._rejectNext = False
            raise WorkflowError(
                "The stand-in controller rejected this submission; retry the "
                "same task"
            )
        task = self._task
        self._served += 1
        if self._served >= len(self._states[self._stateIndex].actions):
            self._stateComplete = True
            self._task = None
        else:
            self._createTask()
        receipt = SubmissionResult(
            text=f"consumed {task.action} ({task.taskId})",
            stateComplete=self._stateComplete,
            finished=self._finished,
            nextTask=self._task,
        )
        self._receipts[task.taskId] = (canonical, receipt)
        self.consumed.append((task.activity, task.action, task.taskId))
        return receipt

    def confirmStateEnd(self) -> None:
        self._stateEndConfirmed = True

    def advanceState(self) -> bool:
        if self._stateIndex + 1 >= len(self._states):
            self._finished = True
            return False
        self._stateIndex += 1
        self._served = 0
        self._stateComplete = False
        self._stateEndConfirmed = False
        self._createTask()
        return True

    def validateStagePermissions(self, activity, action, derivedVisible) -> None:
        return None

    def validateTaskPrompt(self, task) -> None:
        return None

    def counts(self) -> dict:
        return {
            "states": len(self._states),
            "tasks": self._sequence,
            "receipts": len(self._receipts),
        }


class _AgentFactory:
    """Create one real Agent at each business state boundary."""

    def __init__(
        self, config: Config, work: Path, controller: _ChannelController,
        implementations: dict[str, type],
    ):
        self._config = config
        self._work = work
        self._controller = controller
        self._implementations = implementations

    def __call__(self) -> Agent:
        print(f"create Agent for: {self._controller.activity}")
        return createWorkflowAgent(
            self._config, self._work,
            implementations=self._implementations,
        )


class WorkflowStatesExample:
    """Own the temporary Config and business-state demonstration."""

    def __init__(self, root: Path) -> None:
        self._root = root
        work = root / "work"
        work.mkdir()
        self._work = work
        implementations = {_ChannelHarness.name: _ChannelHarness}
        self._implementations = implementations
        AgentConfigBuilder.createFrom(
            root / "agent", {"provider_config": {}}, impl=_ChannelHarness,
        )
        self._config = Config.load(
            root / "config.json", implementations=implementations,
        )
        self._config.update({
            "harness": _ChannelHarness.name,
            "model": "dummy-model",
            "paths": {
                "library": str(root / "library"),
                "workspace": str(work),
                "temporary": str(root / "tmp"),
                "artifacts": str(root / "artifacts"),
            },
        })

    def run(self) -> None:
        controller = _ChannelController([
            ("initialize_experience", ("prepare_input", "tag_fact", "tag_fact")),
            ("question_experiences", ("judge_current",)),
            ("reorganize_prior", ("reorganize_tags", "edit_derived")),
        ])
        factory = _AgentFactory(
            self._config, self._work, controller, self._implementations,
        )
        result = WorkflowRunner(
            controller, workspace=self._work,
        ).run(factory)

        print(f"result: status={result.status} counts={result.counts}")
        for activity, action, taskId in controller.consumed:
            print(f"  {activity}: {action} ({taskId})")


def main() -> None:
    with TemporaryDirectory(prefix="openlibr-workflow-states-") as root:
        rootPath = Path(root)
        previousAdapter = os.environ.get("OPENLIBR_AGENT_DIR")
        os.environ["OPENLIBR_AGENT_DIR"] = str(rootPath / "agent")
        try:
            WorkflowStatesExample(rootPath).run()
        finally:
            if previousAdapter is None:
                os.environ.pop("OPENLIBR_AGENT_DIR", None)
            else:
                os.environ["OPENLIBR_AGENT_DIR"] = previousAdapter


if __name__ == "__main__":
    main()
