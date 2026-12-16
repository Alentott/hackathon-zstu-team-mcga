"""Check local exit branches, not answer correctness or provider benchmarks."""
import json
import sys
from collections import Counter


def score(rows):
    if [r["case"] for r in rows] != [f"{i:02d}" for i in range(1, 21)]:
        raise ValueError("Incomplete regression run")
    issues = []
    for row in rows:
        n = int(row["case"])
        expected = ("quoted" if n <= 6 else "derived" if n <= 12 else
                    "insufficient" if n <= 16 else "conflict")
        if (not row["resolved"] or row["calls"] != 0 or row["status"] != expected
                or (n <= 12 and not (row["claims"] and row["evidence_ids"]))
                or (n > 12 and row["claims"])
                or (n > 16 and sorted(row["pages"]) != [["slides", 3], ["slides", 4]])):
            issues.append(row["case"])
    print("Local exits:", dict(Counter(row["status"] for row in rows)))
    print("Exit/citation mismatches:", issues, "· correctness requires human review.")
    return bool(issues)


if __name__ == "__main__":
    sys.exit(score([json.loads(line) for line in sys.stdin]))
