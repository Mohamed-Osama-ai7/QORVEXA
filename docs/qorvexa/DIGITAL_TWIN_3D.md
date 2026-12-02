# Digital Twin 3D Workspace - Architecture, ADRs, and Verification

**Status:** Frontend increment implemented; backend contracts unchanged  
**Branch:** `feat/ali/reconnect-twin-observed`  
**Baseline commit:** `8945ed7 feat(connectors): add reconnect controller and observed digital twin`  
**Date:** 2026-12-02  
**Route:** `/twin`

This document records what was audited before implementation, the stack decisions, the implemented
architecture, the data-provenance rules, the verification evidence, and the work that is explicitly
not done. It is written to match the code in this branch, not an aspirational future state.

---

## 1. Pre-implementation assessment

### 1.1 What already existed

The existing Digital Twin is an authoritative, read-only backend physics twin:

| Area | Existing implementation |
|---|---|
| Twin API | `GET /api/v1/twin/model`, `POST /api/v1/twin/simulate` in `backend/src/qorvexa/api/twin.py` |
| Twin contracts | `backend/src/qorvexa/contracts/digital_twin.py` |
| Physics | Calibrated compressor/reservoir ODE and trajectory generation in `backend/src/qorvexa/twin/physics.py` |
| Recorded telemetry replay | `GET /api/v1/anomaly/model`, `GET /api/v1/anomaly/replay` in `backend/src/qorvexa/api/anomaly.py` |
| Frontend | `frontend/src/features/twin/DigitalTwinLab.tsx` |
| Auth | `/twin` requires `asset:read`; recorded replay additionally requires `anomaly:read` |
| Tests | Existing frontend tests for the lab; backend tests for the twin and anomaly service |

The twin API exposes **calibrated model parameters and counterfactual rollouts**. It does not expose a
live measured telemetry feed, motor RPM, flow, current, energy, or a 3D asset manifest.

The anomaly API exposes **recorded MetroPT-3 telemetry-derived replay windows**, operating regimes,
evidence, alarm episodes, warnings, and operator reports. It is not a live feed and its scores are
advisory model outputs, not measurements or failure probabilities.

The existing frontend lab is a model/simulation form and result view. It is useful and tested, so it
was preserved rather than replaced.

### 1.2 Gaps found

| Gap | Impact |
|---|---|
| No 3D viewport | No spatial inspection of the APU package or logical components |
| No equipment tree/inspector | No per-component channel, provenance, alarm, or sensor-passport view |
| No playback | A rollout could only be inspected as a whole, not scrubbed in simulated time |
| No like-for-like comparison | No side-by-side baseline vs selected scenario KPI view |
| No trend overlay | No trajectory comparison chart |
| No performance guard | No WebGL fallback, LOD, adaptive quality, or GPU metrics |
| No explicit provenance badges | Simulated values could be mistaken for measured data |
| Recorded telemetry not surfaced | The anomaly replay endpoint existed but was not connected to the twin workspace |
| No live measured telemetry | No OPC UA, MQTT, or historian contract exists; this remains explicit |

### 1.3 Constraints adopted

- Reuse only the existing twin and anomaly API contracts in this increment. No new backend endpoints
  and no invented response fields.
- Preserve `DigitalTwinLab` as the **Model validation** tab.
- Keep the existing QORVEXA design tokens (`surface`, `panel`, `border`, `ink`, `muted`, `accent`,
  `ok`, `warn`, `critical`).
- Never present simulated, predicted, or mock data as live sensor data.
- Treat the single registered MetroPT-3 asset as **one physical asset with logical component
  identities**, not as separately metered machines.
- Use interpolation only for smooth visual playback. Inspection values come from the nearest
  recorded trajectory sample.
- Keep recorded telemetry replay in a separate tab. Never mix it into the simulated 3D scene.

---

## 2. ADR-001: 3D rendering stack

### Context

The workspace needs an interactive 3D industrial scene, camera focus, selection, equipment state
visualisation, labels, a schematic fallback, and clean lifecycle disposal. It must remain a
frontend-only increment over the existing read-only API.

### Options considered

