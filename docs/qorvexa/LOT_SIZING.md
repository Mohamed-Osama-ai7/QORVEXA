# Lot sizing: Phase 3 production-planning vertical slice

Package `backend/src/qorvexa/industrial/lot_sizing/`; tests `backend/tests/test_lot_sizing.py`; benchmark
`backend/benchmarks/lot_sizing/` (`bench_lot_sizing.py`, `results/lot_sizing.json`).
Status labels used below: IMPLEMENTED, TESTED, INDEPENDENTLY VERIFIED, BENCHMARKED, INTEGRATED, PENDING.

## 1. Requirements: confirmed, assumed, missing
`PRODUCTION_PLANNING.md` documents only the existing **single-period continuous LP** (products, resource capacities,
margins/costs, demand bounds) in `industrial/production_planning/`. That package is unchanged. Everything below is
**not** confirmed by any factory data in this repository; it comes from the mission brief and is modelled as a
general capacitated lot-sizing problem with **SYNTHETIC** data only.

| Topic | Status | Modelled as |
|---|---|---|
| Products, demand per period, machines, machine-time capacity | confirmed by the existing LP slice (single period) | multi-period, per-period demand and capacity |
| Multi-period inventory balance, backlog with a cost, initial inventory | assumption | `I[p,t]`, `B[p,t]`, balance equalities |
| Several machines per product (routes) with different time and cost | assumption | route = (product, machine) |
| Setup cost and setup time (changeover per product per period) | assumption | binary `y`, big-M linking |
| Time-of-use energy tariff, energy per unit | assumption | energy cost folded into the unit cost |
| Maintenance windows | assumption | capacity multiplied by an available fraction |
| Labor-hours limit, storage limit | assumption | one extra `<=` row per period |
| Demand uncertainty | assumption | finite scenarios with probabilities |
| Sequence-dependent changeovers, lot-size minimums, shelf life, material (BOM) availability, shifts, real tariffs and costs, real demand distributions | **missing / not modelled** | PENDING; no data and not in scope of this slice |

Nothing here has been validated against a real factory.

## 2. Model (all data exact rationals; floats refused)
Indices: periods t = 1..T, products p, machines m, route r = (p, m).
```
min  sum_(r,t) c[r,t] x[r,t] + sum_(r,t) K[r] y[r,t] + sum_s pi_s sum_(p,t) (h[p] I[s,p,t] + b[p] B[s,p,t])
s.t. sum_m x[p,m,t] + I[s,p,t-1] - B[s,p,t-1] - I[s,p,t] + B[s,p,t] = d[s,p,t]      balance (I[.,0]=I0, B[.,0]=0)
     sum_p (a[p,m] x[p,m,t] + st[p,m] y[p,m,t]) <= cap_eff[m,t]                      machine time after maintenance
     x[r,t] - M[r,t] y[r,t] <= 0   (divided by 10^k, see below)                      setup linking
     sum_p v[p] I[p,t] <= S[t] (deterministic only);  sum_r l[r] x[r,t] <= L[t]      storage, labor
     B[s,p,T] = 0 unless end backlog is allowed;  x,I,B >= 0;  y binary
```
`c[r,t]` = unit cost + energy per unit x tariff[t]. `y` exists only for routes with a setup cost or time; with none the model
is a pure LP. With scenarios the problem is the **two-stage deterministic equivalent**: production and setups are first
stage (shared), inventory and backlog are recourse per scenario, weighted by probability.

**Big-M.** `M[r,t] = min((cap_eff - setup_time)/a, D[p])` rounded up to 1e-6, `D[p]` the largest total demand over the
horizon (all scenarios). Validity: if net inventory at the horizon end is positive, reduce the latest positive production
by `min(x, N[T])`; every later net inventory stays `>= N[T]`, costs do not rise and capacity, labor and storage stay
satisfied, so some optimal plan has total production `<= D - I0` and hence every `x[r,t] <= D[p]`. (With several
scenarios the reduction uses the smallest end inventory over scenarios.) A tighter "remaining demand" bound is **not** valid
with backlog carried in, and is not used.

**Conditioning (a bug found by the benchmark).** HiGHS reported OPTIMAL but the fabric's exact verifier refused the
incumbent: with `M ~ 100`, a setup variable off by the integrality tolerance (1.2e-8) violated `x - M y <= 0` by about
1e-6, the verifier's own row tolerance. Two fixes, neither touching the verifier: (1) each linking row is divided by the
smallest power of ten at or above M (same constraint, violation scales with `M/10^k <= 1`); (2) a new typed, backward
compatible solver option `mip_feasibility_tolerance` (default 1e-6 = HiGHS default) is passed to HiGHS, and the planning
orchestrator requests 1e-9 for it and for the primal tolerance. Row residuals fell from ~1e-6 to ~1e-11.

