"""Automatic calibration of the model parameters against observed streamflow.

The package holds the objective function (mean efficiency over the sample
stations), the decision vector of the free calibration parameters, the
worker that evaluates one candidate, and the runner that drives SciPy's
differential evolution.

Importing this package does not import SciPy: the optional dependency is
imported inside the functions that need it, so that reading a series or
computing an efficiency works in an installation without the
``rubem[calibration]`` extra.
"""

from enum import StrEnum


class InitMethod(StrEnum):
    """Initial populations the differential evolution can be started from."""

    sobol = "sobol"
    latinhypercube = "latinhypercube"
    halton = "halton"
    random = "random"


class Efficiency(StrEnum):
    """Efficiency averaged across the selected calibration stations."""

    nse = "nse"
    kge = "kge"
    kge_prime = "kge-prime"