| Option | Assessment |
|---|---|
| **Omniverse / PhysX** | Rejected for this increment. It adds NVIDIA/Omniverse infrastructure, a separate runtime, asset-conversion work, and a heavy operational dependency. There is no physics interaction requirement that justifies it, and it cannot be verified in this environment. It remains a future option for high-fidelity simulation, not for this UI increment. |
| **React Three Fiber (R3F)** | Viable, but it adds a declarative renderer abstraction and another dependency layer. The repository blueprint prefers direct Three.js for this workspace, and the imperative `SceneManager` gives explicit control over renderer creation, resize, animation loop, raycasting, quality adaptation, and disposal. R3F can be reconsidered if the scene grows into many declarative components. |
| **Rapier** | Rejected for this increment. It is a rigid-body physics engine, while the workspace only animates authoritative backend trajectories and has no collision, contact, or actuation requirement. Adding it would duplicate simulation authority in the browser and increase bundle/CPU cost. Reconsider only if interactive physics becomes a requirement. |
| **Raw Three.js + custom `SceneManager`** | **Accepted.** It keeps the 3D engine isolated from React, supports lazy loading, makes disposal explicit, and avoids introducing a second scene framework. |
| **ECharts for trends** | **Accepted.** It is already used in the frontend and is appropriate for the trajectory overlay. It is lazy-loaded so the initial workspace does not pay the ECharts cost. |

### Decision

Use raw `three` with a custom `SceneManager`, dynamically imported only after a WebGL capability
check. Use the existing design system for the surrounding React UI and ECharts for the trend chart.

### Consequences

- The scene is imperative and must be tested for lifecycle/disposal behaviour.
- No rigid-body physics is present. The scene animates from backend trajectory values; it does not
  simulate physics in the browser.
- WebGL is optional. A 2D SVG schematic fallback preserves equipment navigation and state visibility.
- Three.js is a large dependency, so it is loaded lazily and not part of the initial route chunk.

---

## 2.1 ADR-002: Recorded telemetry replay integration

### Context

The repository already contains an anomaly service over recorded MetroPT-3 telemetry. The twin API
itself has no measured-telemetry contract. The workspace must surface measured data without implying
that the 3D scene is live or that anomaly scores are measurements.

### Decision

Integrate the existing `GET /api/v1/anomaly/model` and `GET /api/v1/anomaly/replay` endpoints into a
separate **Measured replay** tab.

- The tab is gated by `anomaly:read`; users without it keep the full simulated 3D workspace and see a
  clear permission message.
- The default replay range is the last seven days of the recorded range, matching the backend limit.
- The UI labels the data source as **Measured** and explicitly states that it is recorded telemetry,
  not a live feed.
- Window status, scores, exceedance, and evidence are described as advisory model outputs, not
  measurements or failure probabilities.
- The 3D viewport and scenario comparison remain **simulated projections**. No measured value is
  injected into the scene.

### Consequences

- Measured replay requires backend anomaly data and `anomaly:read`.
- A replay outage is shown as unavailable; no values are fabricated.
- The anomaly model card and replay response are read through the generated client, so the frontend
  does not duplicate backend contracts.

---

## 3. Implemented architecture

### 3.1 Data flow

```mermaid
flowchart LR
    A["GET /twin/model"] --> B["TwinModelResponse"]
    C["POST /twin/simulate (baseline)"] --> D["TwinSimulationResponse"]
    E["POST /twin/simulate (selected)"] --> F["TwinSimulationResponse"]
    B --> G["Workspace state"]
    D --> G
    F --> G
    G --> H["Equipment registry + provenance"]
    G --> I["Timeline + nearest-sample inspection"]
    G --> J["Scenario comparison + ECharts"]
    H --> K["Equipment tree / inspector"]
    H --> L["SceneManager state adapter"]
    L --> M["Three.js viewport"]
    H --> N["SVG schematic fallback"]

    O["GET /anomaly/model"] --> P["Recorded replay range + model card"]
    Q["GET /anomaly/replay"] --> R["Measured replay windows + evidence"]
    P --> S["Measured replay tab"]
    R --> S
```

The browser never computes an authoritative rollout. `runScenarioPair` calls the existing
`simulateTwinScenario` twice with identical parameters: once with `scenario: "baseline"` and once
with the selected scenario.

### 3.2 Component map

