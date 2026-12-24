"""The forecast models that were registered, and which of them is the champion.

They live beside the tables in the store folder, so a promotion is one commit in the `data` branch:

    models/registry.json          the champion's version, and one record per version
    models/price_forecast-1.joblib

A model file is a pickle, so it is loaded only when its SHA-256 is the one in the registry.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path

NAME = "price_forecast"


class RegistryError(RuntimeError):
    """No champion, or a model file that is not the registered one."""


@dataclass(frozen=True)
class Champion:
    version: str
    kind: str  # "boosted" or "ets"
    trained_to: dt.date
    fitted: object


def _path(root: Path) -> Path:
    return root / "models" / "registry.json"


def read(root: Path) -> dict:
    p = _path(root)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"name": NAME, "champion": None, "versions": {}}


def champion(root: Path) -> Champion:
    import joblib

    reg = read(root)
    version = reg["champion"]
    if version is None:
        raise RegistryError(f"no champion in {_path(root)}. Run `python -m fuelmon.train`")
    record = reg["versions"][version]
    file = root / "models" / record["file"]
    if hashlib.sha256(file.read_bytes()).hexdigest() != record["sha256"]:
        raise RegistryError(f"{file} is not the file that was registered as version {version}")
    return Champion(version, record["kind"], dt.date.fromisoformat(record["trained_to"]), joblib.load(file))


def register(root: Path, fitted, kind: str, trained_to: str, metrics: dict, promote: bool) -> str:
    """Save a model as the next version. It becomes the champion when `promote` is set or when there is none yet."""
    import joblib
    import sklearn

    reg = read(root)
    version = str(max((int(v) for v in reg["versions"]), default=0) + 1)
    file = root / "models" / f"{NAME}-{version}.joblib"
    file.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(fitted, file, compress=3)
    reg["versions"][version] = {
        "file": file.name, "sha256": hashlib.sha256(file.read_bytes()).hexdigest(), "kind": kind,
        "trained_to": trained_to, "registered_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "code_commit": os.environ.get("GITHUB_SHA", "local"), "sklearn": sklearn.__version__, "metrics": metrics,
    }
    if promote or reg["champion"] is None:
        reg["champion"] = version
    tmp = _path(root).with_suffix(".tmp")
    tmp.write_text(json.dumps(reg, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, _path(root))
    return version
