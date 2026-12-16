from collections import deque

from app.providers.base import ModelResult, ModelTask, Unavailable


class FakeGateway:
    """Scripted in-memory outcomes. Accepted by the router only in test mode."""

    def __init__(self, responses):
        self.responses = deque(responses)
        self.tasks: list[ModelTask] = []

    def generate(self, task: ModelTask) -> ModelResult:
        self.tasks.append(task)
        if not self.responses:
            raise Unavailable("No scripted response")
        response = self.responses.popleft()
        if isinstance(response, Exception):
            raise response
        return response(task) if callable(response) else response
