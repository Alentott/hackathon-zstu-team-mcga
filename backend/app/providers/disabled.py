from app.providers.base import ModelResult, ModelTask, Unavailable


class DisabledGateway:
    available = False

    def generate(self, task: ModelTask) -> ModelResult:
        raise Unavailable("当前未启用远程生成")
