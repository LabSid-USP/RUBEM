Data Pre-processing
===================

Use ``rubem preprocess`` to inspect rasters and prepare inputs for the RUBEM
model. See :doc:`fileformats` for the formats and PCRaster value scales the
model expects.

Install the preprocessing extra
-------------------------------

Follow :doc:`installation` to create and activate the RUBEM environment with
PCRaster and GDAL. From the RUBEM source directory, install the package with
the ``preprocessing`` extra, which supplies the kriging dependencies:

.. code-block:: console

   pip install ".[preprocessing]"

Run ``rubem preprocess --help`` to list the tools. Add ``--help`` after a
subcommand, for example ``rubem preprocess tif2map --help``, to see its
arguments and options.

The commands that write series (``tif2mapseries``, ``mapseries2tif``, ``krige``
and ``kp``) and ``align`` with a directory input remove any previous
:file:`manifest.csv` in the output directory before writing the first member.
They write a new manifest with source and target columns after all members
have been processed. If validation fails before writing starts, an earlier
manifest may still be present.

Except for ``align``, the commands read only the first band of each input
raster. Extract any other band into its own file first, for example with
``gdal_translate -b 3 humidity.tif humidity_03.tif``. They do not read GDAL
mask bands. To exclude a cell that only a mask marks as missing, first write
into it a value that the band declares as no-data. ``krige`` uses only the
grid of its clone, not its cell values.

info
----

Inspect the first band of a raster that GDAL can read, such as a GeoTIFF
or PCRaster map:

.. code-block:: console

   rubem preprocess info dem.tif

The command prints the file path, raster dimensions, cell width, west and
north coordinates, rotation status, data type, no-data value, valid cell
count, and projection. It also prints the range when the band has valid cells.

tif2map
-------

Convert one or more GeoTIFFs to individual PCRaster maps:

.. code-block:: console

   rubem preprocess tif2map landuse.tif -o maps --value-scale nominal

Supply file paths, directories containing ``.tif`` or ``.tiff`` files, or both.
Each map uses the input file stem, such as :file:`maps/landuse.map`. If
``-o`` is omitted, the map is written next to its input. Inputs that would
produce the same output path are rejected.

Choose the value scale required by the model input with ``--value-scale``.
The choices are ``scalar`` (the default), ``boolean``, ``nominal``, ``ordinal``,
``directional``, and ``ldd``. The raster must be north-up, with square cells
and eastward-increasing column coordinates. Missing cells become PCRaster
missing values. By default, an entirely missing raster is an error.
``--all-nodata warn`` writes it with a warning, and ``--all-nodata skip`` skips it
with a warning.

Both ``tif2map`` and ``tif2mapseries`` preserve a valid ``-9999`` in scalar,
directional, nominal, and ordinal maps. Boolean and LDD maps reject a valid
``-9999`` because it is outside their value scales. By default, declared
no-data and non-finite cells become missing. Integer conversions fail if a
valid cell would overflow a signed 32-bit integer or use the reserved missing
value ``-2147483648``. A PCRaster map cannot store complex values, so both
commands stop before writing any map if an input has a complex data type, such
as ``CInt16`` or ``CFloat32``.

When either command keeps cells equal to ``-9999`` as data, it logs the input
filename and the number of such cells. If ``-9999`` means missing in your
inputs, pass ``--nodata -9999`` to either command. For example,
``rubem preprocess tif2mapseries rainfall/ --prefix rain --nodata -9999``
applies that value to every GeoTIFF in the series.

The option replaces each file's declared no-data value for this conversion, so
cells equal to a different, previously declared finite value become data. Both
commands report the number of these cells per file. Non-finite cells remain
missing. If every cell becomes missing, the ``--all-nodata`` rule above
applies.

Every input's data type must store the value exactly. For example, ``-9999``
does not fit in an unsigned 8-bit (``Byte``) land-use layer or in a 1-bit mask,
``nan`` does not fit in any integer layer, a ``Float16`` layer would round
``-9999`` to ``-10000``, and a ``Float32`` layer would round ``0.1``. In that
case, both commands stop before writing any map and name the file and its data
type. Declare the no-data value in the header of each input instead, for
example ``gdal_edit.py -a_nodata VALUE landuse.tif``, and run the conversion
again without ``--nodata``.

tif2mapseries
-------------

Build a PCRaster forcing series from a directory of GeoTIFFs:

.. code-block:: console

   rubem preprocess tif2mapseries etp --prefix etp --clone dem.tif -o forcing

