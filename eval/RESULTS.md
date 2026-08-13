# Evaluation results

Fill this in after running `eval/report.py`. Numbers below are placeholders —
replace them, and do not report a figure you have not measured.

## Alignment precision (PCF activity → O*NET task)

    labelled      __
    correct       __
    precision     __%
    95% interval  __% to __%

By confidence band:

    0.9+   n=__  precision=__%
    0.8+   n=__  precision=__%
    0.7+   n=__  precision=__%

**Read the bands before defending the threshold.** If precision at 0.7 is close
to precision at 0.9, the accept threshold in `config/scoring.yml` is too
conservative and is discarding good links. If it falls sharply, raise it.

## Extraction precision

    labelled      __
    correct       __
    precision     __%

## Recall spot-check

Precision without recall is misleading — a system that links almost nothing
scores perfectly and is useless. Take 10 PCF activities, manually list the
O*NET tasks that *should* align, and record how many were found.

    activities checked   10
    expected links       __
    found                __
    recall               __%

## Ablation: how much does the LLM contribute?

Run `python scripts/build_alignment.py --no-llm` against a clean graph and
compare. If precision barely moves, the verification call is not earning its
cost and the band should be narrowed.

    with verification     __ links, __% precision
    structural only       __ links, __% precision

## What is deliberately not measured

`ai_exposure`, `automation_potential`, `cascade_severity`, `centrality` and
`reskilling_pressure` are **not** validated against ground truth, because none
exists. No authoritative source states a role's AI exposure, and no expert
would defend a number to two decimals.

What is validated instead:

- **Reproducibility** — same inputs, same score, every time. No LLM in the
  query path. Covered by `tests/test_scoring.py`.
- **Decomposability** — every score stores its inputs; `graph/explain.py`
  returns the formula, the values, and the contributing nodes.
- **Directional sensitivity** — perturbing one input moves the score in the
  expected direction. Covered by the scoring tests.
- **Face validity** — sanity-check the rankings. A user support role ranking as
  more AI-exposed than a research scientist is plausible; the reverse would
  indicate a formula bug.

Stating this openly is stronger than a fabricated accuracy figure, and it is
the answer that survives a follow-up question.
