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

Except for ``align`` and the commands named below, the commands that read
rasters use only the first band of each input raster. Extract any other band
into its own file first, for example with
``gdal_translate -b 3 humidity.tif humidity_03.tif``. They do not read GDAL
mask bands. To exclude a cell that only a mask marks as
missing, first write into it a value that the band declares as no-data.
``krige`` uses only the grid of its clone, not its cell values.

These commands also read the stored values without applying the band's scale
or offset. Unpack a band that has them first, for example with
``gdal_translate -unscale -ot Float32 -a_nodata nan wind.tif wind_unscaled.tif``.
GDAL then writes the source no-data cells as NaN. Declaring NaN as the new
no-data value keeps a valid cell that unpacks to the old no-data value, such
as a calm wind cell, from becoming missing.

``rainy-days``, and ``gee`` for its clone, accept only single-band rasters,
apply the band's scale and offset, and treat as missing the cells that GDAL's
mask band marks invalid. ``fill-ndvi`` reads the first band of its NDVI and
land cover rasters and, as ``align`` does, treats as missing the cells that an
explicit mask band or a last alpha band marks invalid. Its section describes
how it uses the NDVI scale and offset.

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

    rubem preprocess check-stations monthly.csv --stations-format long --delimiter , --start-year 1990 --start-month 7 --year-start-month 10 -o summary.csv --series series.csv

The same check is available from Python. It returns the summary path and raises a ``ValueError`` for invalid station data.

.. code-block:: python

    from rubem.preprocessing.station_consistency import check_stations

    summary = check_stations("monthly.csv", "summary.csv", series="series.csv", stations_format="long",
                             delimiter=",", start_year=1990, start_month=7, year_start_month=10)

Step 1 is the specified calendar year and month (January by default). Each step advances one month. For an October water year, the label 1990 covers October 1990 through September 1991. Both kriging layouts are supported: ``x;y;v1;v2;...`` with station IDs numbered from 1, and ``step;id;x;y;value`` with a header. The checker accepts blank rainfall cells and, in the long layout, absent station observations and internal step gaps. Use zero only for an observed dry month.

By default a station-year needs 12 observations. Lowering ``--min-months`` includes the sum of the available months, including at either end of the record. Such a partial total may be low because of missing wet-season observations, and a wet month missing in many years can itself look like a break. The checker never scales up a partial total or fills a missing month.

Worked example with eight rain gauges
"""""""""""""""""""""""""""""""""""""

One of eight synthetic gauges started recording less rain. Download :download:`stations.csv <examples/check-stations/stations.csv>` into an empty directory and run the check there. Each row gives one gauge's coordinates followed by monthly rainfall in mm from January 1990 through December 2009. The row number is the station ID.

.. code-block:: console

    rubem preprocess check-stations stations.csv --start-year 1990 -o summary.csv --series series.csv

**Read the flags.** Open :file:`summary.csv` and filter for ``flagged`` equal to ``True``. These two rows match (selected columns, rounded).

========  ====  ==========  ====  ==========  ============  ======
station   q     q_critical  r     r_critical  extreme_year  shift
========  ====  ==========  ====  ==========  ============  ======
4         2.02  1.42        2.02  1.60        1999          -0.173
7         1.45  1.42        1.45  1.60        1999           0.038
========  ====  ==========  ====  ==========  ============  ======

Station 4 exceeds both 1% thresholds for the cumulative sum tests of Buishand (1982) described by Leander and Buishand (2004, section 2.1). Station 7 exceeds only the threshold for :math:`Q`.

For a single break, ``extreme_year`` marks the last year **before** the suspected change. Here ``shift`` compares 2000–2009 with 1990–1999. The mean observed-to-expected ratio fell by 17.3% at station 4 and rose by 3.8% at station 7.

**Locate the change.** For each ``station`` in :file:`series.csv`, plot ``cumulative_observed`` against ``cumulative_expected`` in year order (the double mass curve of Searcy and Hardison, 1960, p. 36). Plot ``cumulative_deviation`` against ``year`` below it.