## 3. Three separate decisions
| Decision | Module | Output |
|---|---|---|
| Problem formulation | `model.py` (validated exact input), `formulation.py` (IR compiler, strict ingress re-parse, variable meaning map) | model JSON + provenance |
| Method selection | `methods.py` | LP, MILP or two-stage stochastic DE; reasons, assumptions, rejected methods; refusal if it cannot represent the model or exceeds the monolithic size limit (needs decomposition, not implemented) |
| Engine selection | `solver_fabric.adaptive_selector` (Phase 2) | compatible engines in evidence order; explicit engines never replaced; CP-SAT is rejected here because the variables are continuous |
An LP is never requested for a model with setups (refused, not relaxed); the deterministic method on scenario data is used
only on explicit request and is labelled as ignoring the uncertainty.

## 4. Independent verification (`verify.py`)
The fabric already verifies each engine's answer against the compiled model. This module re-checks against the **domain data**,
in exact arithmetic, never using IR variables, solver duals or big-M. From the plan (production, setups) alone it recomputes
net inventory `N[p,t]`, takes `I = max(N,0)`, `B = max(-N,0)` (cheapest split for non-negative costs), and checks machine time
with setup times, setup linking, labor, storage and end backlog; it recomputes the cost breakdown (production, energy, setup,
holding, backlog; expected cost over scenarios) and requires it to match the solver objective to 1e-6 relative. A plan is
`VERIFIED_PLAN` only if all hold; tampered plans (missing setup, extra production, fractional setup, zero production) are rejected
(tested). **Optimality is not independently verified for MILP**: it is solver-reported within a 1e-4 relative gap
(`SOLVER_REPORTED_WITHIN_GAP`); the LP case reuses the fabric's numerical primal/dual-gap verification.

## 5. Stochastic analysis (`stochastic.py`)
Computes RP (recourse problem), EV (plan for expected demand), EEV (EV plan evaluated on the scenarios, exact), WS (wait and
see); `VSS = EEV - RP`, `EVPI = RP - WS`, and checks `WS <= RP <= EEV` within the MILP gap tolerance. All costs are
recomputed by the verifier from data. Assumptions: finite scenarios with exact probabilities summing to 1, relatively complete
recourse (end backlog allowed, no storage limit; otherwise refused).

## 6. Advisory pipeline
requirements -> validation -> formulation -> method -> engine -> execution -> plan verification -> KPIs -> recommendation.
`PlanningResult.recommendation.requires_human_approval` is always true and `actuation` is always `None`; synthetic data is
labelled in the text. Nothing writes to a PLC or any actuator.

## 7. Evidence
Tests (`test_lot_sizing.py`, 46): validation (all issues reported together, floats refused, scenario rules), formulation
(determinism, ingress acceptance, LP vs MILP, big-M validity, exact rendering), method selection (including refusals), engine
separation, **oracles independent of the formulation module and the fabric**: Wagner-Whitin dynamic programming (10 seeds,
exact `Fraction`s) for uncapacitated single-item lot sizing, and exhaustive enumeration of every setup pattern with an LP built
separately from the domain data (SciPy `linprog`) for 8 capacitated cases (setups, tight capacity, labor, storage, maintenance,
energy peak, end backlog) and for the stochastic deterministic equivalent (3 seeds). The SciPy oracle shares HiGHS code
lineage with the fabric's solver but not its model builder, IR or verifier. Also: infeasible instance (independent reason),
zero-capacity maintenance window, energy-peak load shifting, coefficient range 1e-4 .. 1e6, tampered plans, VSS/EVPI relations.

Benchmark: Windows-11-10.0.26200-SP0, 12 CPUs, Python 3.12.10; HiGHS 1.16.0, SCIP 6.3.0 (optional extra);
1 thread, deadline 60 s, MIP gap 0.0001, one run per instance
(wall time of the whole pipeline (formulate, ingress, solve, both verifications)). Data is SYNTHETIC and seeded. CP-SAT is recorded as rejected on all 16 deterministic instances (continuous
variables). **One run per instance and 5-6 instances per family: the timings below are indicative, not a ranking of engines.**
Every plan verified; HiGHS and SCIP agree within the 1e-4 relative MIP gap on every instance (largest difference 0.37 on SYN-104, 3.9e-5 relative).

**CLSP_SETUP_TIMES**

| Instance | PxMxT | Vars | Binaries | HiGHS ms | SCIP ms | Verified cost | HiGHS-SCIP cost gap | Max row violation |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| SYN-101-3x2x4 | 3x2x4 | 72 | 24 | 248 | 498 | 3344.69 | 0.0e+00 | 3.1e-14 |
| SYN-102-4x2x6 | 4x2x6 | 144 | 48 | 422 | 402 | 7919.96 | 8.2e-12 | 1.4e-12 |
| SYN-103-5x3x6 | 5x3x6 | 180 | 60 | 1610 | 1190 | 8837.04 | 2.1e-09 | 2.9e-11 |
| SYN-104-6x3x8 | 6x3x8 | 288 | 96 | 3827 | 3412 | 9554.10 | 3.7e-01 | 7.4e-13 |
| SYN-105-8x4x8 | 8x4x8 | 384 | 128 | 6976 | 9195 | 16518.44 | 2.0e-10 | 1.5e-11 |
| SYN-106-10x4x10 | 10x4x10 | 600 | 200 | 13273 | 23864 | 24879.90 | 7.3e-12 | 4.1e-13 |
**ENERGY_TOU**

