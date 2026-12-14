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
and ``kp``), ``align`` with a directory input and ``project-land-cover`` remove
any previous :file:`manifest.csv` in the output directory before writing their
first output. They write a new manifest with source and target columns after
all outputs have been written. If validation fails before writing starts, an
earlier manifest may still be present.

Except for ``align``, the commands that read rasters use only the first band
of each input raster. Extract any other band into its own file first, for
example with ``gdal_translate -b 3 humidity.tif humidity_03.tif``. They do
not read GDAL mask bands. To exclude a cell that only a mask marks as
missing, first write into it a value that the band declares as no-data.
``krige`` uses only the grid of its clone, not its cell values.

These commands also read the stored values without applying the band's scale
or offset. Unpack a band that has them first, for example with
``gdal_translate -unscale -ot Float32 -a_nodata nan wind.tif wind_unscaled.tif``.
GDAL then writes the source no-data cells as NaN. Declaring NaN as the new
no-data value keeps a valid cell that unpacks to the old no-data value, such
as a calm wind cell, from becoming missing.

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

check-stations
--------------

Use ``rubem preprocess check-stations`` on monthly rainfall depths from gauges in one climatically homogeneous region. The command tests each station for a break in its relation to the other stations, such as a change of gauge, observer or location, before the kriging spreads it over the grid. A flag marks a candidate break for review, not a proven error. Check the station history and the neighboring gauges around the reported year, then decide whether the break is real and whether to correct, shorten or exclude the record. The command never changes the station file. Streamflow rates and evapotranspiration series have not been validated for this test.

.. code-block:: console

    rubem preprocess check-stations stations.csv --start-year 1990 -o summary.csv --series series.csv
    rubem preprocess check-stations monthly.csv --stations-format long --delimiter , --start-year 1990 --start-month 7 --year-start-month 10 -o summary.csv --series series.csv

The same check is available from Python. It returns the summary path and raises a ``ValueError`` for invalid station data.

.. code-block:: python

    from rubem.preprocessing.station_consistency import check_stations

    summary = check_stations("monthly.csv", "summary.csv", series="series.csv", stations_format="long",
                             delimiter=",", start_year=1990, start_month=7, year_start_month=10)

Step 1 is the specified calendar year and month (January by default). Each step advances one month. For an October water year, the label 1990 covers October 1990 through September 1991. Both kriging layouts are supported: ``x;y;v1;v2;...`` with station IDs numbered from 1, and ``step;id;x;y;value`` with a header. The checker accepts blank rainfall cells and, in the long layout, absent station observations and internal step gaps. Use zero only for an observed dry month.

By default a station-year needs 12 observations. Lowering ``--min-months`` includes the sum of the available months, including at either end of the record. Such a partial total may be low because of missing wet-season observations, and a wet month missing in many years can itself look like a break. The checker never scales up a partial total or fills a missing month.

**Reference of each station.** The reference is the regional vector of Hiez (1977): annual rainfall at a station is approximated by a dimensionless year index times a station coefficient in rainfall-depth units. For gapped records, overlapping positive observations establish the starting scale. The fit then alternates the modal observed/index ratios for each station and the modal observed/coefficient ratios for each year. RUBEM uses the approximation from equation 27 of the paper, which adjusts the sample mean by the standard deviation and a function of sample skewness. It checks both vectors for convergence and normalizes the final year indices to have mode one, leaving out the zero index of a year dry at every gauge. For each tested station the vector is fitted again on the other stations only, so the tested station takes no part in its own reference. This is the principle of the relative tests of Leander and Buishand (2004, equation 2.5), whose reference is the mean of the remaining stations; the vector takes the place of that mean so that stations with different rainfall levels and records with gaps share one reference. The station coefficient is the modal ratio of the station's annual totals to its reference, and the expected total of a year is the coefficient times the reference index.

Each reference needs one connected network of at least four other stations, three observed totals per fitted year and three such years per fitted station, so the check needs at least five stations. These are computational minima; Hiez recommends at least seven gauges. Positive rainfall must link the fitted stations across years. When the records of the other stations overlap in only a few years, the fit can fail to converge, and the station is then reported with that reason. Even when it converges, such a reference can change level where its set of stations changes, and that step can flag a sound station. In simulated networks of two groups of four gauges, 57 years and 2.5% noise, a homogeneous station spanning both groups was flagged in 3 of the 8 networks where its reference converged when the groups shared 3 years, in 4 of 20 with 10 years, in 1 of 20 with 20 years and in none of 20 with complete records. Before acting on a flag, check whether ``reference_stations`` changes near the extreme year. If extremes drive the modal estimate to zero or below, review the station or year identified by the error. A year dry at all reporting fitted gauges (at least three) has index zero. A station whose reference cannot be fitted, or that has fewer than ten years paired with a positive reference, is reported with the reason and without statistics; with at least three such years it still gets its coefficient and double mass columns when a positive station coefficient can be estimated. A large break, such as a gauge that records zeros after a failure, can also drive the modal ratio of the tested station to zero or below. That station has no coefficient, expected totals, ratios or double mass columns, and its ``note`` gives the reason, but it is still tested on its ratios to the reference index, because the statistics do not depend on the station coefficient. A station without positive rainfall in the paired years is not tested. The command fails only when no station can be tested.