To reproduce the figure, save :download:`plot_stations.py <examples/check-stations/plot_stations.py>` beside the reports. Install Matplotlib if needed (``python -m pip install matplotlib``), then run ``python plot_stations.py`` to write :file:`stations.png`.

.. figure:: examples/check-stations/stations.png
   :width: 100%
   :alt: Eight pairs of curves. After 1999 the double mass curve flattens at station 4 and steepens slightly at station 7. Their cumulative deviations peak and bottom out respectively in 1999.

   Dots mark 1999. Dashed lines extend the slope from the origin through each flagged gauge's 1999 point.

Station 4's double mass curve flattens after 1999. Its ``annual_total`` rose from 804 mm in 1999 to 1,157.6 mm in 2000, but ``ratio`` fell from 1.12 to 0.93 because expected rainfall rose more.

The lower plots make the bends easier to date. In 1999, station 4 reaches a maximum of 2.02 and station 7 reaches a minimum of −1.45. Look for turning points as on the residual-mass curve of Searcy and Hardison (1960, p. 50). Their curve accumulates observed minus expected values. RUBEM accumulates standardized deviations of annual ratios.

**Check the reference.** Both gauges have 12 months and seven reference stations every year. RUBEM leaves each gauge out of its own reference (Leander and Buishand, 2004, section 2.4) and fits the regional vector of Hiez (1977) to the others. Station 4 therefore influences station 7's reference. Rerun without station 4 in any reference to see whether station 7's flag persists (Searcy and Hardison, 1960, p. 36).

.. code-block:: console

    rubem preprocess check-stations stations.csv --start-year 1990 --exclude-from-reference 4 \
        -o revised.csv --series revised-series.csv

All eight gauges are still tested. In :file:`revised.csv` only station 4 remains flagged. Station 7's :math:`Q` drops to 1.24, below 1.42. In :file:`revised-series.csv`, ``reference_stations`` is now six for station 7 and still seven for station 4.

**Decide what to use for kriging.** Check the station logs for a relocation, gauge replacement or new observer (Searcy and Hardison, 1960, pp. 35, 38). Suppose station 4 moved in January 2000 and station 7's log shows no change.

* **Station 4.** In this example, omit it from the full-period kriging input because we lack measurements to validate a correction. Keep the earlier segment for a study ending in 1999. Overlapping measurements at the two sites could support a correction instead.
* **Station 7.** Keep the record unchanged. Its flag disappears when the reference changes, and its history gives no reason to adjust it.

Only station 4's synthetic readings were multiplied by 0.8 from January 2000 onward. Because the gauges also vary relative to one another, the estimated 17.3% drop differs from the imposed 20% reduction. Do not use ``shift`` alone to correct the record.