| Component | Responsibility |
|---|---|
| `DigitalTwinWorkspace` | Auth/permission gating, queries, scenario state, playback, tabs, layout |
| `TwinViewport` | React boundary around the lazy Three.js engine; WebGL check and fallback |
| `SceneManager` | Renderer, camera, controls, labels, selection, animation, quality, metrics, disposal |
| `createFactoryScene` | Environment, LOD placement, instanced floor details, label anchors |
| `createEquipment` | Procedural equipment meshes and disposal |
| `EquipmentTree` | Filterable logical equipment navigation and focus controls |
| `InspectorPanel` | Channels, provenance, health, advisories, sensor passport, model reference |
| `SimulationPanel` | Scenario selection, validated parameters, run/cancel, mismatch warning |
| `TimelineBar` | Play/pause/reset, seek, playback speed |
| `ScenarioComparison` | Baseline vs scenario KPI table and directional summary |
| `TrendChart` | Lazy-loaded ECharts trajectory overlay |
| `MeasuredReplayPanel` | Recorded telemetry range selection, replay windows, evidence, episodes, warnings |
| `SchematicFallback` | Accessible SVG fallback when WebGL is unavailable |
| `ProvenanceBadge` | Explicit `Measured`, `Simulated projection`, `Estimated`, `Predicted`, `Unavailable` labels |
| `PerformanceHud` | FPS, draw calls, triangles, geometries, textures, quality, fallback mode |

### 3.3 File map

```text
frontend/src/features/twin/workspace/
|-- DigitalTwinWorkspace.tsx
|-- api/
|   |-- measuredReplay.ts
|   `-- twinApi.ts
|-- components/
|   |-- EquipmentTree.tsx
|   |-- InspectorPanel.tsx
|   |-- MeasuredReplayPanel.tsx
|   |-- PerformanceHud.tsx
|   |-- ProvenanceBadge.tsx
|   |-- ScenarioComparison.tsx
|   |-- SchematicFallback.tsx
|   |-- SimulationPanel.tsx
|   |-- Sparkline.tsx
|   |-- StatusPill.tsx
|   |-- TimelineBar.tsx
|   |-- TrendChart.tsx
|   `-- TwinViewport.tsx
|-- model/
|   |-- comparison.ts
|   |-- equipment.ts
|   |-- quality.ts
|   |-- telemetryMapping.ts
|   |-- timeline.ts
|   `-- types.ts
`-- scene/
    |-- SceneManager.ts
    |-- createEquipment.ts
    |-- createFactoryScene.ts
    |-- types.ts
    `-- webgl.ts