**Test.** The test series of a station is its ratio of observed to expected annual totals over the years with a positive expectation, in chronological order, or its ratio to the reference index when the station has no coefficient. With :math:`Y_1, \dots, Y_n` those ratios, :math:`\bar{Y}` their mean and :math:`s_Y` their standard deviation (denominator :math:`n`), the rescaled cumulative deviations are

.. math::

    S^{**}_k = \frac{1}{\sqrt{n}} \sum_{i=1}^{k} \frac{Y_i - \bar{Y}}{s_Y}, \qquad 1 \le k \le n,

and the statistics are :math:`Q = \max_k |S^{**}_k|` and :math:`R = \max_k S^{**}_k - \min_k S^{**}_k` (Leander and Buishand, 2004, p. 7, following Buishand, 1982). :math:`Q` responds most to a single shift in the mean of the ratios and :math:`R` to two opposite shifts, such as a temporary change. The station coefficient cancels out of both statistics. Local maxima and minima of :math:`S^{**}_k` may indicate a change in the mean and help to locate a possible break (Leander and Buishand, 2004, p. 7). The extreme year, where :math:`|S^{**}_k|` is largest, is the candidate last year before a single shift: a year to investigate, not a proven date of change. When tested years are missing after it, a shift there lies between the extreme year and the next tested year. A station whose ratios vary by less than one part in a million has no break to test and is reported without statistics and without a flag. The test assumes that the annual ratios are independent and approximately normal and that the reference is homogeneous.

A station is flagged when :math:`Q` or :math:`R` exceeds its critical value at ``--significance``: 0.01 by default, or 0.05 or 0.1. The level applies to each statistic. For a homogeneous station the chance that either statistic exceeds its 1% value is about 1.6% with 30 or more independent normal ratios, and the chance of at least one flag grows with the number of stations. The critical values of Buishand (1982) for 10, 20, 30, 40, 50 and 100 years and for the asymptotic limit are interpolated linearly in :math:`1/\sqrt{n}`. Between the tabulated sizes the interpolated values stay within 0.01 of simulated critical values for independent normal series, and within 0.015 of the 1% criteria that Leander and Buishand (2004, Table 3.2) use for 53 and 71 years and of the values Wijngaard et al. (2003, Table IV) simulate for 70 years. The table values come from open reproductions of Buishand (1982); Wijngaard et al. (2003, Table IV) confirm the :math:`R` values at 1% and 5%.

A break at one station also shifts, from the same year, the references of the stations that use it, and can flag a station whose record is sound. When several stations are flagged, check again with ``--exclude-from-reference`` and the station with the strongest break: that station is still tested, but no reference uses it. Searcy and Hardison (1960, p. 36) refine their pattern in the same way, "eliminating from the average those stations ... whose double-mass curves show significant breaks in slope". A change shared by a large part of the network moves the references themselves. Hiez (1977, p. 152) multiplied four of seven simulated stations by 1.25 for ten years, and the breaks then appeared at the three unchanged stations, because the vector followed the majority. In a simulated network of seven stations with 4% noise, a 20% drop at three of them flagged all seven at the same extreme year. In such a case the flags show that the stations disagree, not which group changed: check the reference itself, by plotting the cumulative ``reference_index`` and by comparing it with the vector of a neighboring group of stations, as Hiez recommends, and regroup the stations if needed. The statistics respond to sustained shifts in the mean, and a single anomalous year seldom produces a flag, so review isolated errors in the yearly ``ratio``.

The comma-delimited summary written with ``-o`` contains one row per station:

