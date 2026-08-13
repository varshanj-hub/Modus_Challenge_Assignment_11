# Scoring

Every number the application shows is computed by a pure function over graph
structure. No LLM runs at query time. Each score persists the inputs that
produced it, so an explanation is retrieved rather than regenerated.

Weights live in `config/scoring.yml`. Nothing below is hardcoded.

---

## 1. Automation potential of an activity

The one genuinely judgement-based input in the system, so it is built as a
blend of a structural signal and a language signal, and both components are
stored separately.

### 1a. Structural prior

Derived from the O*NET skill profile of the roles that perform the activity.
Two skill groups, both using O*NET importance ratings (scale `IM`, 1–5):

**Enduring-human skills** — the literature on automation exposure consistently
finds these resistant (Frey & Osborne's perception/manipulation, creative and
social-intelligence bottlenecks; Brynjolfsson & Mitchell's SML rubric):

    Social Perceptiveness, Negotiation, Persuasion, Service Orientation,
    Complex Problem Solving, Judgment and Decision Making, Systems Evaluation

**Routine-cognitive skills** — associated with higher exposure:

    Reading Comprehension, Active Listening, Writing, Mathematics,
    Monitoring, Quality Control Analysis, Operations Monitoring

For an activity `a` performed by roles `R(a)`:

    enduring(a)  = mean over r in R(a) of mean IM of enduring skills of r
    routine(a)   = mean over r in R(a) of mean IM of routine skills of r

    prior(a) = clamp01( 0.5 + (routine(a) - enduring(a)) / (2 * IM_RANGE) )

`IM_RANGE` is 4.0 (the O*NET importance scale runs 1–5).

A prior of 0.5 means the two groups balance. Higher means the work leans
routine-cognitive.

### 1b. Language signal

The LLM classifies the activity text into `low` / `medium` / `high`, mapped to
0.2 / 0.5 / 0.8. It sees only the activity name and description — never the
prior — so the two signals stay independent.

### 1c. Blend

    automation_potential(a) = w_prior * prior(a) + w_llm * llm_signal(a)

Default weights: `w_prior = 0.45`, `w_llm = 0.55`.

Where an activity has no linked role, the prior is undefined and the LLM signal
is used alone with `confidence = 0.5`. That case is flagged in `inputs`.

**Stated honestly:** this is not validated against ground truth, because no
authoritative source states an activity's automation potential. What is
validated is that it is reproducible and decomposable — a user can see both
components and disagree with either.

---

## 2. AI exposure of a role

    ai_exposure(r) = Σ_a ( automation_potential(a) × importance(a, r) )
                     ─────────────────────────────────────────────────
                              Σ_a importance(a, r)

over activities `a` performed by role `r`. `importance(a, r)` is the O*NET task
importance rating where available (real licensed data), defaulting to 1.0 for
activities linked through alignment rather than natively.

Importance-weighted rather than a plain mean, so a role'score work counts more
than a peripheral task.

---

## 3. Centrality of a role

    centrality(r) = distinct_processes(r) / max_distinct_processes

Normalised across all roles in the graph. Answers "which roles touch the most
of the enterprise", and feeds cascade severity.

---

## 4. Cascade severity of an activity

How much disruption automating this activity would propagate.

    severity(a) = Σ_{n in downstream(a)} decay^(depth(n) - 1) × weight(type(n))

`downstream(a)` is the set reached by traversal from `a` through
`performs` and `requires` edges, depth-capped at 4.

    decay = 0.6          impact three hops out is not impact one hop out
    weight(role)  = 1.0
    weight(skill) = 0.6
    weight(process) = 0.8

Normalised to 0–1 across all activities. The decay factor is a modelling
choice, not a measurement — it is in config precisely so it can be argued with.

---

## 5. Reskilling pressure on a role

    reskilling(r) = ( declining_share(r) + emerging_share(r) ) / 2

where `declining_share` is the proportion of a role's current skills classified
`declining` or `changing`, and `emerging_share` is the count of `future_skill`
nodes linked to that role, normalised across roles.

Answers "which roles require the greatest reskilling" from the graph rather
than from an opinion.

---

## Explanation contract

Every score row stores:

| Field | Purpose |
|---|---|
| `value` | the number shown |
| `inputs` | every term that fed the formula, named |
| `formula` | the expression as written above |

`graph/explain.py` returns all three plus the linked evidence sources. That is
the entire "why does the system believe this?" path — no generation involved.

---

## What is NOT scored

Anything requiring judgement the graph cannot support. Business value in
currency, implementation cost, and time-to-value are deliberately absent: the
data does not support them, and inventing them would undermine the scores that
are defensible.
