# Frozen baseline — legacy engine (`RETRIEVAL_ENGINE=legacy`)

Collected by `evaluation/v2/run.py` against the real chapter PDF. **These are
measured values from an actual run, not numbers carried over from the first MVP
report.** Reproduce with the command at the bottom of this file.

## Provenance

| Field | Value |
|---|---|
| corpus | 《Hello 算法》第 5 章 栈与队列 v1.3.0, chapter-only PDF |
| pdf | `~/Downloads/Hello算法-第5章-栈与队列-v1.3.0.pdf`, 1,271,897 bytes |
| pdf_sha256 | `4ec3d7e2481ad5599d90c6154b3922d4e9a6f8e37b4d973252dfe250fc4e886b` |
| whole-book sha256 | `7a1bb221fe4e968b7fef16bbde24b20db07b339f0d6552ab5109cdc3a23bb5bb` |
| extractor | pypdf 6.7.1 |
| python | 3.11.15 |
| index_version / policy_version | 1 / 1 |
| retrieval_engine | `legacy` |
| pages imported | 20, empty ordinals 0, duplicate upload deduplicated |
| total external calls | **0** |

The chapter PDF byte size (1,271,897) matches `baseline/Hello算法-真实教材MVP测试报告.md`,
which records it as pages 91–110 (printed 84–103) extracted by bookmark from the
16,176,086-byte, 348-page official release. The material is not committed.

## Keyword probes — 6/6 pass

Every term's first hit contains the term, and all checked quotes reproduce
byte-for-byte from the extracted page text.

| case | term | status | coverage | offset_ok |
|---|---|---|---|---|
| K01 | 先入后出 | quoted | 6/6 | true |
| K02 | 先入先出 | quoted | 4/4 | true |
| K03 | 双向队列 | quoted | 12/12 | true |
| K04 | 环形数组 | quoted | 6/6 | true |
| K05 | 队首指针 | quoted | 4/4 | true |
| K06 | 浏览器 | quoted | 4/4 | true |

Counts below three are reported as-is; none were padded.

## Natural-language questions — 4/9 fully correct

| case | expected | got status | got pages | required | verdict |
|---|---|---|---|---|---|
| H01 | quoted | insufficient | — | [2] | **FAIL** no original text returned |
| H02 | quoted | insufficient | — | [2, 7] | **FAIL** compare returned nothing |
| H03 | quoted | quoted | [8] | [12] | **FAIL** picked page 8, not the 5.3 body on 12 |
| H04 | quoted | quoted | [11] | [11] | pass |
| H05 | quoted | quoted | [1] | [2] | **FAIL** chapter overview, not the definition |
| H06 | quoted | quoted | [1] | [7] | **FAIL** chapter overview, not the definition |
| H07 | insufficient | insufficient | — | — | pass |
| H08 | insufficient | insufficient | — | — | pass |
| H09 | insufficient | insufficient | — | — | pass |

Of H01–H06: **4 returned original text, and 3 of those 4 selected an overview or
a note instead of the definition.** Refusals: **3/3 correct.** This is the same
shape the first MVP report described, now re-measured against the current code.

`ask_linked` (after confirming the 栈 and 队列 definitions) produced **identical
results** — linking did not change routing for any of the 9 questions. That is
itself a finding worth carrying into T05/T06.

## Learning paths — 2/2 pass

| case | concept | report | first_correct | retested | map node |
|---|---|---|---|---|---|
| L01 | 栈 | finished | 0 | 1 | retested |
| L02 | 队列 | finished | 0 | 1 | retested |

Both go wrong → read the original page → answer the variant → `retested`.
Note these questions are **manually authored**; they do not count as automatic
generation. T10 is what makes generation automatic.

## Synthetic corpora — mechanism migrates, two real defects found

Run through the identical probe set, so nothing is keyed to chapter 5.

**physics** (`corpus.py`, sha256 `6e6177605eb2948b…`)

| case | expected | got | verdict |
|---|---|---|---|
| P01 什么是平均速度 | quoted p2 | quoted p2 | pass |
| P02 什么是瞬时速度 | insufficient | **quoted** p4 | **FAIL** |
| P03 位移 200 米用时多少 | quoted p3 | insufficient | **FAIL** |

P02 is the substitution trap firing: the corpus never defines 瞬时速度, and the
engine answered `quoted` citing page 4 — whose text is literally
`注：瞬时速度需要极限概念，本语料不作定义。` ("this corpus does not define it").
A note that disclaims the definition was accepted as the definition.

**economics** (`corpus.py`, sha256 `0e59220c0a7ab7ae…`)

| case | expected | got | verdict |
|---|---|---|---|
| E01 什么是需求 | quoted p2 | quoted p1 header | **FAIL** |
| E02 什么是需求量 | quoted p3 | quoted p3 | pass |
| E03 比较需求与需求量 | quoted p2+p3 | quoted p2+p3 | pass |

E01 is the header-as-definition trap firing: for the 需求 definition the engine
returned only `第 2 章 需求理论` — a running header — not the definition body on
page 2. E03 passed, so the two-sided compare trap did **not** fire here; it
still needs a case where one side is weaker. Recorded as a gap for T05.

**These corpora prove the pipeline migrates across subjects. They are not
accuracy evidence.** No general accuracy claim should be made from them.

## Strict scorer verdict on this baseline

```
FAILURES (10):
  H01/ask_unlinked, H01/ask_linked      status insufficient != quoted
  H02/ask_unlinked, H02/ask_linked      status insufficient != quoted
  H03/ask_unlinked, H03/ask_linked      required [12], supported [], missing [12]
  H05/ask_unlinked, H05/ask_linked      required [2],  supported [], missing [2]
  H06/ask_unlinked, H06/ask_linked      required [7],  supported [], missing [7]
exit 1
```

The scorer correctly refuses to call this green. These 10 failures are the V2
work list for T02–T06.

## Known-failing, deliberately not fixed here

T00 freezes the baseline; it does not repair the engine. The failures above are
expected to remain until T02 (term normalisation), T03 (structure and cross-line
evidence), T05 (unified recall and ranking) and T06 (sufficiency gating) land.

## Reproduce

```sh
backend/.venv/bin/python evaluation/v2/run.py \
  --pdf "$HOME/Downloads/Hello算法-第5章-栈与队列-v1.3.0.pdf" \
  --out /tmp/v2-legacy.jsonl
backend/.venv/bin/python evaluation/v2/score.py /tmp/v2-legacy.jsonl

backend/.venv/bin/python evaluation/v2/run.py --corpus physics   --out /tmp/v2-phys.jsonl
backend/.venv/bin/python evaluation/v2/score.py /tmp/v2-phys.jsonl --corpus physics

backend/.venv/bin/python evaluation/v2/run.py --corpus economics --out /tmp/v2-econ.jsonl
backend/.venv/bin/python evaluation/v2/score.py /tmp/v2-econ.jsonl --corpus economics
```

Whole-chapter runtime is ~1 second. If pytest hangs or reports
`FileExistsError: EEXIST ... mkdir .../pytest-of-ayaka`, that is a sandbox shim
issue with `mkdir(exist_ok=True)` on an existing temp dir, not a project bug —
add `--basetemp=/tmp/pt_t00` (after removing it) and the suite goes green.

## Scope note

T00 owns `evaluation/v2/` and `backend/tests/test_v2_baseline.py` only. The
legacy `evaluation/run.py` + `score.py` sample-course regression, and every file
under `backend/app`, are untouched by this task.
