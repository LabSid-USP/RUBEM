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

import numpy as np
from osgeo import gdal
from pcraster import *
from pcraster.framework import *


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

        # Reject a missing path or a regular file before the first time step.
        if not os.path.isdir(self.Raster_path):
            if os.path.exists(self.Raster_path):
                raise NotADirectoryError(
                    errno.ENOTDIR, os.strerror(errno.ENOTDIR), self.Raster_path
                )
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), self.Raster_path)
        # files
        self.Raster_files = glob.glob(os.path.join(self.Raster_path, "*.tif"))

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

        self.report(pcr_file, os.path.join(self.Raster_path, self.file_name))


if __name__ == "__main__":
    # Example invocation; edit the paths before running the module directly.
    # Number of timesteps must match to number of files
    nrOfTimeSteps = 8
    myModel = Tif2pcrTss("/path/to/files/to/be/converted", "prefix", "/path/to/clone.map")
    dynamicModel = DynamicFramework(myModel, nrOfTimeSteps)
    dynamicModel.run()
