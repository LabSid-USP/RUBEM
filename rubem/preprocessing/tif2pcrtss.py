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

"""Common file conversion functionality used by RUBEM.

Deprecated: use ``rubem preprocess tif2mapseries``
or :mod:`rubem.preprocessing.conversions`. This module is kept for one minor release.
"""

import warnings

warnings.warn(
    "rubem.preprocessing.tif2pcrtss is deprecated; use rubem.preprocessing.conversions.",
    DeprecationWarning,
    stacklevel=2,
)

import errno
import glob
import os
import stat

import numpy as np
from osgeo import gdal
from pcraster import *
from pcraster.framework import *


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


class Tif2pcrTss(DynamicModel):
    def __init__(self, Path, Name_prefix, CloneMap):
        """Convert *.tif to PCRaster MAP Series.

        :param Path: Directory containing the files.
        :Path type: str

        :param Name_prefix: Prefix for name maps files.
        :type Name_prefix: str

        :param CloneMap: Path to clone file with resolution and size desired
        :CloneMap  type: str


        """
        DynamicModel.__init__(self)
        setclone(CloneMap)

        # folders containing files to read
        self.Raster_path = Path
        self.file_name = Name_prefix

    def initial(self):
        """Prepare the set of input variables to run the timestep 1"""

        # Resolve the directory once: the time steps neither depend on the caller's
        # working directory nor start from a path that is not a directory.
        self._directory = _resolve_directory(self.Raster_path)
        # files
        self.Raster_files = glob.glob(os.path.join(glob.escape(self._directory), "*.tif"))

    def dynamic(self):
        """Return PCRaster MAP Series files from .tif format files

        :returns: File in tss format
        :rtype: PCRaster MAP Series
        """
        # Run raster list to generate Tss
        t = int(self.currentStep)

        # Read as array
        file = gdal.Open(self.Raster_files[t - 1])
        file_array = np.array(file.GetRasterBand(1).ReadAsArray())

        pcr_file = numpy2pcr(Scalar, file_array, -999)

        self.report(pcr_file, os.path.join(self._directory, self.file_name))


if __name__ == "__main__":
    # Example invocation; edit the paths before running the module directly.
    # Number of timesteps must match to number of files
    nrOfTimeSteps = 8
    myModel = Tif2pcrTss("/path/to/files/to/be/converted", "prefix", "/path/to/clone.map")
    dynamicModel = DynamicFramework(myModel, nrOfTimeSteps)
    dynamicModel.run()