```

`frontend/src/routes/twin.tsx` now renders `DigitalTwinWorkspace`. The existing
`DigitalTwinLab` is rendered inside the **Model validation** tab, not deleted.

### 3.4 Provenance model

| Label | Meaning in this workspace |
|---|---|
| `Measured` | Recorded telemetry-derived data in the **Measured replay** tab. Never used for the 3D scene or scenario comparison. |
| `Simulated projection` | Produced by the backend physics twin. Used for trajectory channels and comparison KPIs. |
| `Estimated / derived` | Computed from another value, such as pressure drop or replay evidence features. |
| `Predicted` | Advisory model outputs such as replay window status and score. Not an observation or a failure probability. |
| `Unavailable` | The current API/data contract does not provide the value. |

Unsupported channels are shown as **Not available** with a reason. For example, motor RPM and flow
are not exposed by the current twin contract, so the inspector does not invent them.

The measured replay tab also states that window status, scores, exceedance, and evidence are
advisory model outputs, not measurements or failure probabilities.

### 3.5 State derivation

- `deriveVisualState` converts a trajectory point into animation-only values: drive speed, flow,
  heat, vibration, alarm intensity. These values are **not** additional measurements.
- `deriveEquipmentOperatingState` maps component kind plus the nearest simulated sample to a state
  such as running, warning, critical, idle, offline, or simulating.
- `assessHealth` and `deriveAlarms` are explicit advisory heuristics over the simulated sample
  (LPS switch, duty threshold, oil temperature, constraint violations, horizon support). They are
  not certified diagnostics and are labelled advisory.
- `interpolateTrajectory` is used for smooth visual playback only. The inspector uses
  `nearestTrajectoryPoint`, so displayed channel values correspond to a recorded sample.

### 3.6 3D scene

- Procedural APU package: compressor, drive motor, reservoir, pipeline, LPS valve, oil cooler, and
  control panel.
- `THREE.LOD` for each component with a low-detail box at distance.
- Instanced floor bolts to avoid draw-call explosion.
- CSS2D labels for component name and operating state.
- Raycast selection with a pulsing selection ring.
- Camera transitions for overview, compressor, reservoir, pipeline, and panel focus.
- Quality governor: high / balanced / low, with pixel-ratio, shadow, and particle settings.
- Renderer metrics feed the performance HUD.
- Explicit disposal of geometries, materials, textures, labels, controls, renderer, and DOM nodes.

### 3.7 Fallback

`supportsWebGL()` returns false in jsdom and on devices that cannot create a WebGL context. In that
case `TwinViewport` renders `SchematicFallback`, which shows the same logical equipment, states, and
selection model as an accessible SVG. The fallback is also what the component tests exercise.

---

## 4. Feature status

### Fully implemented

- 3D workspace route with lazy Three.js engine.
- Procedural APU scene with LOD, instancing, labels, selection, camera focus, quality governor,
  performance metrics, and disposal.
- Accessible SVG schematic fallback.
- Equipment tree with filtering and focus controls.
- Inspector with supported channels, explicit unavailable channels, provenance badges, advisory
  health, advisories, sensor passport, and model reference.
- Scenario panel with parameter validation, presets, run/cancel, and stale-result warning.
- Like-for-like baseline + selected scenario runner over the existing API.
- Timeline playback with speed control and nearest-sample inspection.
- Scenario comparison KPI table with directional labels and explicit "not a recommendation" text.
- Lazy-loaded ECharts trajectory overlay.
- Existing `DigitalTwinLab` preserved as the Model validation tab.
- Recorded telemetry replay tab over the existing anomaly API, with range validation, permission
  gating, model-card range, windows, regimes, evidence, episodes, warnings, and operator reports.
- Explicit separation of measured replay from simulated 3D projections.
- Unit, component, and integration-style tests for the new workspace.

### Partially implemented

- **Equipment hierarchy:** one registered asset with logical component identities. The components
  are not separately metered machines.
- **Health/alarms:** advisory heuristics over simulated values, not validated diagnostics.
- **3D fidelity:** representative procedural geometry, not a CAD/BIM or photoreal asset pipeline.
- **Performance:** adaptive quality and metrics exist, but no benchmark was captured on target
  hardware in this environment.
- **Visual verification:** the scene compiles and unit tests cover scene construction, but a real
  browser/GPU screenshot pass was not possible here.
- **Measured telemetry:** recorded replay is integrated; live OPC UA/MQTT/historian ingestion is not.

### Not implemented

- Live measured telemetry (OPC UA, MQTT, historian).
- Motor RPM, flow, current, energy, or other channels absent from the current contract.
- Backend changes, new endpoints, persistence, or write/control paths.
- Rigid-body physics or a browser physics engine.
- Multi-asset or multi-site digital twin.
- Real asset-manifest/CAD ingestion.
- Automated E2E browser test with authenticated backend and real WebGL.
- Screenshots and demo video.

### Pending external infrastructure

- MetroPT-3 parquet/calibration data under `QORVEXA_DATA_DIR` for live backend simulation and replay.
- OIDC configuration and a user with `asset:read`; recorded replay additionally needs `anomaly:read`.
- A browser/GPU environment for visual verification and performance capture.

The backend test environment is no longer blocked. The previous `uv sync --locked` path failed to
fetch `highspy==1.16.0` from a Windows-local wheel path; for verification, dependencies were
installed into the existing virtualenv with `uv pip install -e .`, which resolved `highspy==1.16.0`
from the package index. The full backend suite then passed. This workaround does not change the
repository's lockfile or dependency contract.

---

## 5. Testing and verification

### Commands run

```bash
cd frontend
npm test -- --run
npm run typecheck
npm run lint
npm run build

