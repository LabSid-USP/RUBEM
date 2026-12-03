Data Pre-processing
===================

RUBEM model applications require data input at a specific format and quantity. This manual provides the steps for using the preprocessing scripts to prepare model data for the RUBEM model. The scripts described here are available in the `RUBEM repository on GitHub <https://github.com/LabSid-USP/RUBEM>`__. We recommend that you use a specific Conda environment for this step.

Conda Environment
------------------

A conda environment is used to run the scripts available for preprocessing. A :file:`conda_env.yml` file is available for creating the environment with necessary libraries and packages for running all scripts. For more details see the `related documentation. <https://conda.io/projects/conda/en/latest/user-guide/tasks/manage-environments.html#creating-an-environment-from-an-environment-yml-file>`__

Use the terminal or an Anaconda Prompt for the following steps:

1. Create the environment from the environment.yml file:

.. code-block:: console

    conda env create -f conda_env.yml

Activate the new environment:

.. code-block:: console

    conda activate myenv

Verify that the new environment was installed correctly:

.. code-block:: console

    conda env list

Available Scripts
------------------

TIFF/GeoTIFF to PCRaster Map File Format
````````````````````````````````````````

The function of the script allows to convert a file in format :file:`.tif` to a :file:`.map` file.

.. note::

    The model requires input rasters to be in PCRaster map format, each file also has to match the appropriate PCRaster value format, see :doc:`File Formats </fileformats>` for more information.

    Both ``tif2map`` and ``tif2mapseries`` preserve a valid ``-9999`` in scalar, directional, nominal, and ordinal maps. Boolean and LDD maps reject a valid ``-9999`` because it is outside their value scales. By default, declared no-data and non-finite cells become missing. Integer conversions fail if a valid cell would overflow a signed 32-bit integer or use the reserved missing value ``-2147483648``. A PCRaster map cannot store complex values, so both commands stop before writing any map if an input has a complex data type, such as ``CInt16`` or ``CFloat32``.

    When either command keeps cells equal to ``-9999`` as data, it logs the input filename and the number of such cells. If ``-9999`` means missing in your inputs, pass ``--nodata -9999`` to either command. For example, ``rubem preprocess tif2mapseries rainfall/ --prefix rain --nodata -9999`` applies that value to every GeoTIFF in the series.

    The option replaces each file's declared no-data value for this conversion, so cells equal to a different, previously declared finite value become data. Both commands report the number of these cells per file. Non-finite cells remain missing. If every cell becomes missing, the default is to stop. Use ``--all-nodata warn`` to write an empty map or ``--all-nodata skip`` to skip it.

    Every input's data type must store the value exactly. For example, ``-9999`` does not fit in an unsigned 8-bit (``Byte``) land-use layer or in a 1-bit mask, ``nan`` does not fit in any integer layer, a ``Float16`` layer would round ``-9999`` to ``-10000``, and a ``Float32`` layer would round ``0.1``. In that case, both commands stop before writing any map and name the file and its data type. Declare the no-data value in the header of each input instead, for example ``gdal_edit.py -a_nodata VALUE landuse.tif``, and run the conversion again without ``--nodata``.

For correct output file format code, change the line 55 (``outputType``) from :file:`preprocessing/tif2map.py` must be modified according to table follows:

+-------------+--------------------+
| Soutce type | Target value scale |
+=============+====================+
| GDT_Byte    | VS_BOOLEAN         |
+-------------+--------------------+
| GDT_Int32   | VS_NOMINAL         |
+-------------+--------------------+
| GDT_Float32 | VS_SCALAR          |
+-------------+--------------------+
| GDT_Float64 | VS_SCALAR          |
+-------------+--------------------+

Call the function as shown:

.. code-block:: python

    tif2map('/path/to/files/to/be/converted')

TIFF/GeoTIFF to PCRaster Tss File Format
````````````````````````````````````````

The function of the script allows to convert a series of :file:`.tif` to pcraster map-series at format :file:`*.001`, :file:`*.002` .... These maps represent the meteorological forcing map-series, that are series of input maps with the time step indicated in each filename. The filenames have a strict format with 8 characters before a dot (.), and three characters after the dot.

Call the function as shown:

.. code-block:: python

    myModel= tif2pcrTss('/path/to/tiff/series','run','/path/to/clone.map')

First argument folder must have an structure as follows:

