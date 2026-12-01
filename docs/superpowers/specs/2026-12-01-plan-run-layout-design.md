# The plan is answered against the layout the run ends in

Date: 2026-12-01. Status: proposed, awaiting the operator's approval. Card `/tasks/1047`.

> **In one line.** `main` computes the served layout twice, from two different states, and the plan is
> answered against the wrong one, so the run that gives a repository its second branch loses the site
> of the branch it already had.

## The defect

`main` (2691) calls:

```python
decisions = collect_plan(
    repos, settings.refs, state, full, retry_failed, layout_of(state, settings.refs)
)
```

`layout_of` answers **which branches have a site right now**. `execute` (2531) then publishes with
`planned_layout(state, refs, decisions, site_root)`, which answers **which branches have a site once
this run is done** — the today layout plus every branch the plan is about to build.

`decide` uses the layout it is handed for one thing: the `lost` check, through
`published_missing(repo, ref, layout)`. That function looks at the site path the layout implies for
the pair. So on the run that adds a second branch:

| | today | the run's end |
|---|---|---|
| `handbook` | `main` | `main`, `develop` |
| `main` is looked for at | `handbook/index.html` | `handbook/main/index.html` |
| where the run publishes | `handbook/main/` — `_publish` follows the end shape | |

`main` is found at the one-branch path, so `lost` is false, so it is skipped — and `prune_sites`,
which correctly uses the end shape, moves the whole tree aside to make room. `develop` is published,
`main` is not, and `main`'s state still says `ok` with the same sha. The next run reads the same
state, the same head, and the layout now genuinely has two branches, so `main` is rebuilt then. The
site is missing for a minute and the landing page links a 403 for that minute.

Confirmed against the committed file:

```text
layout_of (what the run does today) {'handbook': ['main']}
    skip handbook/main
    build handbook/develop s2
planned_layout (shape the run ends in) {'handbook': ['main', 'develop']}
    build handbook/main s1
    build handbook/develop s2
```

## Approaches

**A — probe once, classify against the planned layout, repeat until the layout settles.** *(chosen)*
The head a pair is asked for does not depend on the layout, so the conditional check is done once and
the layout is refreshed from the decisions already in hand. A branch the new plan adds can only make
more pairs read as lost, never fewer, so the loop is monotone and ends within the branch count.

**B — check both shapes in `published_missing`, and let the pair heal next run.** A two-line change.
It leaves the site answering 403 for up to a minute, and the card's own verification is "the run that
adds a branch builds both". Rejected on the verification, not on the size.

**C — record the path on the plan and use `planned_layout` alone.** The plan is what *decides* the end
shape, so it cannot be an input to it: the state would have to be read twice from two sources of
truth. This is the fixed point A computes, spelled as one iteration with no proof it converged.

## The design

`collect_plan` gains no parameters. A new function carries the loop:

```python
def plan_run(repos, refs, state, full, retry_failed, site_root):
    """The plan, answered against the layout the run ends in.

    Every head is asked for exactly once ... A branch this plan adds can only turn
    a pair that looked present into one that looks lost, never the reverse, so the
    loop is monotone and ends within one pass per branch.
    """
    heads = {(repo, ref): decide(...) without the layout}   # no I/O a second time
    layout = layout_of(state, refs, site_root)
    for _ in range(len(refs) + 1):
        decisions = [classify(head, layout) for head in heads]
        planned = planned_layout(state, refs, decisions, site_root)
        if planned == layout:
            return decisions
        layout = planned
    return decisions  # monotone: unreachable unless refs is empty
```

To keep the head probe single, `decide` splits in two along the seam it already has: the head check
and the classification. `decide` keeps its signature and stays the whole answer for a caller with a
layout in hand; the two halves are `probe_head` (the conditional check, returning the fetched state)
and `classify` (the pure decision from that state and a layout). `collect_plan` keeps its signature
and calls `classify` — every caller that passes a layout behaves exactly as today.

`main` calls `plan_run` instead of `collect_plan`. Nothing else changes: `execute` still computes
`planned_layout` itself, from the same decisions and the same state, so it publishes the same shape
the plan was answered against.

## What this does not change

- No state field, no schedule, no environment variable. The state on the cluster is untouched by the
  deploy.
- `write_index` keeps `layout_of`: it renders the served tree, and the tree a run is *about* to have
  is not something to link yet.
- The failure counter: a pair skipped by the wrong layout is rebuilt one run later today, so this is
  not what kept any repository from recovering.

## How it is proven

Two tests, and the first is the card:

1. **The run that adds a branch builds both.** A state recording `main` at the one-branch path, a
   plan that builds both, against a served tree — assert `main` and `develop` both answer, and the
   root index is gone. This fails on the tree today.
2. **A steady state is not re-probed.** Two runs of the same plan ask GitHub for the same heads: the
   loop must not turn one conditional request into two. A fake `head_sha` that counts its calls.

`python3 hack/tests/test_docs_builder.py` and `python3 -m pytest -q hack/tests` are the gate, with
`hack/check-charts.sh` for the chart the script ships in.
