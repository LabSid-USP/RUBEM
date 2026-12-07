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

In the legacy script :file:`preprocessing/tif2map.py`, set ``outputType`` to the GDAL type for the desired value scale.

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

Checking rainfall stations before kriging
`````````````````````````````````````````

Use ``rubem preprocess check-stations`` on monthly rainfall depths from gauges in one climatically homogeneous region. The command tests each station for a break in its relation to the other stations, such as a change of gauge, observer or location, before the kriging spreads it over the grid. A flag marks a candidate break for review, not a proven error. Check the station history and the neighboring gauges around the reported year, then decide whether the break is real and whether to correct, shorten or exclude the record. The command never changes the station file. Streamflow rates and evapotranspiration series have not been validated for this test.

.. code-block:: console

    $ rubem preprocess check-stations stations.csv --start-year 1990 -o summary.csv --series series.csv
    $ rubem preprocess check-stations monthly.csv --stations-format long --delimiter , --start-year 1990 --start-month 7 --year-start-month 10 -o summary.csv --series series.csv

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

.. _preprocess-rainy-days:

Monthly rainy days from daily precipitation
```````````````````````````````````````````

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
`````````````````````````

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
