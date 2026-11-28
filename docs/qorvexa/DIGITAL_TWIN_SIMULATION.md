# Digital Twin simulation: how to run it, and how it connects to optimization

Owner: Member 6 · Companion to `DIGITAL_TWIN.md` (engine reference) and `DIGITAL_TWIN_EXPERIMENTS.md` (presets, Monte Carlo).
Everything here is advisory and read-only. Results are conditional estimates of a **model**, not predictions of a factory.

## 1. Pipeline

`FactoryModel` → validation + Units (1 tick = 1 s) → DES kernel → `Metrics` → hash-bound `SimulationReport`
→ (optional) `Scenario` / `compare` → (optional) `monte_carlo.analyze` → `to_evidence` for Decision Intelligence.

Reproducibility: the same model, seed and replication count give the same `content_sha256`. Every random stream is derived from `(seed, replication, stream)`.

## 2. Run a what-if and compare it (verified example)

```python
from qorvexa.industrial.digital_twin import simulate, simulate_scenario
from qorvexa.industrial.digital_twin.monte_carlo import compare_runs
from qorvexa.industrial.digital_twin.presets import machine_downtime

scenario = machine_downtime(base, "M2", start_s=600, duration_s=900)   # scenario A
kw = dict(seed=42, replications=100)
a = simulate(base, **kw)
b = simulate_scenario(base, scenario, **kw)
c = compare_runs(a, b, deadline_s=3000)
print(c.verdict, c.delta_p_deadline, c.delta_p90_s)
```
`compare_runs` refuses runs with a different seed/replication count or a scenario that was not derived from the baseline.

## 3. Simulation <-> optimization interface (already implemented)

The contract Mohamed Adel's planning side and OSCO use exists; it was not rebuilt.

| Direction | Where | What crosses |
|---|---|---|
| Plan -> simulation | `digital_twin/plan.py::import_plan(report, policy=, batch_sizes=, release_at=, due_at=)` | Only a **VERIFIED_NUMERICAL_SOLUTION** `ProductionReport`. Piece counts only; the exact solver quantity is kept beside the integer simulated quantity and any difference is recorded. A `QuantityPolicy` is mandatory (no implicit rounding). |
| Simulation -> optimization | `co_orchestration/evaluate.py::evaluate` (uses `import_plan`, `apply_scenario`, `simulate`, `summarize`) | Simulated operational metrics (makespan, lateness, utilization). A run that did not complete is never reported as success. |
| Simulation -> decisions | `digital_twin/evidence.py::to_evidence(report, comparisons)` | Hash-verified evidence; refuses tampered or invalid reports; states what it is not. |
| Loop control | `co_orchestration/engine.py::CoOrchestrator` | Bounded optimize -> verify -> simulate -> evaluate -> refine; recommendations stay `awaiting human approval`. |

Not done / needs the owners: Monte Carlo summaries (`monte_carlo.py`) are not yet fed into OSCO's evaluation or its Pareto ranking; that is a change in `co_orchestration/` plus an agreement with Mohamed Adel on which statistic (P90? P(deadline)?) the optimizer should use.

## 4. Container image

`backend/Dockerfile` (multi-stage, non-root uid 10001, pinned base and uv versions, `uv sync --locked`, healthcheck on `/api/v1/health`, no secrets baked in; OIDC and DB settings come from run-time environment). `QORVEXA_DATA_DIR`/`QORVEXA_ARTIFACTS_DIR` default to `/data` and `/artifacts` in the image because the repo defaults are Windows `D:/` paths.

```bash
docker build -f backend/Dockerfile backend -t qorvexa-backend:dev
docker run --rm -p 127.0.0.1:8000:8000 -v qorvexa-data:/data qorvexa-backend:dev
```

### Build blocker and what is NOT verified
- **`backend/uv.lock` pins `highspy` to a Windows-only local wheel path (`D:/Temp/...`).** `uv sync --locked` cannot succeed on Linux, so this image will not build until Mohamed fixes the lock (shared file, his approval).
- **The image has never been built or run**: the sandbox had no Docker daemon. Only static policy checks (`tests/test_dockerfile_policy.py`) were run. Build and start it once before relying on it.
- The container is not yet hosted anywhere; `frontend/vercel.json` still rewrites `/api/*` to `127.0.0.1:8000`.
- A CI job that builds the image was deliberately **not** added to `.github/workflows/ci.yml`: it would fail for the lock reason above.

## 5. Model limits (inherited)
Linear routings, single-server machines, one rate per operation, no preemption, no setup matrices, no transport times, no assembly BOM, finite-horizon statistics (no warm-up). Synthetic models only; nothing is calibrated to a real plant.
