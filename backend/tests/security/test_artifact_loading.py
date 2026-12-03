"""Attacks on runtime model loading.

The hostile payload is harmless: unpickling it only creates a marker file in the test's own
temporary directory. If that file ever exists, attacker-chosen code ran during loading.
"""

from __future__ import annotations

import hashlib
import json
import os
import pickle
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from qorvexa.anomaly.service import ModelUnavailableError, load_bundle
from qorvexa.artifact_trust import (
    ArtifactError,
    ArtifactTrust,
    load_signed,
    trust_from_settings,
    write_signature,
)
from qorvexa.config import Settings
from qorvexa.data import ai4i2020
from qorvexa.ml.orchestrator import BenchmarkUnavailableError, load_verified_ai4i_bundle
from tests.conftest import TEST_MODEL_KEY

MODEL = "unit-model"
VERSION = "20260101-abc-pca_spe"


class Hostile:
    def __init__(self, marker: Path) -> None:
        self.marker = marker

    def __reduce__(self) -> tuple[Any, tuple[str, str]]:
        return (_touch, (str(self.marker), "attacker code ran"))


def _touch(path: str, text: str) -> None:
    Path(path).write_text(text, encoding="utf-8")


def plant(version_dir: Path, marker: Path, card: dict[str, Any]) -> None:
    """What anyone with write access can do: a payload plus a card holding its correct hash."""
    version_dir.mkdir(parents=True, exist_ok=True)
    blob = pickle.dumps(Hostile(marker))
    (version_dir / "model.joblib").write_bytes(blob)
    card = {**card, "artifact_sha256": hashlib.sha256(blob).hexdigest()}
    (version_dir / "model_card.json").write_text(json.dumps(card), encoding="utf-8")


def point_current(models: Path, text: str) -> None:
    (models / MODEL).mkdir(parents=True, exist_ok=True)
    (models / MODEL / "CURRENT").write_text(text, encoding="utf-8")


@pytest.fixture
def marker(tmp_path: Path) -> Path:
    return tmp_path / "PWNED"


def test_a_planted_model_with_a_matching_hash_is_never_unpickled(
    tmp_path: Path, marker: Path
) -> None:
    models = tmp_path / "models"
    plant(models / MODEL / VERSION, marker, {"schema_version": 2})
    point_current(models, VERSION)
    with pytest.raises(ModelUnavailableError):
        load_bundle(models, MODEL)
    assert not marker.exists()


def test_a_planted_ai4i_bundle_is_never_unpickled(tmp_path: Path, marker: Path) -> None:
    bench = tmp_path / "benchmarks" / ai4i2020.DATASET_ID
    plant(bench, marker, {"schema_version": 1, "model_version": "v1"})
    with pytest.raises(BenchmarkUnavailableError):
        load_verified_ai4i_bundle(tmp_path)
    assert not marker.exists()


@pytest.mark.parametrize(
    "pointer",
    ["../../outside", "..", ".", "a/../../outside", "..\\..\\outside", "v1\x00", "", "x" * 400],
    ids=["parent", "dotdot", "dot", "nested", "backslash", "nul", "empty", "huge"],
)
def test_current_cannot_escape_the_model_directory(
    tmp_path: Path, marker: Path, pointer: str
) -> None:
    models = tmp_path / "models"
    plant(tmp_path / "outside", marker, {"schema_version": 2})
    point_current(models, pointer)
    with pytest.raises(ModelUnavailableError):
        load_bundle(models, MODEL)
    assert not marker.exists()


def test_current_cannot_name_an_absolute_path(tmp_path: Path, marker: Path) -> None:
    models = tmp_path / "models"
    outside = tmp_path / "outside"
    plant(outside, marker, {"schema_version": 2})
    point_current(models, str(outside.resolve()))
    with pytest.raises(ModelUnavailableError):
        load_bundle(models, MODEL)
    assert not marker.exists()


