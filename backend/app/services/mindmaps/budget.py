"""Mind map budget. Defaults to the existing per-request cap; expansion is opt-in."""
from dataclasses import dataclass

STAGE_LIMITS = {
    "map_outline": (1800, 1000),
    "map_read": (1800, 1000),
    "map_merge": (1800, 1000),
    "map_check": (1800, 1000),
    "map_fix": (1800, 1000),
}
EXTENDED_LIMITS = {
    "map_outline": (6000, 1000),
    "map_read": (12000, 1800),
    "map_merge": (16000, 2400),
    "map_check": (10000, 1200),
    "map_fix": (8000, 1200),
}
JOB_CALL_CAP = 12
JOB_INPUT_CAP = 90000
JOB_OUTPUT_CAP = 16000


@dataclass
class MapBudget:
    max_tokens: int = 2800
    extended: bool = False
    attempts: int = 0
    reserved: int = 0
    input_bytes: int = 0
    output_tokens: int = 0

    def limits(self, stage: str) -> tuple[int, int]:
        table = EXTENDED_LIMITS if self.extended else STAGE_LIMITS
        input_cap, output_cap = table.get(stage, (1800, 1000))
        if not self.extended:
            input_cap = min(input_cap, max(128, self.max_tokens - 128))
            output_cap = min(output_cap, max(128, self.max_tokens - 128))
        return input_cap, output_cap

    def reserve(self, serialized: str, stage: str) -> tuple[bool, int, int]:
        input_cap, output_cap = self.limits(stage)
        estimate = len(serialized.encode("utf-8"))
        if self.attempts >= JOB_CALL_CAP or estimate > input_cap:
            return False, input_cap, output_cap
        if self.extended:
            if self.input_bytes + estimate > JOB_INPUT_CAP or self.output_tokens + output_cap > JOB_OUTPUT_CAP:
                return False, input_cap, output_cap
        elif estimate + output_cap > min(2800, self.max_tokens):
            return False, input_cap, output_cap
        self.reserved += estimate + output_cap
        self.attempts += 1
        self.input_bytes += estimate
        self.output_tokens += output_cap
        return True, input_cap, output_cap
