# Proposal: documentation updates for the daily time step

Status: **proposal, not applied**. The pages under `doc/source` still describe
the monthly time step only. The changes below are meant to be applied after
the daily formulation has been validated by the project's scientific
reviewers; until then the daily mode is documented only in the code
(docstrings) and in the commit messages of the series that introduced it.

The daily mode is selected in configuration format 1.0 with
`simulation_period.time_step = "daily"`; without the key the model is monthly,
exactly as before. Throughout the documentation, quantities written today as
"per month" are really "per time step", and should be described that way.

## doc/source/overview.rst

| Where | Today | Suggested change |
| --- | --- | --- |
| Model features (line 28) | "Distributed monthly step model" | "Distributed model with a monthly (default) or daily time step" |
| Interception symbols (lines 99-100) | `P_m` total monthly precipitation; `d_P` number of rainy days in the month | `P` precipitation of the step (mm/month or mm/day); `d_P` number of rain events in the step: the rainy days of the month in monthly mode, 1 in daily mode |
| Interception (after equation S17) | - | Add a note: for a large `P` the interception tends to `alpha_V * alpha * LAI * d_P`, the canopy storage capacity times the number of events (Rutter et al., 1971; Gash, 1979); with `d_P = 1` the equation is the single-event form |
| Surface runoff (line 264) | "The monthly calculation of surface runoff..." | "The surface runoff of each time step..." |
| Runoff coefficient (line 333) | `P_MD` in mm day-1 month-1 | `P_MD` in mm/day in both modes: `P/d_P` in monthly mode, the rainfall of the day in daily mode; a dry day gives `C_SR = 0` |
| Lateral flow and recharge (lines 390, 409) | `K_R` in mm/month | `K_R` in mm per time step (mm/month or mm/day); not converted by the model |
| Baseflow (around line 418) | - | Add: `alpha_GW` is per time step; the memory of the baseflow is `1/alpha_GW` steps (months or days) |
| Discharge (S35 and line 547) | "The model operates on a monthly basis"; denominator "days * 24 * 3600" | "The model operates on monthly or daily steps"; the denominator is the length of the step in seconds: the days of the month times 86 400 s in monthly mode, 86 400 s in daily mode; `x` is a filter per step (time constant `-1/ln(x)` steps) |
| Open water and impervious notes (lines 222-260) | time step wording already | Add: in daily mode the open water cap is the rainfall of the day (no evaporation on a dry day from a cell fully covered by water), and `I_I` is the storage of one rainy day |

## doc/source/fileformats.rst

| Where | Today | Suggested change |
| --- | --- | --- |
| ETp and rainfall series (lines 78, 83, 108, 113) | Unit mm/month; "Each month of the historical series corresponds to a file" | Unit mm per time step (mm/month or mm/day); "Each time step of the series corresponds to a file"; in daily mode the ETp must be a daily series (for example Penman-Monteith from daily weather data, FAO-56), not a monthly value divided by the days of the month |
| Map-series notes (lines 93, 123, 151, 183, 214) | "100 monthly time-steps, 100 maps" | "100 time steps (months or days), 100 maps" |
| NDVI and Kp series (lines 141, 173) | "Each month..." | "Each time step..."; a monthly set of twelve rasters can also be used in daily mode, each day reading the raster of its month |
| Monthly Rainy Days table (lines 298-315) | required | Required for the monthly time step only; in daily mode the table is not read (`d_P = 1`) and may be left out; when given, it must exist but its content is not checked and a warning says it is ignored |
| Saturated hydraulic conductivity table (line 473) | mm/month | mm per time step (mm/month or mm/day); the conversion is the user's: in RUBEM `LF + REC = K_R (TU_R/TU_SAT)^2` drains any moisture, so a saturated conductivity taken from another model is not necessarily the RUBEM `K_R` |
| Format 1.0 dated series | "whole months" | Bounds cover whole months in monthly mode and single days in daily mode |

