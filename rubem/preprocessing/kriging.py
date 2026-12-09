# coding=utf-8
# RUBEM is a distributed hydrological model to calculate monthly
# flows with changes in land use over time.
# Copyright (C) 2020-2024 LabSid PHA EPUSP

# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.

# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
#
# Contact: rubem.hydrological@labsid.eng.br

"""Interpolation method for generated meteorological forcing maps series.

Deprecated: use ``rubem preprocess krige`` or :mod:`rubem.preprocessing.kriging_series`.
This module is kept for one minor release.
"""

import warnings

warnings.warn(
    "rubem.preprocessing.kriging is deprecated; use rubem.preprocessing.kriging_series.",
    DeprecationWarning,
    stacklevel=2,
)

import errno
import os
import stat

import numpy as np
import pykrige.kriging_tools as kt
import skgstat as skg
from osgeo import gdal
from pcraster import *
from pcraster.framework import *
from pykrige.ok import OrdinaryKriging


def _resolve_directory(path):
    """Return the real path of a directory, raising the error ``os.chdir(path)`` raises.

    :raises OSError: The error of ``os.stat(path)`` if the path cannot be reached.
    :raises NotADirectoryError: If the path is not a directory.
    :raises PermissionError: If the process may not search the directory.
    """
    path = os.fspath(path)
    if not stat.S_ISDIR(os.stat(path).st_mode):
        raise NotADirectoryError(errno.ENOTDIR, os.strerror(errno.ENOTDIR), path)
    # os.chdir() checks the effective ids; os.access() checks the real ones by default.
    if not os.access(path, os.X_OK, effective_ids=os.access in os.supports_effective_ids):
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), path)
    return os.path.realpath(path)


class Krige_Interpolation(DynamicModel):
    def __init__(self, path, demMap, CSV):
        """Variable interpolation using the kriging method.

        :param Path: Directory containing the files.
        :Path type: str

        :param demMap: Path to Digital Elevetion Model (DEM) .map format
        :demMap  type: str

        :param CSV: Path to data
        :type CSV: str


        """

        DynamicModel.__init__(self)
        setclone(demMap)
        self.src_ds = demMap
        self.rain_file = CSV
        self.Files_path = path

    def initial(self):
        """Prepare the set of input variables to run the timestep 1"""
        # Get geometry data from raster
        ds = gdal.Open(self.src_ds)
        ulx, xres, xskew, uly, yskew, yres = ds.GetGeoTransform()
        lrx = ulx + (ds.RasterXSize * xres)
        lry = uly + (ds.RasterYSize * yres)
        self.gridx = np.arange(ulx + (xres / 2), lrx, xres)
        self.gridy = np.arange(lry + (-yres / 2), uly, -yres)
        # Resolve the directory once: the time steps neither depend on the caller's
        # working directory nor start from a path that is not a directory.
        self._directory = _resolve_directory(self.Files_path)

        # User must define Number of lags (depends on the number of stations)
        self.n_lags = 25

    def dynamic(self):
        """Return tss files with interpolate variable using krigging method

        :returns: tss files interpolated
        :rtype:PCRaster MAP Series"""

        x = self.currentTimeStep() + 1
        # A relative station file is read from the output directory.
        rain_data = np.genfromtxt(os.path.join(self._directory, self.rain_file), delimiter=";")
        values = rain_data[:, x]
        result = np.all(values == values[0])
        if result:
            self.z1 = np.full((self.gridy.size, self.gridx.size), values[0])
        else:
            self.V = skg.Variogram(
                coordinates=(np.array([rain_data[:, 0], rain_data[:, 1]]).T),
                values=rain_data[:, x],
                bin_func="uniform",
                n_lags=self.n_lags,
            )
            OK = OrdinaryKriging(
                rain_data[:, 0],
                rain_data[:, 1],
                rain_data[:, x],
                variogram_model="spherical",
                variogram_parameters=[
                    (self.V.parameters[1]),
                    (self.V.parameters[0]),
                    (self.V.parameters[2]),
                ],
                verbose=False,
                nlags=self.n_lags,
                weight=True,
                enable_plotting=False,
                coordinates_type="geographic",
            )
            self.z, ss = OK.execute("grid", self.gridx, (np.flip(self.gridy, axis=0)))
            self.z1 = np.where(self.z < 0, 0, self.z)

        self.rain = numpy2pcr(Scalar, self.z1, -999)

        # Second argument correspond to files prefix (e.g. 'prec','etp','kp')
        self.report(self.rain, os.path.join(self._directory, "prec"))


def main(output_dir, dem, stations, timesteps):
    """Run the example and display elapsed time."""
    from time import perf_counter

    start = perf_counter()
    model = Krige_Interpolation(output_dir, dem, stations)
    DynamicFramework(model, timesteps).run()
    print(f"Elapsed time: {perf_counter() - start} seconds")


if __name__ == "__main__":
    # Example invocation; edit the paths before running the module directly.
    # Number of timesteps must to be <= csv columns data
    nrOfTimeSteps = 20
    main(
        "/path/for/output/files/",
        "/path/and/filename/dem.map",
        "/path/and/filename/CSV/file/data.csv",
        nrOfTimeSteps,
    )
