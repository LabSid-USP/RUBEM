"""Channel routing by kinematic wave, in daily mode only.

Without routing, the discharge of every cell is the instantaneous sum
(``accuflux``) of the depth of the whole upstream area, smoothed by the ``x``
filter (S35). With routing, the network is split in two parts:

- hillslope: the cells outside the channel; the depth is accumulated along the
  LDD down to the first channel cell and smoothed by the ``x`` filter, as
  before;
- channel: the cells where the width raster is greater than zero; the
  discharge is propagated by the kinematic wave (``pcraster.kinematic``), with
  the section A = alpha Q^beta, beta = 0.6 and alpha = (n P^(2/3) / sqrt(S))^beta,
  in ``sub_steps`` sub-steps per day, and with the channel discharge carried
  from one day to the next.

The rasters are in the units of the Manning equation: width in m, slope in
m/m, Manning roughness n per class (``class n`` table).
"""

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .._paths import as_path

#: Sub-steps per day when the configuration does not say: one per hour.
DEFAULT_SUB_STEPS = 24


class ChannelRouting(BaseModel):
    """The channel routing inputs.

    :param width: Raster of the channel width [m]. The cells with a value
        greater than zero form the channel; the others are hillslope.
    :param manning_classes: Nominal raster with the roughness class of every
        channel cell.
    :param manning_table: ``class n`` table with the Manning n of every class.
    :param slope: Raster of the channel slope [m/m].
    :param sub_steps: Number of kinematic wave sub-steps per day.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    width: str
    manning_classes: str
    manning_table: str
    slope: str
    sub_steps: int = Field(default=DEFAULT_SUB_STEPS, ge=1)

    @field_validator("width", "manning_classes", "manning_table", "slope", mode="before")
    @classmethod
    def _normalise(cls, value):
        return str(as_path(value))