.. code-block:: console

    +---series
    |   etp1.tif
    |   etp2.tif
    |   etp3.tif
    ...

Define second argument as "run" output files look like follow:

.. code-block:: console

    +---series
    |   run00000.001
    |   run00000.001
    |   run00000.001
    ...


Third argument must be a file in format ``VS_BOOLEAN`` :file:`.map` and ``nrOfTimeSteps`` must match the number of files to be converted (e.g. 8 files of ``etp``, ``nrOfTimeSteps = 8``).

.. note::

    A pre-existing :file:`manifest.csv` in the output directory is removed before
    any map is written, so its presence after the run means every step
    completed; a step skipped for being entirely no-data does not leave a
    stale map at its target either.

PCRaster Tss File Format to TIFF/GeoTIFF
````````````````````````````````````````

The function of the script allows to convert a series of pcraster map-series at format :file:`*.001`, :file:`*.002` ... to :file:`*.tif` file format.

Call the function as shown:

.. code-block:: python

    pcrTss2Tif('/path/to/files/to/be/converted', '/path/to/DEM.tif')

First argument folder must have an structure as follows:

.. code-block:: console

    +---series
    |   run00000.001
    |   run00000.001
    |   run00000.001
    ...

Second argument corresponds to the Digital Elevation Model in :file:`*.tif` format used to get mask coordinates, projection and driver information for the conversion.

.. note::

    When no georeference is given, every member must still share the geometry
    of the first one; the GeoTIFF files then carry no projection. If the
    requested no-data value cannot be represented by a member's data type
    (for example, the default ``-9999`` on a Boolean or LDD map), the output
    band is promoted to the smallest type that holds both the data and the
    no-data value; a fractional no-data value is rejected on an integer
    value scale. A member is also rejected if a valid cell already equals
    the no-data value, which would otherwise make it unreadable as data on
    the next read. As above, a pre-existing :file:`manifest.csv` is removed
    before any file is written.

Get Maximum and Minimum Value Map
``````````````````````````````````

This script allows you to get a map for variables as Minimum NDVI and Maximum NDVI from an historical series of files in :file:`*.tif` format. To run the script, the following variables must be set:

.. code-block:: python

    Input_path =  'Directory containing the files'
    dem_source = 'Path to Digital Elevation Model (DEM) with same resolution and size that input_path files'
    outpath_min = 'Path and name minimum output file, example=/path/ndvi_min.tif'
    outpath_max = 'Path and name maximum output file, example=/path/ndvi_max.tif'

``Input_path`` folder must have an structure as follows:

.. code-block:: console

    +---series
    |   etp1.tif
    |   etp2.tif
    |   etp3.tif
    ...

.. note::

    ``outpath_min`` and ``outpath_max`` must not resolve to the same file, or
    the maximum would silently overwrite the minimum. The computed minimum
    and maximum are also rejected if a cell with at least one valid value in
    the series already equals the requested no-data value.

Kriging Method
``````````````

The RUBEM model uses meteorological forcing variables as precipitation and evapotranspiration. In general, meteorological data is available for specific locations (stations). This script allows you to generate spatialized maps for the variable from discrete data using the kriging method.

Call the function as shown:

.. code-block:: python

    Krige_Interpolation('/path/for/output/files/','/path/and/filename/dem.map','/path/and/filename/CSV/file/data.csv')

The first argument corresponds to the folder to store the maps generated. The second argument corresponds to the Digital Elevation Model in :file:`*.tif` format used to get mask coordinates, projection and resolution for the files created.

The third argument must be a file in format :file:`*.csv`, each row corresponds to one station data. First and second columns correspond to station Longitude and Latitude, others columns contain data for each timestep. Figure below shows an example of the format of the file.

.. image:: _static/screenshots/preprocessing-1.png
   :width: 400
   :align: center
   :alt: Example of the format of the CSV file.

----------

To use this script, the following conditions must be met:

- A minimum of 3 stations data is mandatory, and every station must have its
  own coordinate: two stations sharing a coordinate are rejected even when 3
  or more stations are present, because ordinary kriging cannot invert a
  system with two identical points;
- No value data is not allowed; station coordinates and values must also be
  finite (no ``nan``/``inf``);
- Projection of station coordinates must correspond to DEM projection;
- The DEM (clone) geometry must be north-up: rotated, sheared or south-up
  grids are rejected;