Files are read in natural filename order, so :file:`etp2.tif` comes before
:file:`etp10.tif`. The command assigns consecutive steps starting at
``--first-step`` (default ``1``), producing names such as :file:`etp00000.001`
and :file:`etp00000.002`. Use a prefix of one to seven characters without
dots or path separators. If ``-o`` is omitted, outputs go in the input directory.

Each raster must match the size and transform of ``--clone`` or, if omitted,
the first GeoTIFF. The coordinate reference systems (CRSs) must also match if
both rasters have one. The same grid, value-scale, no-data, and all-no-data
rules as for ``tif2map`` apply, including ``--nodata``. With
``--all-nodata skip``, a skipped input keeps its step number, is omitted from
the manifest, and any existing map for that step is removed.

mapseries2tif
-------------

Export a PCRaster series as GeoTIFFs:

.. code-block:: console

   rubem preprocess mapseries2tif forcing --prefix etp --georeference dem.tif -o exported

The command selects files in the input directory that match the prefix and
PCRaster 8.3 series format. Each GeoTIFF keeps the step encoded in the source
name, so :file:`etp00000.001` becomes :file:`etp0000001.tif` and gaps in the
numbering are preserved. If ``-o`` is omitted, outputs go in the input directory.

All members must match the size and transform of ``--georeference`` or, if
omitted, the first member. CRSs must match when both rasters carry one.
The georeference supplies the output CRS. Without it, the GeoTIFFs have no CRS.

The output no-data value (``--nodata``) defaults to ``-9999``. The output band
is widened when necessary to hold that value, for example when exporting a
Boolean map. A fractional no-data value is rejected on an integer value scale.
A member is also rejected if any valid cell already equals the requested
no-data value.

minmax
------

Compute per-cell extremes over a GeoTIFF series, for example to derive
minimum and maximum NDVI maps:

.. code-block:: console

   rubem preprocess minmax ndvi --min ndvi_min.tif --max ndvi_max.tif

Supply files, directories of GeoTIFFs, or both. The minimum and maximum are
written to two distinct GeoTIFF paths. Missing cells are ignored, and a cell
missing in every raster remains missing in both outputs.

Every input must match the size and transform of the first raster, or the
raster given with ``--georeference``. This reference supplies the output grid
and CRS. CRSs must match when both the input and reference carry one.
Computed extremes that equal the requested no-data value are rejected.

krige
-----

Interpolate station observations, such as precipitation, onto a raster grid
using ordinary kriging:

.. code-block:: console

   rubem preprocess krige stations.csv --clone dem.tif -o rain --prefix prec

The default station file is a semicolon-delimited matrix without a header.
Each row contains one station's ``x;y`` coordinates followed by its value
for each time step. For a projected DEM that covers these coordinates,
this example supplies five stations and two steps:

.. code-block:: text

   250;1250;10;1
   1250;1250;20;1
   250;250;30;1
   1250;250;40;1
   1100;700;50;1

For one observation per row, use ``--stations-format long`` and the header
``step;id;x;y;value``. Steps in that file start at 1 and have no gaps. Each
station must appear once per step with the same coordinates.

Use at least three stations with distinct coordinate pairs, finite
coordinates, and a finite observation at every step. Use the coordinate
system of the clone for the station coordinates (longitude and latitude
for a geographic CRS). The clone must be a north-up raster with square
cells and eastward-increasing column coordinates. The command interpolates
at every cell center on that grid. The variogram fit and the interpolation
use the same distance metric. In ``auto`` mode it is Euclidean for a
projected CRS and great-circle for a geographic CRS or a clone without a CRS.
Use ``--coordinates-type euclidean`` for projected station coordinates when
the clone has no CRS.

The command writes one scalar PCRaster map per step, such as
:file:`rain/prec0000.001`. By default it processes every step in the file.
Use ``--steps`` to take the first *N* steps, up to the number available, and
``--first-step`` to change the starting number in the output names. The
supported variogram models are ``spherical`` (the default), ``exponential``,
and ``gaussian``. For a Gaussian model, RUBEM passes seven eighths of the
range fitted by scikit-gstat to PyKrige so interpolation uses the fitted
curve. The two libraries use the same range for spherical and exponential
models. The default negative-value policy clamps negative results to zero.
After applying the policy, the command rejects any valid output cell that
equals the requested no-data value.

Class A Pan Coefficient (Kp) Series
-----------------------------------

Use ``rubem preprocess kp`` to build the
:ref:`Class A pan coefficient series <class-a-pan-coefficient-raster-series>`
from wind speed and relative humidity:

