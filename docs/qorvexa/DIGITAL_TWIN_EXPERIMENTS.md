# Digital Twin experiments: scenario presets and Monte Carlo analysis

Owner: Member 6 · Status: implemented, tested on synthetic models only · Advisory, read-only.

Two new modules sit **on top of** the existing DES (`industrial/digital_twin/`); no existing twin file was changed.

| Module | Purpose |
|---|---|
| `presets.py` | Builders for brief scenarios A-E. Each returns a normal, hash-bound `Scenario`. |
| `monte_carlo.py` | `analyze(report)` and `compare_runs(baseline, scenario)` over stochastic replications. |

## Scenario presets

| ID | Builder | Change produced | Notes |
|---|---|---|---|
| A | `machine_downtime(model, machine, start_s, duration_s)` | `AddBreakdown` | Deterministic outage |
| B | `demand_increase(model, percent)` | `SetOrderQuantity` per order | Exact integer ceiling; dates untouched; range -90..1000 % |
| C | `maintenance_window(...)`, `maintenance_alternatives(..., starts_s)` | `AddPlannedDowntime` | One scenario per candidate start |
| D | `add_machine(model, new_id, like=, operations=)` | `AddMachine` | Clone copies calendar and failure model (assumption); planned downtime not copied |
| E | `processing_variability(model, op_id, spread_percent, kind)` | `SetProcessingTime` | Mean preserved (symmetric triangular, or exponential). Engine rounds sampled ticks up, adding ~0.5 tick bias |

Presets never mutate the baseline and never recommend anything.

## Monte Carlo summary

Per run: makespan P50/P90/P95 (nearest rank), `P(deadline)` with 95 % Wilson interval, expected downtime (total and per machine), expected unfinished pieces, per-order and any-order lateness probability.

Rules:
- **Censoring.** A replication that does not finish every order inside the horizon counts as a miss and sorts after all finished makespans. A percentile inside that tail is `None` (beyond horizon), never invented.
- **Deadline** = explicit `deadline_s`, else the latest order due date if every order has one, else no probability is reported.
- **Comparison** uses one deadline for both runs (explicit, else the baseline's), requires lineage, same seed and replication count, and reports a Newcombe interval on the difference. It treats samples as independent (conservative). The verdict text is descriptive only.
- Fewer than 30 replications adds a "wide interval" note. Intervals show sampling error only, not model error.

## Verification

`tests/test_twin_experiments.py` (21 tests): hand-computed makespans on a tandem line (baseline 1060 s; breakdown 1500 s; maintenance 1160 s; demand 13 pieces -> 1360 s), Wilson known values, manual nearest-rank percentiles, censoring, reproducibility, comparison guards.

## Known limits / open items
- Nothing here is calibrated to a real factory.
- Scenarios are single-change builders; combine by concatenating `changes` in a hand-built `Scenario`.
- Common-random-number pairing is not used.
- Not yet exposed via API/UI (`api/` needs Mohamed's approval).

## Observed reliability from telemetry (`observed.py`)

`analyze_reliability(snapshots, until)` turns an ordered history of `MachineStateSnapshot` (from `connectors/telemetry/machine_state.py`) into repair times, wall-clock times between failures, availability and coverage. `propose_failure_model(obs)` then returns a `FailureProposal`: exponential time-to-failure (observed mean) and a triangular repair time (min, median, max).

Rules (all tested):
- **UNKNOWN is never DOWN.** It is reported as unknown time and excluded from every statistic.
- A DOWN episode counts only if fully observed (known state before and after).
- A time-to-failure span that contains UNKNOWN time, planned MAINTENANCE or an incomplete episode is discarded (and counted), never guessed.
- The proposal is refused (`INSUFFICIENT_DATA`, `LOW_COVERAGE`) below 10 repairs, 10 time-to-failure samples or 80 % known coverage.
- The proposal is **never applied automatically**; it carries `requires_human_confirmation=True`, lists its assumptions, and is flagged `synthetic` when any input was synthetic.

Limits: the exponential/triangular shapes are heuristics, not fitted or goodness-of-fit-tested distributions. State codes follow the *proposed* `StateCode` convention (not yet agreed project-wide). Tested on constructed histories only.
