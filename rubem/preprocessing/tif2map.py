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

"""Common file conversion to generate input data used by RUBEM.

Deprecated: use ``rubem preprocess tif2map``
or :mod:`rubem.preprocessing.conversions`. This module is kept for one minor release.
"""

import warnings

warnings.warn(
    "rubem.preprocessing.tif2map is deprecated; use rubem.preprocessing.conversions.",
    DeprecationWarning,
    stacklevel=2,
)

import errno
import glob
import logging
import os

from osgeo import gdal

logger = logging.getLogger(__name__)


def tif2map(Tifs_Dir):
    """Convert *.tif to *.map

    :param Tifs_Dir: Directory containing the files.
    :Tifs_Dir type: str

    :returns: files in .map format
    :rtype:*.map

    """

    raster_path = os.path.realpath(Tifs_Dir, strict=True)
    if not os.path.isdir(raster_path):
        raise NotADirectoryError(errno.ENOTDIR, os.strerror(errno.ENOTDIR), Tifs_Dir)

    # files
    Raster_files = glob.glob(os.path.join(raster_path, "*.tif"))

    # Type output data --- options: gdal.GDT_Byte= BOOLEAN ; gdal.GDT_Int32= NOMINAL ; gdal.GDT_Float32=SCALAR
    outputType = gdal.GDT_Int32

    for raster_file in Raster_files:
        logger.info("Converting %s", raster_file)
        ## convert to PCRaster file format
        out_map = gdal.Translate(
            raster_file[:-4] + ".map",
            raster_file,
            format="PCraster",
            outputType=outputType,
        )

    return out_map


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    # Example invocation; edit the paths before running the module directly.
    tif2map("/path/to/files/to/be/converted")
