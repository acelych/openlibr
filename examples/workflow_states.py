"""Application-level WorkflowRunner example driven by the real task channel.

Run from the project root with ``python -m examples.workflow_states``.

The business controller is a small stand-in for the knowledge controller: it
keeps a state/task queue and implements the same ``task``/``submit`` contract
used by WorkflowChannel. ``WorkflowRunner`` opens a real WorkflowChannel for
each business state. The Agent stand-in reads ``context.environment()`` and
uses the same ``taskGet``/``taskSet`` client as ``openlibr task --get`` and
``openlibr task --set``, so every submission carries the bound taskId and no
call reaches ``controller.task()``/``finishTask()`` around the channel.

The factory still calls the real ``createWorkflowAgent`` entry with the dummy
harness; one Agent handles every task inside its state and advancing the state
creates a fresh Agent. The first answer is deliberately rejected, so the
example also shows a retry that keeps the same task bound.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from openlibr import Config
from openlibr.agent import (
    AgentConfig,
    AgentConfigBuilder,
    EnvironmentPolicy,
)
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
        self.derivedVisible = False
        self.answer = None
        self.request = None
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


class _ChannelAgent:
    """Minimal Agent whose model loop is replaced by the real task channel."""

    def __init__(self, agent, *, rejectFirst: bool) -> None:
        self._agent = agent
        self._rejectFirst = rejectFirst
        self.processed: list[str] = []

    def newContext(self):
        return self._agent.newContext()

    def run(self, context, message):
        environment = context.environment()
        result = self._agent.run(context, message)
        if result.status != "succeeded":
            return result
        task = taskGet(environment)
        if self._rejectFirst:
            self._reject(environment, task)
        while not isinstance(task, SubmissionResult):
            self.processed.append(task.action)
            receipt = taskSet(environment, {"action": task.action})
            print(f"  {task.taskId} {task.action}: {receipt.text}")
            task = taskGet(environment)
        if not (task.stateComplete and not task.finished):
            raise AssertionError("the state did not finish cleanly")
        return result

    def _reject(self, environment, task) -> None:
        if isinstance(task, SubmissionResult):
            return
        try:
            taskSet(environment, {"action": "deliberately-wrong"})
        except WorkflowClientError as error:
            print(f"  rejected (expected): {error}")
        else:
            raise AssertionError("the channel accepted an invalid submission")


class _AgentFactory:
    """Create one real Agent at each business state boundary."""

    def __init__(
        self, config: Config, work: Path, controller: _ChannelController,
        directory: Path, implementations: dict[str, type],
    ):
        self._config = config
        self._work = work
        self._controller = controller
        self._directory = directory
        self._implementations = implementations
        self.created = []
        self._first = True

    def __call__(self) -> _ChannelAgent:
        agent = createWorkflowAgent(
            self._config, self._work,
            agentDirectory=self._directory,
            implementations=self._implementations,
        )
        wrapped = _ChannelAgent(agent, rejectFirst=self._first)
        self._first = False
        self.created.append(wrapped)
        print(f"create Agent for: {self._controller.activity}")
        return wrapped


class WorkflowStatesExample:
    """Own the temporary Config and business-state demonstration."""

    def __init__(self, root: Path) -> None:
        self._root = root
        work = root / "work"
        work.mkdir()
        self._work = work
        directory = AgentConfig.adapterDirectory(root / "agent")
        implementations = {DummyHarness.name: DummyHarness}
        self._directory = directory
        self._implementations = implementations
        builder = AgentConfigBuilder()
        builder.paths.workspace(work)
        builder.paths.adapter(directory)
        builder.exec.policy(EnvironmentPolicy(mode="sandbox", inherit_home=False))
        builder.harness(DummyHarness)
        builder.build().saveTo(directory, expectedRevision=None)
        self._config = Config.load(
            root / "config.json", implementations=implementations,
        )
        self._config.update({
            "harness": DummyHarness.name,
            "model": "dummy-model",
            "paths": {
                "library": str(root / "library"),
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
            self._config, self._work, controller,
            self._directory, self._implementations,
        )
        result = WorkflowRunner(
            controller, workDirectory=self._work,
        ).run(factory)

        print(f"result: status={result.status} counts={result.counts}")
        print(f"created Agents: {len(factory.created)}")
        for agent in factory.created:
            print(f"  handled tasks: {agent.processed}")


def main() -> None:
    with TemporaryDirectory(prefix="openlibr-workflow-states-") as root:
        WorkflowStatesExample(Path(root)).run()


if __name__ == "__main__":
    main()
