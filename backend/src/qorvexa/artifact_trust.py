"""The only path by which a runtime model file may be deserialized.

``joblib`` is pickle: loading a file runs whatever code it describes. A hash stored *beside* the
file detects corruption only, because whoever can replace the file can replace the hash. So before
any byte is deserialized:

1. every path component taken from data (``CURRENT``, version names) must be a plain name that
   stays inside its parent, and nothing on the way may be a symlink or junction;
2. the file is read **once**, and exactly those bytes are verified and then loaded (no re-open);
3. those bytes must carry an HMAC-SHA256 signature, made with a key that is configured outside
   the artifact store, over the model name, the version and the bytes' digest.

Without a configured key nothing is loaded, unless ``allow_unsigned_models`` is set explicitly,
which production configuration rejects. Remaining limit: a signature proves who produced a
pickle, not that it is harmless; whoever holds the key can still sign hostile code.
"""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import joblib

from qorvexa.config import Settings, get_settings

SIGNATURE_SUFFIX: Final = ".sig"
MIN_KEY_BYTES: Final = 32
_NAME: Final = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
_POINTER_MAX_BYTES: Final = 256


class ArtifactError(RuntimeError):
    """The artifact is not safe to load. The message never includes file contents or keys."""


@dataclass(frozen=True)
class ArtifactTrust:
    key: bytes | None
    allow_unsigned: bool = False

    def __repr__(self) -> str:  # never print the key
        return f"ArtifactTrust(key={'set' if self.key else None}, unsigned={self.allow_unsigned})"


def trust_from_settings(settings: Settings | None = None) -> ArtifactTrust:
    settings = settings or get_settings()
    secret = settings.model_signing_key
    return ArtifactTrust(
        None if secret is None else secret.get_secret_value().encode("utf-8"),
        settings.allow_unsigned_models,
    )


def _is_link(path: Path) -> bool:
    return path.is_symlink() or os.path.isjunction(path)


def plain_name(name: str) -> str:
    """``name`` if it is a single ordinary path component, else an error."""
    if not _NAME.fullmatch(name) or name.endswith("."):
        raise ArtifactError("not a plain artifact name")
    return name


def child(parent: Path, name: str, *, directory: bool = False) -> Path:
    """The existing file (or directory) ``name`` directly inside ``parent``, never via a link."""
    path = parent / plain_name(name)
    if _is_link(path):
        raise ArtifactError(f"{name} is a link")
    if not (path.is_dir() if directory else path.is_file()):
        raise ArtifactError(f"{name} is missing")
    if path.resolve().parent != parent.resolve():
        raise ArtifactError(f"{name} escapes its directory")
    return path


def current_version(model_root: Path) -> str:
    """The version named by ``CURRENT``, validated as a plain name."""
    pointer = child(model_root, "CURRENT")
    with pointer.open("rb") as handle:
        raw = handle.read(_POINTER_MAX_BYTES + 1)
    if len(raw) > _POINTER_MAX_BYTES:
        raise ArtifactError("CURRENT is too large")
    try:
        text = raw.decode("utf-8").strip()
    except UnicodeDecodeError as exc:
        raise ArtifactError("CURRENT is not text") from exc
    return plain_name(text)


def sign(key: bytes, model_name: str, version: str, data: bytes) -> str:
    if len(key) < MIN_KEY_BYTES:
        raise ArtifactError(f"signing key must be at least {MIN_KEY_BYTES} bytes")
    message = json.dumps(
        {
            "format": "qorvexa-artifact-signature/1",
            "model_name": model_name,
            "model_version": version,
            "sha256": hashlib.sha256(data).hexdigest(),
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def write_signature(artifact: Path, model_name: str, version: str, trust: ArtifactTrust) -> bool:
    """Producer side: sign ``artifact`` when a key is configured. Returns whether it signed."""
    target = artifact.with_name(artifact.name + SIGNATURE_SUFFIX)
    if trust.key is None:
        target.unlink(missing_ok=True)  # never leave a signature of older bytes behind
        return False
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_text(sign(trust.key, model_name, version, artifact.read_bytes()), "ascii")
    os.replace(temporary, target)
    return True


def load_signed(
    directory: Path,
    filename: str,
    *,
    model_name: str,
    version: str,
    expected_sha256: object,
    trust: ArtifactTrust,
) -> Any:
    """Verify, then deserialize, the exact bytes of ``directory/filename``."""
    data = child(directory, filename).read_bytes()
    if hashlib.sha256(data).hexdigest() != expected_sha256:
        raise ArtifactError("integrity check failed")
    if trust.key is None:
        if not trust.allow_unsigned:
            raise ArtifactError("no model signing key is configured")
    else:
        try:
            signature = child(directory, filename + SIGNATURE_SUFFIX).read_bytes()
        except ArtifactError as exc:
            raise ArtifactError("the artifact is not signed") from exc
        expected = sign(trust.key, model_name, version, data).encode("ascii")
        if not hmac.compare_digest(signature.strip(), expected):
            raise ArtifactError("signature check failed")
    return joblib.load(io.BytesIO(data))
