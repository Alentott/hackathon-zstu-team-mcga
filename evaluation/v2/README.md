# evaluation/v2 — V2 frozen baseline (task T00)

Collect and judge are deliberately separate programs. `run.py` drives the real
app and writes facts; `score.py` judges those facts. Neither may grade itself,
which is why the production ranking logic never appears in the scorer.

## Quick start

```sh
# real chapter (path is passed explicitly; nothing is auto-uploaded anywhere)
backend/.venv/bin/python evaluation/v2/run.py \
  --pdf "$HOME/Downloads/Hello算法-第5章-栈与队列-v1.3.0.pdf" \
  --out /tmp/v2-legacy.jsonl

# judge strictly: 0 clean, 1 failures, 2 real suite never ran
backend/.venv/bin/python evaluation/v2/score.py /tmp/v2-legacy.jsonl
```

Record without judging (baseline mode, always exits 0 unless unparseable):

```sh
backend/.venv/bin/python evaluation/v2/score.py /tmp/v2-legacy.jsonl --collect-only
```

Self-authored subjects that prove the mechanism migrates — **not** accuracy
evidence (see the caveat below):

```sh
backend/.venv/bin/python evaluation/v2/run.py --corpus physics   --out /tmp/v2-phys.jsonl
backend/.venv/bin/python evaluation/v2/score.py /tmp/v2-phys.jsonl --corpus physics
backend/.venv/bin/python evaluation/v2/run.py --corpus economics --out /tmp/v2-econ.jsonl
backend/.venv/bin/python evaluation/v2/score.py /tmp/v2-econ.jsonl --corpus economics
```

The unit tests that gate the scorer itself:

```sh
backend/.venv/bin/python -m pytest tests/test_v2_baseline.py -q
```

## Layout

| File | Role |
|---|---|
| `run.py` | collector: drives TestClient, writes one JSONL row per probe |
| `score.py` | strict scorer: judges rows, exit 0/1/2 |
| `cases.csv` | the 9 real questions, **byte-identical to the dev package** — T13 reads it too |
| `expectations.json` | machine-checkable criteria mirroring cases.csv's prose columns |
| `corpus.py` | two self-authored subjects (physics, economics) + their specs |

## Probes and phases

- `keyword` K01–K06 — first hit contains the term; every checked quote reproduces
  byte-for-byte from the extracted page text.
- `ask_unlinked` / `ask_linked` H01–H09 — the same 9 questions run before any
  concept is linked and again after two definitions are confirmed, so the effect
  of linking is measurable rather than assumed.
- `learning` L01–L02 — wrong answer → read the original page → variant → correct
  → `retested`.
- `UPLOAD`, `USAGE` — page/dedup counts, and the total external call count.

Row fields: `case_id, phase, status, route_reason, pages, offset_ok, coverage,
calls, elapsed_ms, reason, quotes` plus provenance (`extractor, index_version,
policy_version, retrieval_engine, python, pdf_sha256, pdf_pages`).

## Scorer exit codes

| Code | Meaning |
|---|---|
| `0` | every expected probe ran and every check passed |
| `1` | at least one probe failed, errored, or was missing |
| `2` | the real suite never ran (no PDF) — **never reported as green** |

`2` is kept distinct from `1` on purpose: "no PDF" is neither a pass nor a code
regression, and must not be allowed to look like either.

## What the scorer refuses to accept

The three sabotages T00 must catch, all covered by `test_v2_baseline.py`:

1. **One-sided compare** — H02 requires pages 2 *and* 7 independently supported.
   Returning only the 栈 side fails.
2. **Header as definition** — a running header that contains the term (`第 5 章
   栈与队列`) is not the definition body. `page_terms` rejects it.
3. **Wrong offset** — `quote != text[start:end]` fails via `offset_ok`.

Also rejected: any external call in an offline run, a refusal that returns
evidence pages, and a missing probe.

## Offline guarantee

Offline is structural, not a promise. `app_mode="test"` forces an empty API key
and `generation_enabled=False` inside `Settings.__post_init__`. On top of that
`--block-network` (default) installs an `httpx.MockTransport` tripwire that
raises `NetworkBlocked` — deliberately **not** an `httpx.HTTPError`, because
`platform.py` swallows those and would turn real egress into a quiet "model
unavailable". Every row still records its measured `calls`, so a leak is visible
rather than assumed away.

## Caveat on the synthetic corpora

`corpus.py` exists to prove nothing is keyed to Hello-algo chapter 5, its page
numbers, or its question wording. It is **not** evidence of accuracy on real
teaching material — that claim needs a real chapter the team is licensed to use.
Do not cite a synthetic 6/6 as a general accuracy number. Each corpus carries a
`sha256` fingerprint so a frozen retained set can't be swapped silently.

Both corpora contain a built-in trap that the current legacy engine already
fails (recorded in `baseline-legacy.md`):

- **physics** — asks about 瞬时速度, which the corpus explicitly never defines.
  The legacy engine returns page 4's note literally saying "本语料不作定义"
  yet marks it `quoted`.
- **economics** — asks for the 需求 definition; the legacy engine returns only
  the running header `第 2 章 需求理论`.

## Relationship to the dev package

`cases.csv` is copied verbatim (BOM included) and `expectations.json` is derived
from its `支持条件` / `禁止计为通过` prose columns. If you change the CSV, update
the JSON to match; `test_cases_csv_is_untouched_and_matches_expectations`
asserts the two stay in sync.

The old `evaluation/run.py` + `score.py` (20-question sample-course regression)
are left untouched. This directory is additive.