* ``first_year``, ``last_year`` and ``years`` give the years that pair the station with a positive reference, which are the tested years of a tested station, and ``coefficient`` and ``correlation`` the station scale and the Pearson correlation of its totals with its reference over those years. Correlation is blank for constant series and when the reference varies by no more than one part in ten million of its maximum.
* ``q``, ``r``, ``q_critical`` and ``r_critical`` give the statistics and their critical values. ``extreme_year`` gives the candidate last year before a shift, and ``shift`` gives the mean ratio after that year relative to the mean ratio up to it, minus one: -0.15 for a gauge that records 15% less from the following year. ``shift`` is blank, with a ``note``, when the mean ratio up to the extreme year is zero.
* ``flagged`` is ``True`` when either statistic exceeds its critical value, ``False`` otherwise, and blank with a ``note`` when the station could not be tested. When only :math:`R` exceeds its value, the years of the maximum and of the minimum of ``cumulative_deviation`` in the series are the candidates for two opposite shifts. The command exits successfully when it writes the reports.

The series written with ``--series`` contains one row per station and reporting year:

* ``months`` and ``annual_total`` give the coverage and the eligible observed sum. ``reference_index``, ``expected`` and ``ratio`` give the year index of the station's reference, the coefficient times that index, and the observed/expected ratio. ``reference_stations`` counts the stations kept in the fit of the reference that have an annual total that year, or all other eligible stations when the reference could not be fitted, which helps to tell a break from a change of the network.
* Plot ``cumulative_expected`` on the horizontal axis and ``cumulative_observed`` on the vertical axis for each station. This is the double mass curve of the station against its reference: "If the possibility of a variable ratio between the two quantities can be ignored, a break in the slope indicates the time at which a change occurs in the relation between the two quantities" (Searcy and Hardison, 1960, p. 33). Missing pairs leave gaps on both axes, and a positive total against a zero expectation advances only the vertical axis.
* Plot ``cumulative_deviation`` (:math:`S^{**}_k`) against ``year``. It ends at zero, :math:`Q` is its largest absolute value and :math:`R` its range. Like the residual-mass curve of Searcy and Hardison (1960, p. 50), whose maximum or minimum marks a break in the double mass curve, it turns at the extreme year. Empty fields denote unavailable values, including ratios with a zero denominator.

References:

* `T. A. Buishand (1982), Some methods for testing the homogeneity of rainfall records <https://doi.org/10.1016/0022-1694(82)90066-X>`__, *Journal of Hydrology*, 58, 11–27.
* `G. Hiez (1977), L’homogénéité des données pluviométriques <https://web.archive.org/web/20230630174337/https://horizon.documentation.ird.fr/exl-doc/pleins_textes/pleins_textes_4/hydrologie/14940.pdf>`__, *Cahiers ORSTOM*, série Hydrologie, XIV(2), 129–172. Sections 3.5–3.6 describe the mode estimator and iteration; section 6 discusses gauge selection.
* `R. Leander and T. A. Buishand (2004), Rainfall generator for the Meuse basin: inventory and homogeneity analysis of long daily precipitation records <https://open.rijkswaterstaat.nl/publish/pages/129388/knmipublikatie_196_2.pdf>`__, KNMI-publication 196-II. Section 2 defines the statistics and the reference series; Table 3.2 gives the 1% criteria.
* `J. K. Searcy and C. H. Hardison (1960), Double-mass curves <https://pubs.usgs.gov/wsp/1541b/report.pdf>`__, USGS Water-Supply Paper 1541-B.
* `J. B. Wijngaard, A. M. G. Klein Tank and G. P. Können (2003), Homogeneity of 20th century European daily temperature and precipitation series <https://doi.org/10.1002/joc.906>`__, *International Journal of Climatology*, 23, 679–692.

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
Use ``--steps`` to take only the first *N* steps. A value of *N* larger than
the number of steps in the file is rejected. Use ``--first-step`` to change
the starting number in the output names. The supported variogram models are
``spherical`` (the default), ``exponential``, and ``gaussian``. For a
Gaussian model, RUBEM passes seven eighths of the range fitted by
scikit-gstat to PyKrige so interpolation uses the fitted curve. The two
libraries use the same range for spherical and exponential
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
In either output format, it also rejects a valid result that equals
``--nodata``.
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


Project land cover from a soil loss tolerance
---------------------------------------------

Use ``rubem preprocess project-land-cover`` to produce one land cover and NDVI pair for the period represented by the projected rainfall erosivity. Supply the erosivity rasters directly, using consistent USLE units in which soil loss is measured in tonnes per hectare per year. Run the command again in a different directory for another period or scenario. All raster inputs must already share the clone grid. Cells with missing clone values are outside the study area.

.. code-block:: console

    rubem preprocess project-land-cover --clone clone.map --base-ndvi ndvi.map \
      --base-cover cover.map --base-erosivity r_base.map --projected-erosivity r_future.map \
      --erodibility k.map --ls ls.map --samples historical.csv --percent-change -20 \
      --fixed-class 24 --fixed-class 33 --protected-mask app.map \
      --lookup-table a_v.tbl --lookup-table kc_max.tbl --output-dir conservation