- ``nrOfTimeSteps`` must be minor or equal to the number of columns data;
- The variogram model must be ``spherical``, ``exponential`` or ``gaussian``.
  For a Gaussian model, RUBEM passes seven eighths of the range fitted by
  scikit-gstat to PyKrige so interpolation uses the fitted curve. The two
  libraries use the same range for spherical and exponential models.
  For geographic coordinates, both fitting and interpolation use great-circle distances.
- No interpolated cell may equal the requested no-data value (after the
  negative-value policy is applied), or it would be read back as missing.

Class A Pan Coefficient (Kp) Series
```````````````````````````````````

The model reads the Class A pan coefficient (:math:`kp`) as an input raster
series (see :ref:`class-a-pan-coefficient-raster-series`). When that series is
not available but the climate data behind it is, ``rubem preprocess kp`` builds
it from a wind speed series and a relative humidity series, with the formula of
the model itself:

.. math::
   :nowrap:

    \[kp = 0.482 + 0.024 \cdot \ln{(B)} - 0.000376 \cdot U_2 + 0.0045 \cdot UR \]

where:

- :math:`B` – Class A pan border width, the fetch distance, between 20 and 30 m (m);
- :math:`U_2` – average wind speed at 2 m above the ground surface (m/s);
- :math:`UR` – relative humidity (%).

Call the command as shown:

.. code-block:: console

    rubem preprocess kp --wind /path/to/u2 --humidity /path/to/ur \
        --fetch 25 -o /path/to/kp --prefix kp

The two inputs are directories of GeoTIFF files (or explicit files, repeating
``--wind`` and ``--humidity``) that form two series of the same length on the
same grid. The members are paired in natural order of their file names
(``u2_2`` before ``u2_10``): the nth wind speed raster is evaluated with the
nth relative humidity raster, and one member of the :math:`kp` series is
written per pair.

The options are:

- ``--wind``: wind speed at 2 m (m/s), a directory of GeoTIFF files or a file
  (repeatable);
- ``--humidity``: relative humidity (%), a directory of GeoTIFF files or a
  file (repeatable);
- ``--fetch``: the fetch distance :math:`B` in meters, one value for the whole
  grid; a value outside the 20 to 30 m the formula was fitted for is accepted
  with a warning;
- ``--fetch-raster``: the fetch distance in meters as a raster on the geometry
  of the series, instead of ``--fetch``; exactly one of the two is required;
- ``-o``, ``--output-dir``: where the members and ``manifest.csv`` are written;
- ``--prefix``: prefix of the member file names;
- ``--format``: ``map`` (default) writes PCRaster maps named like the other
  input series (:file:`kp000000.001`, :file:`kp000000.002`, ...), ``tif``
  writes GeoTIFF files named like the model outputs
  (:file:`kp00000001.tif`, :file:`kp00000002.tif`, ...);
- ``--first-step``: step number of the first member (default ``1``);
- ``--nodata``: missing value written to the members (default ``-9999.0``).

A cell missing in the wind speed, in the relative humidity or in the fetch
raster is missing in :math:`kp`, and the command warns about it: the model
reports a :math:`kp` member that carries missing cells, so the inputs should
cover every cell of the clone. Every member is written through a temporary
file and renamed into place, and ``manifest.csv`` is written last, with one row
per input raster (both sources of a member point at the same target), so its
presence means the run completed.

.. note::

    The model refuses a :math:`kp` raster that is not positive in every valid
    cell, as :math:`kp` divides the potential evapotranspiration. The tool
    applies the same rule: it evaluates the whole series first and, if any cell
    of any member is not positive or not finite, reports every offending member
    with its number of cells and writes nothing. Such a result usually means
    the inputs are not in the units the formula expects (wind speed at 2 m in
    m/s, relative humidity in %, fetch distance in m).

    The value range configured for the :math:`kp` input, ``[0, 1]``, is only
    reported by the model, not enforced, and the formula rises above 1 for a
    relative humidity close to 100 %: a member with cells above the maximum of
    that range is written, with a warning naming the member and the number of
    cells.

To use this command, the following conditions must be met:

- Both series must have the same number of members, and every raster must
  share the geometry (size, transform and coordinate reference system) of the
  first wind speed raster, as must the fetch raster;
- The fetch distance must be positive, as a scalar and in every valid cell of
  the fetch raster: the formula takes its logarithm;
- No valid cell may equal the requested no-data value, or it would be read
  back as missing;
- ``map`` members are written on a north-up grid with square cells, the only
  geometry the PCRaster map format expresses.

Align Rasters to the Clone Grid
```````````````````````````````

