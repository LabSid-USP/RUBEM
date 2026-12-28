"""The population and search settings needed to restart differential evolution."""

import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .._formulation import FORMULATION
from .parameters import DecisionSpace


def file_digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


@dataclass
class PopulationCheckpoint:
    generation: int
    members: np.ndarray
    settings: dict[str, Any]
    inputs: dict[str, Any]
    efficiency_history: list[float]
    record_digests: dict[str, str]
    discarded_probes: list[str]

    @classmethod
    def read(
        cls,
        path: Path,
        space: DecisionSpace,
        provenance_digest: str,
        *,
        legacy_ignored_stations: bool = False,
    ) -> "PopulationCheckpoint":
        """Reject incomplete checkpoints before SciPy can clip or replace their members."""
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
            if document["provenance_sha256"] != provenance_digest:
                raise ValueError(
                    "checkpoint belongs to a different calibration (provenance mismatch)"
                )
            if not isinstance(document["settings"], dict):
                raise ValueError("invalid settings")
            formulation = document["settings"].get("formulation")
            if formulation is not None and type(formulation) is not int:
                raise ValueError("invalid model formulation")
            if formulation != FORMULATION:
                found = f"model formulation {formulation}"
                if formulation is None:
                    found = "no model formulation"
                raise ValueError(
                    f"its scores were computed with {found}, and this version of RUBEM "
                    f"simulates with model formulation {FORMULATION}, so they cannot be "
                    "compared with new ones. Start a new calibration in another run directory."
                )
            generation = document["generation"]
            settings = document["settings"]
            for key in ("seed", "maxiter"):
                if type(settings[key]) is not int or settings[key] < 0:
                    raise ValueError(f"invalid {key}")
            if type(generation) is not int or not 1 <= generation <= settings["maxiter"]:
                raise ValueError("invalid generation")
            if document["free_parameters"] != list(space.free_names):
                raise ValueError("free parameters differ from the checkpoint")
            members = np.asarray(document["members"], dtype=float)
            if members.ndim != 2 or members.shape[1] != space.dimension or len(members) < 5:
                raise ValueError("invalid population shape")
            if not np.isfinite(members).all():
                raise ValueError("invalid population values")
            energies = document["energies"]
            if len(energies) != len(members) or any(
                energy is not None and not math.isfinite(energy) for energy in energies
            ):
                raise ValueError("invalid population energies")
            # Checkpoints predating selectable efficiencies always optimized NSE.
            settings.setdefault("efficiency", "nse")
            # Older runs implicitly omitted observation-defined gaps in the objective.
            # Preflight requires explicit consent to continue such a run today.
            settings.setdefault("allow_undefined_stations", legacy_ignored_stations)
            history = document[f"{settings['efficiency']}_history"]
            if len(history) > settings["stall_generations"] or not all(map(math.isfinite, history)):
                raise ValueError("invalid stall history")
            digests = document["record_digests"]
            if not isinstance(digests, dict) or len(digests) != document["record_count"]:
                raise ValueError("invalid evaluation record index")
            discarded = document["discarded_probes"]
            if not isinstance(discarded, list) or any(key not in digests for key in discarded):
                raise ValueError("invalid polishing history")
            return cls(
                generation, members, settings, document["inputs"], history, digests, discarded
            )
        except (KeyError, TypeError, ValueError, OverflowError) as error:
            raise ValueError(f"Invalid population checkpoint {path}: {error}") from error

    def check_settings(self, settings: dict[str, Any], inputs: dict[str, Any]) -> None:
        """Validate search settings and input contents independently of their location."""
        # A setting only the checkpoint holds is an option this version cannot reproduce.
        for name in [*settings, *(self.settings.keys() - settings.keys())]:
            if name not in ("maxiter", "workers", "temp_dir") and (
                name not in self.settings
                or name not in settings
                or self.settings[name] != settings[name]
            ):
                raise ValueError(f"Cannot resume: {name} differs from the population checkpoint.")
        if not isinstance(self.inputs, dict) or any(
            not isinstance(self.inputs.get(name), dict)
            or self.inputs[name].get("sha256") != entry["sha256"]
            for name, entry in inputs.items()
        ):
            raise ValueError(
                "Cannot resume: configuration or observed series differs from the checkpoint."
            )
        if settings["maxiter"] <= self.generation:
            raise ValueError(
                f"Cannot resume: increase maxiter above saved generation {self.generation}."
            )
        # SciPy's scaling from the unit interval can round an endpoint by a few ulps.
        lower, upper = np.asarray(list(settings["bounds"].values())).T
        tolerance = np.finfo(float).eps * np.maximum(abs(lower), abs(upper))
        if np.any(self.members < lower - tolerance) or np.any(self.members > upper + tolerance):
            raise ValueError("Cannot resume: checkpoint members fall outside the search bounds.")
