"""Version of the model formulation, the equations that turn inputs into simulated values.

A calibration scores each candidate with a simulation. A search resumed after a
change to the formulation would compare scores computed by two different models,
so the search settings saved in the population checkpoint record this number,
and a resume refuses a checkpoint that does not carry the same one. As a
setting, it is also refused by versions of RUBEM that predate it.

Increase it with every change that alters simulated values for the same inputs:

1. Terrain slope of equation S9 in percent, in metres on a grid in degrees (#413).
"""

FORMULATION = 1