Use ``rubem preprocess align`` to put a source raster on the clone's coordinate reference system (CRS), origin, pixel size, and dimensions. The clone may be a north-up GeoTIFF or PCRaster map. Its cells define the grid, including cells where the clone has missing data.

.. code-block:: console

    rubem preprocess align soil.tif --clone clone.map --clone-crs EPSG:31983 --value-scale nominal -o aligned
    rubem preprocess tif2map aligned/soil.tif --value-scale nominal -o maps

    rubem preprocess align rainfall/ --clone clone.tif --resampling average -o rainfall_aligned
    rubem preprocess tif2mapseries rainfall_aligned --clone clone.tif --prefix rain -o maps

Python callers can use the same operation directly. The return value is the list of GeoTIFF paths written, in input order.

.. code-block:: python

    from rubem.preprocessing.alignment import align

    rainfall_files = align("rainfall", "clone.tif", "rainfall_aligned", resampling="average")

Use the CRS that describes the clone's existing coordinates. ``--clone-crs`` and ``--source-crs`` supply missing metadata. When both inputs have a CRS, the source is reprojected as needed. When neither has a CRS, the tool assumes the same local coordinate system. If only one has a CRS, supply the missing one.

Set ``--value-scale`` for untagged class rasters. A PCRaster value-scale tag supplies the default when present. A tag that RUBEM does not recognize, such as ``VS_NOTDETERMINED``, needs ``--value-scale``. Other sources default to ``scalar``.

- Scalar values default to ``bilinear``. Use ``average`` to aggregate continuous observations onto coarser cells, or choose ``cubic``, ``nearest``, or ``mode``.
- Boolean, nominal, ordinal, and directional values default to ``nearest`` and also accept ``mode``. Both methods select existing values.
- Derive an LDD from the aligned DEM. The command refuses to resample drainage directions.

Interpolation mixes neighboring cells
"""""""""""""""""""""""""""""""""""""

``bilinear``, the default for scalar data, ``cubic``, and ``average`` compute an aligned cell from several source cells. Check that this is what you want for your dataset. A source that stores missing values as an ordinary number, such as 0 over the sea, has those values mixed into valid cells, for example along a coast. The altered values no longer equal the marker, so they cannot be masked afterwards. The command logs a warning whenever it uses one of these methods.

Before aligning, declare the marker as the no-data value or mask those cells; GDAL then leaves them out of the interpolation. For a source that uses 0 only to mark missing data:

.. code-block:: console

    gdal_translate -a_nodata 0 humidity.tif humidity_nodata.tif
    rubem preprocess align humidity_nodata.tif --clone clone.tif -o aligned

Otherwise, use ``--resampling nearest``, which copies the value of one source cell instead of mixing several.

Multi-band sources
""""""""""""""""""

Alignment works on one band at a time. A multi-band raster, such as an Earth Engine export with one band per month, needs ``--band N`` (``band=N`` in Python), counting from 1:

.. code-block:: console

    rubem preprocess align humidity.tif --clone clone.tif --band 3 -o aligned

This writes ``aligned/humidity_band3.tif`` and logs a warning with the band number, its description when it has one, and the number of bands left out. Confirm that it is the data you intended. With a directory input, the same band number is taken from every file; use one output directory per band, because ``manifest.csv`` lists only the last run and ``tif2mapseries`` takes every GeoTIFF in a directory. You can instead extract the band first with ``gdal_translate -b 3 humidity.tif humidity_03.tif``.

Inputs and outputs
""""""""""""""""""

Inputs need an affine transform. Unpack bands with a scale or offset before alignment. Each source must cover the clone grid. The command rejects incomplete coverage and excludes source no-data and masked samples from resampling.

A directory contributes its ``.tif``, ``.tiff``, and ``.map`` files in natural order. Each output is a GeoTIFF named after its source stem, followed by ``_bandN`` when ``--band`` is given. Use a separate output directory. Each file is replaced atomically after geometry verification, and a directory run writes ``manifest.csv`` once every input succeeds. A rerun replaces only the outputs of its own inputs; remove the files of earlier runs first, because ``tif2mapseries`` converts every GeoTIFF in the directory.
