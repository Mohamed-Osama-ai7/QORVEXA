"""Shared fixtures. Simulated telemetry is used only to unit-test code paths; all reported
evaluation results come from the real MetroPT-3 data."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
import pandas as pd
import pytest

from qorvexa.data.metropt3 import ANALOG_SENSORS, DIGITAL_SENSORS
from tests.settings_isolation import hermetic_settings

TEST_MODEL_KEY = "test-only-model-signing-key-not-a-secret-0123456789"

if TYPE_CHECKING:
    from collections.abc import Iterator

    from qorvexa.anomaly.service import AnomalyService
    from tests.auth_helpers import AuthKit


@pytest.fixture(autouse=True)
def _hermetic_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Tests never read a developer's ``backend/.env`` or ambient ``FACTORYMIND_*`` variables;
    a test that needs a setting passes it explicitly or sets it with ``monkeypatch``.

    ``monkeypatch`` is set up before this fixture and torn down after it, so on teardown the
    cache is cleared first and the original environment and ``env_file`` are then restored."""
    with hermetic_settings(monkeypatch):
        _use_test_model_key(monkeypatch)
        yield


def _use_test_model_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Runtime models load only when signed, so test producers and loaders share one key.

    Supplied where ``artifact_trust`` reads configuration, not through the environment, which must
    stay free of ``QORVEXA_*`` variables. A key a test configures itself is left alone."""
    from pydantic import SecretStr

    from qorvexa import artifact_trust

    configured = artifact_trust.get_settings

    def with_test_key() -> Any:
        settings = configured()
        if settings.model_signing_key is not None:
            return settings
        return settings.model_copy(update={"model_signing_key": SecretStr(TEST_MODEL_KEY)})

    monkeypatch.setattr(artifact_trust, "get_settings", with_test_key)


def simulate_apu(
    start: str,
    periods: int,
    *,
    leak_from: str | None = None,
    leak_to: str | None = None,
    off_from: str | None = None,
    off_to: str | None = None,
    seed: int = 0,
) -> pd.DataFrame:
    """Simple APU compressor cycle at 10 s: pressure decays while unloaded and the compressor
    loads between 8.2 and 9.5 bar. During a leak, pressure decays ~6x faster."""
    rng = np.random.default_rng(seed)
    index = pd.date_range(start, periods=periods, freq="10s")
    leak = np.zeros(periods, dtype=bool)
    if leak_from and leak_to:
        leak = (index >= pd.Timestamp(leak_from)) & (index < pd.Timestamp(leak_to))
    off = np.zeros(periods, dtype=bool)
    if off_from and off_to:
        off = (index >= pd.Timestamp(off_from)) & (index < pd.Timestamp(off_to))
    tp3 = np.empty(periods)
    loading = np.zeros(periods, dtype=bool)
    p, on = 9.0, False
    for i in range(periods):
        if off[i]:
            on = False
        elif on:
            p += 0.08
            on = p < 9.5
        else:
            p -= 0.06 if leak[i] else 0.01
            on = p <= 8.2
        tp3[i], loading[i] = p, on
    noise = rng.normal(0, 0.005, periods)
    frame = pd.DataFrame(
        {
            "TP2": np.where(loading, tp3 + 0.3, 0.0) + noise,
            "TP3": tp3 + noise,
            "H1": np.where(loading, 0.0, tp3 - 0.02) + noise,
            "DV_pressure": np.where(loading, 0.0, 0.0) + np.abs(noise),
            "Reservoirs": tp3 - 0.01 + noise,
            "Oil_temperature": np.where(loading, 70.0, 60.0) + rng.normal(0, 0.2, periods),
            "Motor_current": np.where(off, 0.04, np.where(loading, 7.0, 4.0))
            + rng.normal(0, 0.05, periods),
            "COMP": np.where(loading, 0.0, 1.0),
            "DV_eletric": np.where(loading, 1.0, 0.0),
            "Towers": (np.arange(periods) // 300 % 2).astype(float),
            "MPG": np.where(loading, 0.0, 1.0),
            "LPS": (tp3 < 7.0).astype(float),
            "Pressure_switch": np.ones(periods),
            "Oil_level": np.ones(periods),
            "Caudal_impulses": np.where(loading, 1.0, 0.0),
        },
        index=pd.DatetimeIndex(index, name="timestamp"),
    )
    return frame[[*ANALOG_SENSORS, *DIGITAL_SENSORS]]


@pytest.fixture
def apu_normal() -> pd.DataFrame:
    return simulate_apu("2020-01-01", 6 * 60 * 24 * 2)  # two days


@pytest.fixture
def kit(tmp_path: Path) -> AuthKit:
    from tests.auth_helpers import AuthKit

    return AuthKit(tmp_path)


@pytest.fixture(scope="session")
def anomaly_service(tmp_path_factory: pytest.TempPathFactory) -> AnomalyService:
    """A real model trained on simulated telemetry plus that telemetry for replay."""
    from qorvexa.anomaly import experiment
    from qorvexa.anomaly.service import AnomalyService, load_bundle, load_warning_bundle
    from qorvexa.artifact_trust import ArtifactTrust
    from qorvexa.data import metropt3
    from tests.test_anomaly_experiment import REPORTS, config, telemetry

    output = experiment.run(config(), telemetry(), REPORTS)
    root = tmp_path_factory.mktemp("service")
    trust = ArtifactTrust(TEST_MODEL_KEY.encode())  # session scope: no per-test environment
    experiment.save(output, root / "artifacts", "unit-model", trust=trust)
    processed = root / "processed"
    (processed / metropt3.DATASET_ID).mkdir(parents=True)
    telemetry().to_parquet(processed / metropt3.DATASET_ID / "telemetry.parquet")
    bundle, card = load_bundle(root / "artifacts" / "models", "unit-model", trust=trust)
    warning_bundle = load_warning_bundle(
        root / "artifacts" / "models", "unit-model", bundle, trust=trust
    )
    return AnomalyService(bundle, card, processed, REPORTS, warning_bundle=warning_bundle)