## doc/source/userguide.rst

| Where | Today | Suggested change |
| --- | --- | --- |
| Start, end and alignment dates (lines 178-228) | day, month and year; the day is ignored | In monthly mode the day is ignored; in daily mode the day counts and `finish` is the last simulated day |
| Format 1.0 `simulation_period` | - | Document the `time_step` key ("monthly", default, or "daily"); the legacy format is always monthly and `config migrate`/`to_legacy` refuse a daily configuration |
| Saturated hydraulic conductivity (line 262) | [mm/month] | [mm per time step] |
| Initial baseflow and baseflow limit (lines 341, 370) | "t - Number of seconds in a month (86,400s)" | "t - number of seconds in the time step (days of the month times 86 400 s in monthly mode; 86 400 s in daily mode)"; 86 400 s is one day, not a month, so the current text is wrong for the monthly mode |
| Monthly rainfall and ETp (lines 682, 698) | "Monthly Rainfall", "Monthly Potential Evapotranspiration" | "Rainfall", "Potential evapotranspiration", per time step |
| Monthly Rainy Days (lines 730-739) | mandatory | Mandatory for the monthly time step only |
| RCD guidance (line 787) | "rainy days/month" | Keep the guidance, noting that `P_MD` is a daily depth in both modes, so the range of RCD does not change with the time step |
| Calibration parameters (`alpha`, `alpha_gw`, `x`) and `i_imp` | - | State that `alpha_gw`, `x` and `i_imp` are per time step and are not converted; parameters calibrated on monthly steps (notably `alpha`, `alpha_gw` and `x`) must be recalibrated for daily runs |

## doc/source/calibration.rst

| Where | Today | Suggested change |
| --- | --- | --- |
| "A time step is a month" (lines 871-876) | the model computes a monthly balance | "A time step is a month or a day", following `simulation_period.time_step`; `--spinup-steps` drops the steps numbered up to its value, numbered from the alignment date: in daily mode the forcing often starts before the calibrated period, so to drop the first `N` days of a run that starts at step `F` the value is `F + N - 1` |
| Cost of an evaluation (lines 909-910) | 228 monthly steps, about half a minute | Add that a daily run has about 30 times more steps, and its evaluations cost accordingly more |

## doc/source/changelog.rst

Add an entry for the daily time step: the `simulation_period.time_step` key,
`d_P = 1` in the interception and the runoff coefficient, the optional rainy
days table in daily mode, the step length in seconds in the discharge, and the
parameters that are per time step (`K_R`, `alpha_gw`, `x`, `i_imp`,
`bfw_ini`).

## Pages without changes

`doc/source/datasets.rst` and `doc/source/tutorials.rst` describe monthly
datasets and stay as they are; a daily dataset would be documented when one
is published.

## References

- Mello Junior, A. V. et al. (2022). Rainfall Runoff Balance Enhanced Model
  Applied to Tropical Hydrology. Water, 14(12), 1958.
  https://doi.org/10.3390/w14121958
- Rutter, A. J.; Kershaw, K. A.; Robins, P. C.; Morton, A. J. (1971). A
  predictive model of rainfall interception in forests, 1. Agricultural
  Meteorology, 9, 367-384.
- Gash, J. H. C. (1979). An analytical model of rainfall interception by
  forests. Quarterly Journal of the Royal Meteorological Society, 105(443),
  43-55. https://doi.org/10.1002/qj.49710544304
- Allen, R. G.; Pereira, L. S.; Raes, D.; Smith, M. (1998). Crop
  evapotranspiration. FAO Irrigation and Drainage Paper 56. Rome: FAO.
- Terink, W. et al. (2015). SPHY v2.0: Spatial Processes in HYdrology.
  Geoscientific Model Development, 8(7), 2009-2034.
  https://doi.org/10.5194/gmd-8-2009-2015