Python callers can run a scenario with :func:`rubem.preprocessing.land_cover.project_land_cover`. Pass paths and numeric values directly. The return value is the path to the completed manifest. For example, to project one period with a basin-wide absolute tolerance:

.. code-block:: python

    from pathlib import Path

    from rubem.preprocessing.land_cover import project_land_cover

    manifest = project_land_cover(
        clone=Path("clone.map"),
        base_cover=Path("cover.map"),
        projected_erosivity=Path("r_future.map"),
        erodibility=Path("k.map"),
        ls=Path("ls.map"),
        samples=Path("historical.csv"),
        absolute_tolerance=5,
        lookup_tables=[Path("a_v.tbl"), Path("kc_max.tbl")],
        output_dir=Path("absolute_5"),
    )

**Tolerance.** With support practice factor P = 1, the base cover factor is C = (1 − NDVI) / 2 and the base soil loss is W = R_base × K × LS × C. Choose exactly one tolerance. For example, ``--percent-change -20`` sets T = 0.8 × W separately for each cell. With ``--absolute-tolerance 5``, every cell receives the same T of 5 tonnes per hectare per year. In both cases CP = T / (R_projected × K × LS) and NDVI_CP = 1 − 2 × CP. The percentage mode requires valid base NDVI and nonnegative base erosivity. A base NDVI cell in the clone outside [−1, 1] stops the command before it writes anything, naming the raster and the number of such cells; the command does not rescale NDVI. The absolute mode needs only the projected R, K and LS rasters for this calculation. In both modes, missing or nonpositive denominator factors and CP outside [0, 1] yield a missing projected NDVI. A valid negative NDVI participates in classification.

**Historical samples.** Provide a CSV with header ``class_id,ndvi`` and one observation per row, or repeat ``--history-ndvi`` and ``--history-cover`` once per historical period, in matching order. For example, pair two years with ``--history-ndvi ndvi_2020.map --history-cover cover_2020.map --history-ndvi ndvi_2021.map --history-cover cover_2021.map``. Scale NDVI to [−1, 1] before use. Use nonnegative Int32 class IDs from the land use lookup tables. CSV rows with invalid values are rejected. A historical NDVI cell in the clone outside [−1, 1] stops the command in the same way as a base NDVI cell. A historical raster cell contributes only when the clone, NDVI and cover all carry data and the cover is a valid class ID. Each eligible class receives a triangle with lower endpoint a = min − population standard deviation, peak b = mean and upper endpoint c = min(1, max + population standard deviation). A constant sample has unit membership at its peak.

**Classification.** For each cell the method evaluates the triangular memberships μ and computes the weighted mean Σμ² / Σμ (equations 7, 10 and 11). Following the paper's worked example, it selects the class whose peak b is closest to this mean across all candidate classes, including those with zero membership at the projected NDVI. For NDVI = 0.65 and all 24 triangles in Table 1, the rounded vertices give 18 positive memberships and a weighted mean of about 0.805. The closest peak belongs to class 9 (forestry). Equal distances select the lowest class ID. A cell outside every triangle receives a missing class. Fixed classes are excluded from the candidate triangles and retain their original locations. If all historical observations belong to fixed classes, the triangle table is empty and only fixed or protected base cover can be assigned. Protected cells (1) also retain their base cover, including where projected NDVI is missing. Use 0 for unprotected cells. Missing protection information leaves the cover unknown unless the base class is fixed. At a gap in base cover, the projected class is unknown if fixed classes were requested or the cell is protected. Otherwise the NDVI classifier can still assign a class. These overrides affect only the land cover map.

**Outputs.** The output directory contains the scalar :file:`ndvi_cp.map`, nominal :file:`projected_cover.map`, :file:`triangles.csv` with columns ``class_id,a,b,c``, and :file:`provenance.json` with input paths, tolerance, fixed classes, missing NDVI count and any projected class IDs missing from each supplied lookup table. Repeat ``--lookup-table`` for each land use table needed by the model. An uncovered ID generates a warning so the analyst can complete that table. The command writes :file:`manifest.csv` after all four outputs are complete.

Méllo Júnior et al. (2023), `Projeção da cobertura do solo por meio da análise difusa do NDVI e da USLE <https://anais.abrhidro.org.br/job.php?Job=14898>`__, XXV Simpósio Brasileiro de Recursos Hídricos, paper XXV-SBRH0231, pp. 3–7.