.. code-block:: console

   rubem preprocess kp --wind u2 --humidity ur --fetch 25 -o kp --prefix kp

The calculation uses the same formula as the model:

.. math::

   kp = 0.482 + 0.024 \cdot \ln(B) - 0.000376 \cdot U_2 + 0.0045 \cdot UR

- :math:`B` is the fetch distance (Class A pan border width) in meters.
- :math:`U_2` is the average wind speed at 2 m above the ground in m/s.
- :math:`UR` is the relative humidity in percent.

Supply a directory of GeoTIFFs for each series or repeat ``--wind`` and
``--humidity`` for individual files. The tool pairs members by position after
ordering the files within each directory by natural filename order. The
series must have the same length. Every raster must share the size and
transform of the first wind raster, with matching CRSs when both carry one.

Give exactly one of ``--fetch`` (a scalar) and ``--fetch-raster`` (a raster on
the same grid). The scalar must be finite and positive, and every valid cell
in a fetch raster must be positive. Fetch distances outside the 20 to 30 m
range used to fit the formula produce a warning.

By default, each pair produces one PCRaster map, for example
:file:`kp/kp000000.001`. ``--first-step`` (default ``1``) sets the step number
of the first member, and ``--nodata`` (default ``-9999``) sets the no-data
value of GeoTIFF members. PCRaster output requires a north-up grid with square
cells and eastward-increasing column coordinates. Use ``--format tif`` to produce
GeoTIFFs such as :file:`kp/kp00000001.tif`. The manifest records the wind
and humidity inputs for each output.

A cell missing from any input is missing in the output, with a warning.
Supply coverage for the model clone to avoid missing-cell reports during a
simulation. If any valid cell has a non-positive or non-finite result, the
tool reports each offending member and aborts before writing any member.
It also rejects a valid result that equals the output no-data value.
Results above the maximum of the ``kp`` input range, 1 by default, are
written with a warning.

The tool treats a cell as missing only when its value is not finite or equals
the no-data value its input declares. Cells outside a dataset's coverage,
such as over the sea, can hold ``0`` without a no-data declaration, either in
the product itself or after a conversion that drops its fill value. Where both
wind speed and relative humidity are ``0``, the result is
:math:`0.482 + 0.024 \cdot \ln(B)`, about 0.554 to 0.564 for fetch distances
of 20 to 30 m. That is below the default maximum of 1, so the tool writes
these cells without a warning. Check how your inputs store these cells. If
they hold ``0``, replace their values in each input with a value that the
raster declares as no-data, declaring one if it has none, before running
``kp``. Select these cells with the dataset's coverage or land mask, if it
provides one, rather than the model domain, which can include zero-filled
cells. The tool reads only cell values and the declared no-data value, not
GDAL mask bands. Do not declare ``0`` as the no-data value of the wind speed
series, because calm cells within the coverage would become missing.

align
-----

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

``rubem.preprocessing`` is not part of the stable ``rubem.api`` surface (see :doc:`api`) and may change without a minor version bump.

Use the CRS that describes the clone's existing coordinates. ``--clone-crs`` and ``--source-crs`` supply missing metadata. When both inputs have a CRS, the source is reprojected as needed. When neither has a CRS, the tool assumes the same local coordinate system. If only one has a CRS, supply the missing one.

Set ``--value-scale`` for untagged class rasters. A recognized PCRaster value-scale tag sets the value scale, and a different ``--value-scale`` is rejected. A tag that RUBEM does not recognize, such as ``VS_NOTDETERMINED``, needs ``--value-scale``. Other sources default to ``scalar``.

- Scalar values default to ``bilinear``. Use ``average`` to aggregate continuous observations onto coarser cells, or choose ``cubic``, ``nearest``, or ``mode``.
- Boolean, nominal, ordinal, and directional values default to ``nearest`` and also accept ``mode``. Both methods select existing values.
- Derive an LDD from the aligned DEM. The command refuses to resample drainage directions.

Interpolation mixes neighboring cells
"""""""""""""""""""""""""""""""""""""

``bilinear``, the default for scalar data, ``cubic``, and ``average`` compute an aligned cell from several source cells. Check that this is what you want for your dataset. A source that stores missing values as an ordinary number, such as 0 over the sea, has those values mixed into valid cells, for example along a coast. The altered values no longer equal the marker, so they cannot be masked afterwards. The command logs a warning once per run for each of these methods it uses.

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