def test_a_linked_version_directory_is_refused(tmp_path: Path, marker: Path) -> None:
    models = tmp_path / "models"
    outside = tmp_path / "outside"
    plant(outside, marker, {"schema_version": 2})
    point_current(models, VERSION)
    link = models / MODEL / VERSION
    if os.name == "nt":  # a directory junction needs no special privilege on Windows
        import _winapi

        _winapi.CreateJunction(str(outside), str(link))
    else:
        link.symlink_to(outside, target_is_directory=True)
    with pytest.raises(ModelUnavailableError):
        load_bundle(models, MODEL)
    assert not marker.exists()


# ------------------------------------------------------------------ authenticity
KEY = b"k" * 32
OTHER_KEY = b"o" * 32


def artifact(directory: Path, value: object) -> str:
    """Write a benign pickle and return its digest."""
    directory.mkdir(parents=True, exist_ok=True)
    blob = pickle.dumps(value)
    (directory / "model.joblib").write_bytes(blob)
    return hashlib.sha256(blob).hexdigest()


def load(
    directory: Path, digest: str, trust: ArtifactTrust, name: str = MODEL, version: str = "v1"
) -> Any:
    return load_signed(
        directory,
        "model.joblib",
        model_name=name,
        version=version,
        expected_sha256=digest,
        trust=trust,
    )


def signed(directory: Path, value: object, key: bytes = KEY) -> str:
    digest = artifact(directory, value)
    assert write_signature(directory / "model.joblib", MODEL, "v1", ArtifactTrust(key))
    return digest


def test_a_correctly_signed_artifact_loads(tmp_path: Path) -> None:
    digest = signed(tmp_path / "m", {"threshold": 3})
    assert load(tmp_path / "m", digest, ArtifactTrust(KEY)) == {"threshold": 3}


@pytest.mark.parametrize(
    ("trust", "name", "version"),
    [
        (ArtifactTrust(OTHER_KEY), MODEL, "v1"),
        (ArtifactTrust(KEY), "another-model", "v1"),
        (ArtifactTrust(KEY), MODEL, "v2"),
        (ArtifactTrust(None), MODEL, "v1"),
    ],
    ids=["wrong_key", "replayed_to_another_model", "replayed_to_another_version", "no_key"],
)
def test_a_signature_is_bound_to_key_model_and_version(
    tmp_path: Path, marker: Path, trust: ArtifactTrust, name: str, version: str
) -> None:
    digest = signed(tmp_path / "m", Hostile(marker))
    with pytest.raises(ArtifactError):
        load(tmp_path / "m", digest, trust, name, version)
    assert not marker.exists()


def test_replaced_bytes_with_a_matching_hash_but_stale_signature_are_refused(
    tmp_path: Path, marker: Path
) -> None:
    signed(tmp_path / "m", {"honest": True})
    swapped = artifact(tmp_path / "m", Hostile(marker))  # attacker also fixes the card hash
    with pytest.raises(ArtifactError, match="signature"):
        load(tmp_path / "m", swapped, ArtifactTrust(KEY))
    assert not marker.exists()


def test_unsigned_loading_needs_the_explicit_development_flag(tmp_path: Path) -> None:
    digest = artifact(tmp_path / "m", [1, 2])
    with pytest.raises(ArtifactError, match="no model signing key"):
        load(tmp_path / "m", digest, ArtifactTrust(None))
    assert load(tmp_path / "m", digest, ArtifactTrust(None, allow_unsigned=True)) == [1, 2]


def test_the_flag_never_overrides_a_configured_key(tmp_path: Path, marker: Path) -> None:
    digest = artifact(tmp_path / "m", Hostile(marker))
    with pytest.raises(ArtifactError, match="not signed"):
        load(tmp_path / "m", digest, ArtifactTrust(KEY, allow_unsigned=True))
    assert not marker.exists()


def test_production_configuration_rejects_unsigned_models_and_short_keys() -> None:
    with pytest.raises(ValueError, match="not permitted in production"):
        Settings(environment="production", allow_unsigned_models=True)
    with pytest.raises(ValueError, match="at least 32 bytes"):
        Settings(model_signing_key=SecretStr("too-short"))


def test_the_key_is_never_printed() -> None:
    trust = trust_from_settings()
    assert trust.key == TEST_MODEL_KEY.encode()
    assert TEST_MODEL_KEY not in repr(trust)
    assert TEST_MODEL_KEY not in repr(Settings())