Reference, tests and report columns
"""""""""""""""""""""""""""""""""""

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

.. _preprocess-rainy-days:

Monthly rainy days from daily precipitation
-------------------------------------------

Use ``rubem preprocess rainy-days`` to build the twelve monthly values for the
:ref:`Monthly Rainy Days table <fileformats:Monthly Rainy Days table>`.
For station data, supply a UTF-8 CSV of daily totals in mm. The first column
is the date (``YYYY-MM-DD``). The header selects the layout:

.. code-block:: text

   date;station;value
   2020-01-01;North;1.0
   2020-01-01;South;0.8

The same observations in wide layout are:

.. code-block:: text

   date;North;South
   2020-01-01;1.0;0.8

Header keywords are case-insensitive. The combination of ``station`` and ``value``
is reserved for the three-column long layout. The input delimiter defaults to a
semicolon. Use ``--delimiter ,`` for comma-separated input. Each station can have only
one observation per date. Supply finite, nonnegative values in mm. Leave missing
values blank, and record a measured
dry day as zero. For example, given a daily record covering 1991 to 2020:

.. code-block:: console

   rubem preprocess rainy-days stations.csv -o rainy_days.txt --period 1991-2020 --max-missing 0.10

The same workflow is available from Python. Both entry points return or print
the model table path followed by the inspection CSV path:

.. code-block:: python

   from rubem.preprocessing.rainy_days import build_rainy_days

   table, stations = build_rainy_days(
       "stations.csv", "rainy_days.txt", period=(1991, 2020), max_missing=0.10
   )

A day counts when its total reaches the positive ``--threshold`` in mm/day. The default,
0.1 mm/day, counts every day with measurable rainfall and reproduces the monthly
rainy-day count (``NumDiasDeChuva``) of ANA HidroWeb station records. A value up to
one part in a million below the threshold also counts, so that a
reading at the threshold stored as float32 or packed with a scale and offset
stays rainy.
Within the inclusive period, the command counts rainy days separately for
each station, year and month. By default it uses only complete months.
With ``--max-missing 0.10``, it accepts a month with at most 10% missing
calendar days, accounting for leap years, and counts only observed rainy days.
A month with no observations is always excluded.

For each calendar month, the command first averages the eligible counts for
each station, then averages those station means with equal weight. A station
with no eligible years for that month is omitted from its mean. The model
table preserves fractional values. If any month lacks coverage or has a
zero overall mean, the command reports the month and stops before writing.
The comma-separated companion ``rainy_days_stations.csv`` lists each station's mean for each
month, with a blank for unavailable means. Use ``--inspection PATH`` to
choose its location.

For daily gridded precipitation, supply a directory of GeoTIFFs named by
date (for example, ``2020-02-29.tif``) and the catchment mask:

.. code-block:: console

   rubem preprocess rainy-days daily_grids/ --clone clone.map -o rainy_days.txt

Supply single-band rasters of daily totals in mm, aligned to the clone grid.
The reader honors the band's scale, offset, no-data value and validity mask. Clone cells
with value 1 are inside the catchment; cells with other values are left out, with a
warning when the clone holds values other than 0 and 1. NaN, no-data and masked
clone cells are outside the catchment without a warning. Each cell inside the
catchment is counted as a station: the command applies the threshold to the cell's daily value, so the
table holds the mean number of rainy days at a point, as the model expects
when it divides each cell's monthly precipitation by it. Averaging the
catchment first would count a day on which half of the catchment rains as a
rainy day everywhere, and could miss scattered storms entirely. An absent
raster is a missing day for every cell, and a NaN, no-data or masked value is a
missing day for its cell. An infinite value inside the catchment, or a negative
one more than a millionth of the threshold below zero, stops the command and
names the raster; a smaller negative value, as a packed zero can decode to, is
a dry day. ``--max-missing`` applies to each cell and month.
For each calendar month, the cells with eligible years enter the mean with
equal weight. The companion ``rainy_days_cells.csv`` summarizes each month
with the number of active cells, the number of those with eligible years,
and the mean, minimum and maximum of their rainy days. Neither output may replace a file GDAL reads with the clone,
such as its external mask or the sources of a VRT clone, or be written into the daily directory as a GeoTIFF or under
a name that starts with a date, as the rasters and their sidecar files do.

Earth Engine downloads
----------------------

The commands port the `RUBEM Data Toolkit applications <https://github.com/LabSid-USP/rubem-data-toolkit/tree/8b6a5d92aa4fb2fab92412b5c58e3caf1d73a761>`__ described by `Vichete et al. (2025) <https://anais.abrhidro.org.br/job.php?Job=17695>`__. Two recipes differ from the toolkit: rainy days count days at or above a threshold rather than above zero, and wind averages hourly speeds rather than the speed of monthly mean components.

Use ``rubem preprocess gee`` inside the RUBEM conda environment. Install the optional client, register a Google Cloud project for Earth Engine, enable its API, and grant the calling account access to the project and the requested assets. For interactive use, authenticate once in the terminal. For unattended runs, configure Google Application Default Credentials, for example with a service account. RUBEM passes the project to the Earth Engine client and leaves credential management to Google. See the `Earth Engine authentication guide <https://developers.google.com/earth-engine/guides/auth>`__.

.. code-block:: console

    $ pip install 'rubem[gee]'
    $ earthengine authenticate
    $ rubem preprocess gee --project my-ee-project --clone grid.tif -o prec --start 2020-01-01 --end 2021-01-01 --format map precipitation --source chirps

This downloads twelve monthly precipitation totals in mm, starting with :file:`prec0000.001`. The start month is inclusive and the end month is exclusive. Both dates are the first day of a calendar month. Set ``--first-step`` and ``--prefix`` to change the series numbering or names. Omit dates for static images. The default output format is GeoTIFF. PCRaster requires square, north-up cells.

Python callers can download the same series through :func:`rubem.preprocessing.gee.download`. It returns the paths of the completed rasters in time-step order.

.. code-block:: python

    from pathlib import Path
    from rubem.preprocessing.gee import download

    members = download(
        "precipitation", project="my-ee-project", clone=Path("grid.tif"),
        output_dir=Path("prec"), start="2020-01-01", end="2021-01-01",
        output_format="map", source="chirps",
    )

Set common options **before** the variable name, and source-specific options after it. The clone supplies the extent, size and affine transform. For a PCRaster clone without a CRS, pass a raster with the same grid and a defined CRS via ``--georeference``. Only cells with value 1 in the clone, after its scale and offset, receive values; cells with other values or missing in the clone (NaN, its no-data value or validity mask) are written as missing. As in :ref:`rainy-days <preprocess-rainy-days>`, clone values other than 0 and 1, infinite values included, draw a warning, and missing clone cells do not. The run stops when no cell has value 1, or when the clone's band scale is zero or not finite or its offset is not finite. Optionally give ``--area basin.gpkg`` to clip to a polygon layer within the clone grid. Each request uses the clone's pixel grid. Large grids are tiled to stay within Earth Engine's `direct download limits <https://developers.google.com/earth-engine/apidocs/ee-image-getdownloadurl>`__. A fine clone does not increase the source data resolution.

.. list-table:: Variables and source options
    :header-rows: 1
    :widths: 17 29 54

    * - Command
      - Source
      - Output
    * - ``ndvi``
      - ``modis`` (default), ``sentinel-2``
      - Monthly ``--statistic mean|min|max``, with ``median`` (default) and ``latest`` (the most recent valid value at each cell) also available for Sentinel-2. MODIS defaults to the mean. MOD13Q1.061 NDVI uses scale 0.0001, SummaryQA equal to 0 and DetailedQA bits 0–1 below 2. SummaryQA 0 keeps only good-quality composites and drops marginal, snow and cloudy pixels, so a cloudy month can leave much of a basin without a value. Before a model run, check how many cells each member leaves without a value and fill the gaps. ``rubem preprocess info`` reports the valid cells out of all cells of the raster. Only catchment cells (value 1 in the clone, and inside ``--area`` when given) can be valid, so compare that count with the number of those cells. Sentinel-2 harmonized surface reflectance uses bands B8 and B4 and scenes below 30% cloud cover, with no additional pixel cloud mask. See the `MODIS <https://developers.google.com/earth-engine/datasets/catalog/MODIS_061_MOD13Q1>`__ and `Sentinel-2 <https://developers.google.com/earth-engine/datasets/catalog/COPERNICUS_S2_SR_HARMONIZED>`__ catalogs.
    * - ``precipitation``, ``rainy-days``
      - ``chirps`` (default), ``br-dwgd``
      - Sum of daily rainfall in mm, or count of days with precipitation at or above ``--threshold`` (``rainy-days`` only, default 0.1 mm/day). A value up to one part in a million below the threshold also counts, so that a reading at the threshold stored as float32 or packed with a scale and offset stays rainy. Each cell needs daily coverage for the full month. CHIRPS uses the `daily final precipitation product <https://developers.google.com/earth-engine/datasets/catalog/UCSB-CHG_CHIRPS_DAILY>`__. BR-DWGD covers Brazil. Its packed precipitation is decoded before counting wet days. See the `BR-DWGD publisher's example <https://github.com/AlexandreCandidoXavier/BR-DWGD/blob/dff68cd4f80eee655164d741238422cc7e1a5a8f/notebooks/exemplo_google_earth.ipynb>`__.
    * - ``pet``
      - TerraClimate
      - Monthly reference evapotranspiration in mm from the ``pet`` band, scaled by 0.1. See the `TerraClimate catalog <https://developers.google.com/earth-engine/datasets/catalog/IDAHO_EPSCOR_TERRACLIMATE>`__.
    * - ``relative-humidity``
      - ``fldas`` (default), ``br-dwgd``
      - Monthly relative humidity in percent. FLDAS derives it from near-surface air temperature, specific humidity and surface pressure; the toolkit formula can yield values above 100% and preserves them. See the `FLDAS catalog <https://developers.google.com/earth-engine/datasets/catalog/NASA_FLDAS_NOAH01_C_GL_M_V001>`__. BR-DWGD gives the mean of the daily ``RH`` band for cells with every day of the month. Each day is decoded with the ``BAND_RH_MULT`` and ``BAND_RH_ADD`` properties of its image, and the packed fill value is masked.
    * - ``wind``
      - ``era5-land`` (default), ``br-dwgd``
      - Monthly mean wind speed at 2 m in m/s. For ERA5-Land, RUBEM takes the speed of each hourly pair of 10 m wind components, averages the speeds for cells with every hour of the month, then adjusts from 10 m to 2 m. Averaging speeds rather than components keeps opposite winds from cancelling. See the `ERA5-Land hourly catalog <https://developers.google.com/earth-engine/datasets/catalog/ECMWF_ERA5_LAND_HOURLY>`__. BR-DWGD gives the mean of the daily 2 m wind speed band ``u2`` for cells with every day of the month, with no height adjustment. Each day is decoded with the ``BAND_u2_MULT`` and ``BAND_u2_ADD`` properties of its image, and the packed fill value is masked.
    * - ``dem``
      - ``srtm`` (default), ``glo30``
      - Static elevation in m from SRTM or the Copernicus GLO-30 mosaic. The `Copernicus catalog <https://developers.google.com/earth-engine/datasets/catalog/COPERNICUS_DEM_GLO30_2024_1>`__ gives its attribution terms.
    * - ``soil``
      - ``--asset IMAGE_ID``
      - One static single-band image in the units supplied by its owner. Provide an image readable by your account.

The rainy-day run also writes :file:`rainy_days.txt` with two space-separated columns (calendar month and average wet-day count). Within each calendar month RUBEM first averages across years per cell, then averages with equal weight the catchment cells (value 1 in the clone) that have a count (inside ``--area`` when given). Use an equal-area grid for an area-weighted basin mean. To use the table as a model lookup, the period must cover all twelve months and each mean must be positive.

To compute the Class A pan coefficient, download wind and humidity as GeoTIFFs for the same period, then run the existing ``kp`` command. The ERA5-Land wind adjustment multiplies by approximately 0.748 using the short-grass reference profile in `FAO-56, equation 47 <https://www.fao.org/4/x0490e/x0490e07.htm>`__. Confirm that assumption for the study area. In Brazil, ``--source br-dwgd`` gives both inputs from the same daily gridded product, with the wind already at 2 m.

.. code-block:: console

    $ rubem preprocess gee --project my-ee-project --clone grid.tif -o wind --start 2020-01-01 --end 2021-01-01 wind
    $ rubem preprocess gee --project my-ee-project --clone grid.tif -o rh --start 2020-01-01 --end 2021-01-01 relative-humidity
    $ rubem preprocess kp --wind wind --humidity rh --fetch 20 --prefix kp -o kp

The `toolkit soil script <https://github.com/LabSid-USP/rubem-data-toolkit/blob/8b6a5d92aa4fb2fab92412b5c58e3caf1d73a761/solo/solo_eeapp.js>`__ identifies twelve project-owned images under ``projects/rubem-workspace-462117/assets/soil/``, including ``Clay``, ``Bulk_Density`` and ``Wilting_Point``. Public read access has not been verified. Check permissions, units and coverage with the provider before using an image. For example, an account with access can run:

.. code-block:: console

    $ rubem preprocess gee --project my-ee-project --clone grid.tif -o clay --prefix clay soil --asset projects/rubem-workspace-462117/assets/soil/Clay

Each run creates its output directory after every member has downloaded successfully. Choose a new directory for each variable or date range. :file:`provenance.json` records the recipe, source bands, scaling and masks, period, grid, member dates and UTC download time. :file:`manifest.csv` maps the source periods to output paths. A missing collection or month with no valid cells fails the run. To exercise a small live SRTM download with configured credentials, set ``RUBEM_GEE_PROJECT`` to your registered project and run ``pytest -m gee_live``.

Fill gaps in monthly NDVI
-------------------------

Use ``rubem preprocess fill-ndvi`` to fill missing NDVI cells on the clone grid. The method pairs each month with its land cover and fills each class using observations from that class, as described in section 3.1.5 and illustrated in Figure S6 of the `RUBEM supplementary document <https://doi.org/10.5281/zenodo.6614981>`__.

.. code-block:: console

    rubem preprocess fill-ndvi inputs/ndvi --prefix ndvi --land-cover inputs/cover \
        --land-cover-prefix lu --clone inputs/dem.map --first-step 1 --last-step 24 \
        --start-year 2005 --start-month 10 --output-dir outputs/filled-ndvi

Here step 1 is October 2005 and step 4 is January 2006. Each NDVI step in the inclusive range must exist. Each directory holds a RUBEM series in either PCRaster or GeoTIFF format. In the default ``annual`` mode, number the land cover files by calendar year (for example, :file:`lu00002005.tif` or :file:`lu000002.005`). Annual GeoTIFFs can also use the prefix followed directly by a four-digit year, such as :file:`landuse2005.tif`. For a step-numbered model land use series, pass ``--land-cover-mode steps``. A map takes effect at its numbered step and stays in effect until the next map, including when the selected NDVI range starts between two updates. Files with other names are not read. When a member is missing, the error names the file the command expects, or explains why the prefix leaves no room for that step, and lists the files in that directory that start with the prefix, so they can be renamed.

The command uses the following criteria in order, using only original observations in the selected range:

#. Use the mean of the valid NDVI cells of the class in the same month.
#. Use the arithmetic mean of the class means in both immediately adjacent months. At either end of the series, use the sole adjacent month if available. Adjacent months may straddle New Year.
#. Use the arithmetic mean of the available monthly means of the class in the target calendar year. Each observed month has equal weight, even if the number of valid cells differs. A class with gaps and no observations in that year causes the command to fail.

Band scale and offset are retained. When they differ between months, class means are combined in physical NDVI units. Valid zeroes contribute to the means and stay unchanged. A value equal to the raster's no-data value, a non-finite value, or a cell that an explicit GDAL mask band or a last alpha band marks invalid is a gap, as in ``rubem preprocess align``. Where land cover is missing, including outside its mask, there is no class to use, so existing NDVI values stay valid and gaps stay missing. Each input must match the clone geometry.

The command reads the inputs in two passes, first to collect observed means and then to write the result. Keep the input files fixed during the run. Choose a new output directory. It receives the completed series with its original names, geometry and projection, :file:`manifest.csv` mapping each monthly NDVI and land cover source to its output, and :file:`summary.csv` with columns ``step,class,criterion,cells`` and a row for each class filled. The command also logs the number of cells filled by each criterion for every step.

Python callers can run the same operation directly. It returns the paths of the filled maps in step order.

.. code-block:: python

    from rubem.preprocessing.fill_ndvi import fill_ndvi

    maps = fill_ndvi(
        "inputs/ndvi", "ndvi", "inputs/cover", "lu", "inputs/dem.map",
        "outputs/filled-ndvi", first_step=1, last_step=24,
        start_year=2005, start_month=10,
    )