cd ../backend
.venv/Scripts/python.exe -m pytest tests/test_digital_twin.py -q
.venv/Scripts/python.exe -m pytest tests/test_anomaly_api.py -q
.venv/Scripts/python.exe -m pytest -q
```

### Results in this environment

| Check | Result |
|---|---|
| Full frontend test suite | **125 passed / 125**, 28 files |
| New workspace suite | **50 passed / 50**, 8 files |
| TypeScript build | **Passed** |
| Biome lint | **Passed** |
| Production build | **Passed** |
| Backend twin suite | **5 passed / 5** |
| Backend anomaly API suite | **41 passed / 41** |
| Full backend suite | **2178 passed / 2178**, 10m43s |

The new tests cover:

- Equipment registry, provenance, operating-state derivation, health, alarms, channel formatting.
- Telemetry interpolation, nearest-sample inspection, series extraction, downsampling.
- Timeline advance, speed, seek, end-of-window stop, reset, formatting.
- Scenario comparison rows, deltas, summary, labels.
- Quality governor thresholds and pixel-ratio clamping.
- Procedural equipment builders, LOD levels, instancing, disposal.
- Workspace rendering, auto-run, equipment selection, unavailable channels, scenario comparison,
  model-unavailable fallback, and permission denial.
- Measured replay range defaults and validation.
- Measured replay loading, evidence selection, permission denial, and unavailable-backend handling.

### Important test limitation

The automated tests run in jsdom. `supportsWebGL()` intentionally returns false there, so the tests
exercise the **schematic fallback**, not a real WebGL frame. The Three.js scene is covered by
construction/disposal tests, but it still needs a real browser/GPU verification pass.

---

## 6. Performance notes

- Three.js is dynamically imported only after the WebGL capability check.
- ECharts is lazy-loaded only when the comparison tab is opened.
- The anomaly model card is queried only when the Measured replay tab is opened.
- The scene uses LOD, instanced floor details, CSS2D labels, and a capped pixel ratio.
- The quality governor samples frame rate and downgrades/upgrades between high, balanced, and low.
- The performance HUD exposes FPS, draw calls, triangles, geometries, textures, and shader programs.
- No FPS number in this document is a measurement. Performance must be captured on the target
  hardware before making a production claim.

---

## 7. How to run

### Frontend

```bash
cd frontend
npm install
npm run dev
```

Open `/twin` after signing in with an identity that has `asset:read`. The Measured replay tab also
requires `anomaly:read`.

### Tests and checks

```bash
cd frontend
npm test -- --run
npm run typecheck
npm run lint
npm run build
```

### Backend prerequisite

The workspace calls the existing twin API. For a working simulation, the backend needs its
calibration data (MetroPT-3 parquet) under the configured `QORVEXA_DATA_DIR`. Without it, the model
endpoint returns an unavailable/503 response and the workspace intentionally shows the offline
schematic with a clear error.

The Measured replay tab additionally needs the recorded MetroPT-3 data and the anomaly service's
model bundle. Without them, the replay request returns an unavailable/503 response and the tab
shows an explicit error instead of fabricating values.

The local `uv sync --locked` path failed to fetch `highspy==1.16.0` from a Windows-local wheel path.
For verification, dependencies were installed into the existing virtualenv with
`uv pip install -e .`; the full backend suite then passed 2178 tests. This is an environment
workaround, not a repository change. A fresh environment should still use the project's normal
locked installation path.

---

## 8. Risks and dependencies

| Risk | Mitigation |
|---|---|
| Twin API contract changes | All access is through the generated client and the typed `twinApi.ts` wrapper. |
| Anomaly replay contract changes | All access is through the generated anomaly client and `measuredReplay.ts`. |
| Three.js upgrade breakage | Pin the dependency; scene tests cover construction/disposal; verify visually after upgrades. |
| WebGL unavailable | Explicit capability check and accessible schematic fallback. |
| Missing calibration data | Offline state with a visible error; no fabricated simulation. |
| Missing recorded telemetry | Explicit replay-unavailable error; no fabricated measured values. |
| Advisory health mistaken for diagnosis | Explicit "advisory" copy and simulated provenance badges. |
| Anomaly score mistaken for failure probability | Explicit replay copy and evidence caveats. |
| Measured data mistaken for live data | Replay tab states it is recorded, not live; 3D scene remains simulated. |
| Bundle size | Lazy Three.js and lazy ECharts; keep the initial workspace chunk small. |
| Single-asset scope misunderstood | Equipment tree explicitly states these are logical nodes of one asset, not separately metered machines. |

---

## 9. Recommended next steps

1. Add a live measured-telemetry contract before claiming live sensor data.
2. Add an asset-manifest/CAD ingestion path for production-grade geometry.
3. Add Playwright E2E coverage with an authenticated backend and a real WebGL-capable browser.
4. Capture screenshots and a short demo video once data/auth are available.
5. Benchmark FPS/draw calls on target hardware and tune the quality thresholds.
6. Consider a future physics-engine or Omniverse adapter only if interaction fidelity becomes a
   requirement; do not replace the current presentation layer without that requirement.
7. Extend to multi-asset only after the asset hierarchy and telemetry contracts exist.

---

## 10. Final status summary

| Area | Status |
|---|---|
| Backend twin API/contracts | **Reused, unchanged** |
| Backend anomaly replay API/contracts | **Reused, unchanged** |
| 3D viewport | **Fully implemented** (not visually verified on GPU here) |
| Schematic fallback | **Fully implemented and tested** |
| Equipment tree/inspector | **Fully implemented** |
| Scenario runner | **Fully implemented** over existing API |
| Timeline playback | **Fully implemented** |
| Scenario comparison/trends | **Fully implemented** |
| Recorded telemetry replay | **Fully implemented and tested** |
| Live OPC UA/MQTT/historian | **Not implemented** |
| Screenshots/demo video | **Pending external infrastructure** |
| Real browser/GPU E2E | **Pending external infrastructure** |
| Backend test execution | **2178 passed / 2178** |
