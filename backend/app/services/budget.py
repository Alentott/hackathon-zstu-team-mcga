from dataclasses import dataclass
from datetime import timezone
from hashlib import sha256


@dataclass
class Budget:
    max_tokens: int = 2800
    attempts: int = 0
    reserved: int = 0

    def reserve(self, serialized: str, input_cap: int, output_cap: int) -> bool:
        # Conservative UTF-8 byte estimate, not a provider token count.
        estimate = len(serialized.encode("utf-8"))
        total = self.reserved + estimate + output_cap
        if self.attempts >= 2 or estimate > input_cap or total > min(2800, self.max_tokens):
            return False
        self.reserved = total
        self.attempts += 1
        return True

    def settle(self, previous: int, usage: dict):
        if usage["usage_state"] == "known":
            self.reserved = previous + usage["input_total"] + usage["output_total"]


def reserve_daily(db, session_id, now, session_limit, global_limit) -> bool:
    """One SQLite write for both limits. Course deletion does not restore calls."""
    if min(session_limit, global_limit) < 1:
        return False
    day = now.astimezone(timezone.utc).date().isoformat()
    key = sha256(f"{day}:{session_id}".encode()).hexdigest()
    db.execute("DELETE FROM daily_calls WHERE day < ?", (day,))
    cursor = db.execute(
        """INSERT INTO daily_calls(day, session_hash, attempts)
           SELECT ?, ?, 1 WHERE (SELECT coalesce(sum(attempts),0) FROM daily_calls WHERE day=?) < ?
           ON CONFLICT(day, session_hash) DO UPDATE SET attempts=attempts+1 WHERE attempts < ?""",
        (day, key, day, global_limit, session_limit),
    )
    return cursor.rowcount == 1