| Instance | PxMxT | Vars | Binaries | HiGHS ms | SCIP ms | Verified cost | HiGHS-SCIP cost gap | Max row violation |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| SYN-201-3x2x6 | 3x2x6 | 108 | 36 | 247 | 1183 | 4380.54 | 4.3e-11 | 1.6e-12 |
| SYN-202-4x2x9 | 4x2x9 | 216 | 72 | 3081 | 2650 | 9003.43 | 1.1e-11 | 1.1e-12 |
| SYN-203-5x3x9 | 5x3x9 | 270 | 90 | 3924 | 5447 | 10958.18 | 3.2e-07 | 4.8e-08 |
| SYN-204-6x3x12 | 6x3x12 | 432 | 144 | 5423 | 10117 | 20450.35 | 2.9e-11 | 7.9e-12 |
| SYN-205-8x4x12 | 8x4x12 | 576 | 192 | 1858 | 2706 | 19083.61 | 6.5e-11 | 3.4e-13 |
**MAINTENANCE_LABOR**

| Instance | PxMxT | Vars | Binaries | HiGHS ms | SCIP ms | Verified cost | HiGHS-SCIP cost gap | Max row violation |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| SYN-301-3x2x5 | 3x2x5 | 90 | 30 | 649 | 3462 | 5033.76 | 2.3e-11 | 9.0e-13 |
| SYN-302-4x2x6 | 4x2x6 | 144 | 48 | 935 | 3001 | 6261.70 | 4.1e-10 | 1.5e-11 |
| SYN-303-5x3x6 | 5x3x6 | 180 | 60 | 1789 | 3306 | 7636.92 | 0.0e+00 | 1.8e-14 |
| SYN-304-6x3x8 | 6x3x8 | 288 | 96 | 962 | 656 | 10846.63 | 2.0e-11 | 4.2e-12 |
| SYN-305-8x4x8 | 8x4x8 | 384 | 128 | 8412 | 9801 | 17035.17 | 3.6e-12 | 6.4e-13 |

Median wall time (verified runs):

| Family | Medians |
|---|---|
| CLSP_SETUP_TIMES | HiGHS: 2718 ms (6 runs) | SCIP: 2301 ms (6 runs) |
| ENERGY_TOU | HiGHS: 3081 ms (5 runs) | SCIP: 2706 ms (5 runs) |
| MAINTENANCE_LABOR | HiGHS: 962 ms (5 runs) | SCIP: 3306 ms (5 runs) |

Stochastic demand (two-stage deterministic equivalent; costs recomputed by the verifier):

| Instance | Scenarios | DE vars | RP | EV | EEV | WS | VSS | EVPI | WS<=RP<=EEV | All solves, s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|
| SYN-401-2x1x4 | 3 | 64 | 5150.05 | 3484.48 | 5627.68 | 3957.15 | 477.62 (9.3%) | 1192.91 | True | 0.6 |
| SYN-402-3x2x4 | 3 | 120 | 6005.90 | 4283.62 | 6419.52 | 4300.74 | 413.62 (6.9%) | 1705.16 | True | 0.9 |
| SYN-403-3x2x6 | 5 | 252 | 5149.49 | 3685.56 | 6606.81 | 3676.43 | 1457.32 (28.3%) | 1473.06 | True | 2.7 |
| SYN-404-4x2x6 | 5 | 336 | 6197.62 | 4851.55 | 7314.34 | 4917.53 | 1116.72 (18.0%) | 1280.09 | True | 5.4 |
| SYN-405-5x3x6 | 7 | 540 | 12966.13 | 9473.58 | 14607.95 | 9653.05 | 1641.81 (12.7%) | 3313.08 | True | 17.7 |

On this synthetic data modelling the uncertainty lowers expected cost by 6.9-28.3% of RP versus planning on expected demand.
This depends entirely on the invented scenarios and cost ratios and says nothing about a real plant.

## 8. Limitations and next milestone
* Monolithic solving only: deterministic equivalents above 4000 variables are refused (decomposition PENDING).
* MILP optimality solver-reported; no optimality certificate for MILP. Setup big-M model is the standard weak formulation.
* One scenario tree level (two-stage); no multi-stage, robust, chance-constrained or multi-objective methods yet (PENDING).
* No rolling-horizon replanning, sequencing or sequence-dependent setups, BOM/material availability, lot-size minimums (PENDING).
* The existing single-period LP package and this package are not yet unified (PENDING).
* Windows verified only; SCIP optional.
* Next milestone: scenario decomposition (L-shaped / progressive hedging) for models over the monolithic limit, with this
  package's exact verifier and the monolithic solve as the oracle; then rolling-horizon replanning.

## 9. Reproduce
```powershell
cd D:\QORVEXA\cp-sat-worktree\backend
.\.venv\Scripts\python.exe -m pytest tests/test_lot_sizing.py -q -p no:cacheprovider
$env:PYTHONPATH = "."; .\.venv\Scripts\python.exe benchmarks/lot_sizing/bench_lot_sizing.py --out benchmarks/lot_sizing/results/lot_sizing.json
```
