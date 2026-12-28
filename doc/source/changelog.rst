Release Notes
=============

This is the list of changes to RUBEM between each release. For full details, see the commit logs on the `Github page <https://github.com/LabSid-USP/RUBEM>`__.

For a list of known issues and their fixes, visit the `Github issues page <https://github.com/LabSid-USP/RUBEM/issues>`__.

Unreleased
----------

The format follows `Keep a Changelog <https://keepachangelog.com/en/1.1.0/>`__.

Added
`````

- Added ``rubem calibrate --sensitivity-check`` and the Python ``sensitivity_check()`` runner to measure each free parameter against the search starting point. The check writes :file:`sensitivity.json` and identifies parameters with unchanged series and simulations that failed (`#362 <https://github.com/LabSid-USP/RUBEM/issues/362>`__).
- Added the optional coupling with MODFLOW-2005 through the PCRaster MODFLOW
  extension (``MODFLOW`` section, format 1.0 ``modflow``; ignored when absent
  or disabled, and reported as ignored when present but disabled). The
  recharge of each step feeds the RCH package, one step being one stress
  period of the days of its month, and the leakage from the aquifer to the RIV
  cells becomes ``bfw``, in mm, while the saturated-zone reservoir is no
  longer updated; GHB, DRN and BCF wetting shape the heads. Layers are listed
  from the top down and numbered like MODFLOW (at most 9), with explicit layer
  lists for every package; the configuration refuses ``LAYCON`` 1 below the
  top layer, wetting on layers that are not ``LAYCON`` 1 or 3 and a transient
  layer without the storage its type reads, and the validation checks the
  geometry, the heads against the bottoms and the no-data markers, the
  physical ranges of conductivity maps and of the storage maps each layer
  type reads (only those files must exist), Float32 conductivity
  table values, WETDRY rasters and finite, non-negative package conductances. It
  reports river cells whose bed lies outside their layer and
  blocks, even with ``-s``, a missing input file or a missing MODFLOW runtime
  (the extension and ``mf2005``, both in the conda-forge ``pcraster``
  package). MODFLOW runs in ``<output>/modflow``, removed after the last step;
  heads, river exchange, storage, drain flow and an experimental root-depth
  coupling with the water table are written as raster series selected in the
  section. Each configured substep runs with one native MODFLOW time step;
  river exchange is integrated over every substep for monthly baseflow,
  river/storage/drain diagnostics are monthly mean rates, and heads are the
  final values. A solver failure at any substep raises an error naming its
  period and substep. All layers must share ``compute_conductivity``, which
  the extension applies globally. Universal lookup intervals ``[,]`` and
  ``<,>`` are accepted and preserved in candidate tables. Conductivities must
  be positive and storage coefficients non-negative on the cells they are
  used on, checked at run time on the Float32 values as well, so a calibration
  candidate that rounds to zero is refused instead of failing to converge;
  the calibrator's own bounds apply the same Float32 limits. An empty
  ``wetting.layers`` list is refused. ``rubem calibrate``
  runs the coupled model whenever the configuration enables it and searches
  or fixes the MODFLOW parameters
  named in ``--bound`` and ``--fix`` (``modflow.layers.<n>.specific_yield``,
  ``modflow.layers.<n>.specific_storage``, ``modflow.layers.<n>.kh.<class>``,
  ``modflow.river.<i>.conductance``). The new Groundwater Coupling page
  documents the exchange, the keys, the rules, the outputs, conversion of
  anisotropy and specific-storage source rasters, and the prescribed river
  boundary's limitation for the combined basin water balance. The Batalha
  example's preparer (``examples/batalha_modflow``) takes the delivered
  configuration as ``--source`` and has two profiles: ``scientist`` emits it
  unchanged for the three branches, for parity checks against the
  prototypes, and ``answered`` (default) applies its author's answers of
  2026-10-13 (anisotropy and conductivity suffixes, filled initial heads, GHB
  variants, wetting repairs, solver and time-stepping overrides), a window
  start and a source-step offset for series that begin earlier, and a new
  sample id on a station cell. Its README documents the layout of the
  unpublished delivery of 2026-11-03 that the optional Batalha test reads,
  and ``delivery-2026-11-03.sha256`` (``prepare.py --hashes``) lists the
  SHA-256 of the files the test compares its inputs with
  (`#356 <https://github.com/LabSid-USP/RUBEM/issues/356>`__).
- Added ``rubem preprocess project-land-cover`` to generate scenario NDVI and nominal land cover maps from a soil loss tolerance and historical NDVI samples (`#378 <https://github.com/LabSid-USP/RUBEM/issues/378>`__).
- Added ``--nodata VALUE`` to ``rubem preprocess tif2map`` and ``tif2mapseries``, which replaces the declared no-data value of every input GeoTIFF for the conversion. Both commands stop before writing any map when an input's data type cannot store the value exactly (`#388 <https://github.com/LabSid-USP/RUBEM/issues/388>`__).
- Added ``rubem preprocess check-stations``, which tests monthly rainfall stations for breaks before kriging: each station is compared with the regional vector of Hiez (1977) fitted on the other stations, and the cumulative deviations of its annual ratio to that reference give Buishand's Q and R statistics, the extreme year and a flag at a chosen significance level. A summary CSV has one row per station, and an optional series CSV has the double mass and cumulative deviation columns per station and year; ``rubem.preprocessing.station_consistency.check_stations`` runs the same check from Python (`#386 <https://github.com/LabSid-USP/RUBEM/issues/386>`__).
- Added ``rubem preprocess align`` to reproject and resample a raster or directory onto the exact clone grid, with value-scale-aware resampling, ``--band`` selection for multi-band sources, a warning when interpolation mixes neighboring cells, and checks for incomplete coverage (`#384 <https://github.com/LabSid-USP/RUBEM/issues/384>`__).
- Added ``rubem preprocess rainy-days`` to build the monthly lookup table from daily station records or clone-masked precipitation rasters (`#385 <https://github.com/LabSid-USP/RUBEM/issues/385>`__).
- Added optional Earth Engine preprocessing commands to download monthly hydrological inputs and static rasters directly on the clone grid, with source provenance (`#377 <https://github.com/LabSid-USP/RUBEM/issues/377>`__).
- Added ``rubem preprocess fill-ndvi`` to fill monthly NDVI gaps using observed means by land cover class and report which criterion filled each class (`#383 <https://github.com/LabSid-USP/RUBEM/issues/383>`__).
- Added ``rubem calibrate``: a differential evolution (SciPy) over the free
  calibration parameters, with ``w3`` derived from the other two weights,
  minimizing ``1000 (100 (1 - NSE))^2`` on the station series of one output
  variable (``arn`` by default) against an observed series given in the table
  layout of the model's time series or as a PCRaster time series with its
  header. Negative, ``-9999`` and PCRaster missing values are gaps; a spin-up
  window, per-run bounds (``--bound``), fixed parameters (``--fix``), the
  stations of the objective (``--stations``) and the initialization, strategy
  and polishing of the search are options. Every candidate runs in a fresh
  spawned worker through the Python API, and the run directory receives
  ``observed.csv``, ``evaluations.csv``, ``stations.csv``,
  ``best_<variable>.csv``, ``result.json`` and ``<config>-calibrated.json``,
  with progress lines on the terminal. SciPy comes with the optional extra
  ``rubem[calibration]``. The calibration page of the documentation describes
  the method, the evaluation budget, the fixed drainage network a calibration
  on ``arn`` needs and the process model; a ``dataset`` pytest marker with the
  ``RUBEM_DATASET_DIR`` convention carries a smoke test on the Ipojuca basin
  (`#343 <https://github.com/LabSid-USP/RUBEM/issues/343>`__).
- Calibrations now draw and log a 32-bit seed when none is supplied.
  The new :file:`provenance.json` records the seed, resolved settings, inputs
  and software environment before the search starts, including for interrupted
  runs. Completed runs link to it from :file:`result.json`
  (`#358 <https://github.com/LabSid-USP/RUBEM/issues/358>`__).
- Calibrations now publish :file:`evaluations.csv` before the search and
  refresh it atomically after each generation.
  Interrupted or failed calibration searches save the best recorded
  parameters, station metrics and calibrated configuration. The new
  ``termination`` field in :file:`result.json` identifies how the search
  ended, including convergence, the generation limit or a stalled best NSE.
  A finished search also preserves its summary if the final model
  run for ``best_<variable>.csv`` fails
  (`#359 <https://github.com/LabSid-USP/RUBEM/issues/359>`__).
- Added relative and absolute calibration tolerances and an optional stopping
  rule for a stalled best NSE. A wholly failed initial population or generation
  ends the search immediately. The summary records the tolerances, window and
  minimum gain alongside SciPy's success flag. Generation logs include the
  batch's failure count and elapsed time
  (`#360 <https://github.com/LabSid-USP/RUBEM/issues/360>`__).
- Added ``rubem calibrate --resume`` and ``CalibrationSettings(resume=True)`` to restart a search from its last completed generation. The evaluation table and result include every attempt (`#361 <https://github.com/LabSid-USP/RUBEM/issues/361>`__).
- Added ``rubem run --allow-blocking-problems``, which runs the model even when the input
  validation finds blocking problems: the same checks run, every problem is still reported
  (the non-blocking ones as warnings, the blocking ones as errors, followed by one error line
  stating that the simulation continues despite them) and the run goes on instead of stopping
  with exit code 1. The option cannot be combined with ``-s``, which skips the checks it
  reports (usage error, exit code 2), and the deprecated ``rubem -c <config>`` spelling does
  not take it. ``ModelConfiguration(..., allow_blocking_problems=False)`` is the library
  counterpart and keeps the full list in ``ModelConfiguration.problems``; ``Model.from_file``
  and ``Model.from_config`` of ``rubem.api`` take the same keyword and an isolated run
  rebuilds the configuration with it. ``rubem calibrate --allow-blocking-problems``, and
  ``CalibrationSettings(allow_blocking_problems=True)``, do the same for a calibration,
  whose inputs are validated once before the search and never again by the workers; the
  value is recorded under ``settings`` in :file:`result.json`, since the parameters it
  reports were fitted on inputs the validation rejected
  (`#352 <https://github.com/LabSid-USP/RUBEM/issues/352>`__).
- Added ``rubem.api``, the public Python surface: ``Model.from_file`` and
  ``Model.from_config`` load a configuration file or document, ``Model.run()``
  runs the simulation in the current process and ``Model.run_isolated()`` in a
  fresh spawned subprocess, both returning a ``RunResult`` that lists the
  rasters, time series and metadata the run wrote, enumerated from the
  configuration. Importing the module needs neither PCRaster nor GDAL; running
  without them raises ``ImportError`` with the installation guidance.
  ``ConfigurationError`` now survives pickling with its problems
  (`#341 <https://github.com/LabSid-USP/RUBEM/issues/341>`__). The Python API
  page documents the stability policy, the process model and how to run in
  parallel.
- Added ``rubem preprocess kp``, which builds the Class A pan coefficient series from wind
  speed and relative humidity raster series and a fetch distance with the formula of the
  published model (supplement S29), through the shared raster I/O of the preprocessing tools;
  a member with a non-positive coefficient refuses the whole run, cells above the configured
  ``kp`` range are warned about. The model's ``get_pan_coef_et_open_water_area`` now delegates
  to the same implementation (`#330 <https://github.com/LabSid-USP/RUBEM/issues/330>`__).
- Added the comparison of ``GRID.grid`` (``raster_info.grid_size``) with the pixel size of the
  clone when the reference coordinate reference system is projected: the linear unit is
  converted to metres and a relative difference above ``1e-6`` on either axis blocks the run;
  a geographic or absent system leaves the declared value as given and logs the raster
  resolution (skipped with ``-s``; `#329 <https://github.com/LabSid-USP/RUBEM/issues/329>`__).
  The user guide states that ``grid`` is the metric cell size the user asserts.
- Added the ``paper`` conformity tests (``tests/paper``, marker ``paper``):
  equation tests of the process functions against the journal supplement
  (S3, S5 to S20 and S22 to S33), model-level tests of the rules the model
  applies inline (open water, impervious and saturated cells, total and
  routed discharge, crop coefficient threshold) and an independent float64
  reference of one monthly step compared cell by cell with the model on the
  synthetic dataset (`#332 <https://github.com/LabSid-USP/RUBEM/issues/332>`__).
- Added the validation of the weighted runoff coefficient domain
  ``C_wp <= 1``: for every pair of a land use class and a soil class the
  slope-free part of the coefficient is computed from the Manning roughness,
  the wilting point, the impervious and open water fractions and the weights
  ``w1``, ``w2`` and ``w3``; a pair at or above 1 blocks the run, a pair that
  only the slope term can push above 1 is reported with the slope threshold,
  and a wilting point at or above 1 blocks (skipped with ``-s``;
  `#328 <https://github.com/LabSid-USP/RUBEM/issues/328>`__). The user guide
  states the domain next to the weights.
- Added the optional ``RASTERS.georeference`` raster whose coordinate
  reference system is written to the GeoTIFF outputs; the clone and the
  georeference must share the DEM geometry, rotated grids are refused when
  PCRaster maps are written, and a GeoTIFF that cannot be written is removed
  instead of being left half-written.
- Added content validation of the inputs (skipped with ``-s``): lookup tables
  must parse, ``dg``, ``Zr``, ``Tsat``, ``manning`` and the rainy days must
  be positive, the rainy days must cover the twelve months, ``Tcc > Tw`` for
  every class; ``kp`` must be positive and NDVI below 1 in every cell,
  ``ndvi_max > ndvi_min`` per cell, sample identifiers contiguous from 1; the
  precipitation, ETP and Kp series must cover every simulated step and the
  NDVI and land use series the first one. Blocking problems raise
  ``ConfigurationError``; ``kc_max < kc_min``, later NDVI/land use gaps and
  area fractions not adding up to 1 are reported as warnings.
- Added ``ModelConfigurationFile``, the legacy JSON file as a validated
  model: the spellings found in circulating files are accepted as aliases
  (``K_sat``, ``T_ini``, ``w1``, ``kcmin``, ...), unknown keys are reported
  and ignored, duplicated keys are reported (the last value still wins), and
  relative paths are anchored on the directory of the JSON file
  (``ModelConfiguration.load(path)``) or on an explicit ``base_dir``.
- Added the model of configuration file format 1.0
  (``ModelConfigurationFileV1``: strict keys, ``version``, ``metadata``, ISO
  ``simulation_period``, the dated, monthly and directory raster series
  specifications, ``model_simulation_output`` with per-format selections) and
  its conversions from and to the legacy file. The format is not yet read by
  the loader nor exposed on the command line.
- Resolved the raster series to one path per step through resolvers
  (directory, dated and monthly series; ``MissingStep`` markers instead of
  exceptions), used by the model for every series; the legacy directory
  series resolve to the same PCRaster file names as before.
- Activated configuration format 1.0: a file with ``version`` is read as such
  (strict keys, duplicated keys rejected), raster series and time series are
  selected independently with their formats (CSV converts the ``.tss`` files,
  PCRasterTSS keeps them, both do both), ``metadata.json`` is written next to
  the outputs, ``rubem config schema`` prints the 1.0 schema by default and
  ``rubem config migrate`` converts a legacy file (paths rebased onto the
  destination, atomic write, ``--force`` to overwrite).
- Started the preprocessing overhaul: ``rubem preprocess`` sub-command
  (``info`` describes a raster), shared raster I/O with explicit contracts
  (atomic writes, natural ordering, geometry checks, collision detection,
  all-no-data policy, ``manifest.csv``), and the legacy scripts no longer run
  at import time.
- Added ``rubem preprocess tif2map``, ``tif2mapseries`` and ``mapseries2tif``
  (``rubem.preprocessing.conversions``): value scale by option, natural file
  order, PCRaster 8.3 naming, geometry checks against a clone, no-data
  policy, georeference for the GeoTIFF outputs; the legacy modules
  ``tif2map``, ``tif2pcrtss`` and ``pcrtss2tif`` are deprecated.
- Added ``rubem preprocess minmax`` (``rubem.preprocessing.minmax_series``):
  per-cell minimum and maximum of a raster series ignoring missing cells,
  with the geometry checked across the series; the legacy ``minmax`` module
  is deprecated.
- Added ``rubem preprocess krige`` (``rubem.preprocessing.kriging_series``,
  optional ``rubem[preprocessing]`` extra): ordinary kriging of station
  series onto the clone grid, one map per step, reading the legacy matrix
  layout or a long ``step;id;x;y;value`` layout, with the negative-value
  policy (clamp by default), the kriging metric derived from the clone's
  coordinate reference system and the variogram settings; the legacy
  ``kriging`` module is deprecated.
- Accepted GeoTIFF input rasters and series (``.tif``/``.tiff``): rasters are
  read through GDAL onto the clone grid, a GeoTIFF clone sets the grid
  through its geometry, GeoTIFF series members are named like the model
  outputs, sample locations may be a GeoTIFF, and every input raster must
  share the clone geometry and coordinate reference system.
- Added the spatial aggregation of the time series in configuration format
  1.0 (``time_series_samples.aggregation``): ``point`` (as before),
  ``subcatchment`` (the catchment upstream of each sample over the LDD) and
  ``zones`` (a ``rasters.zones`` raster, ids remapped to ``1..N`` and
  recorded in ``zones_mapping.csv``); non-point tables are named
  ``tss_<variable>_<aggregation>``.
- Added the optional ``lai_max`` lookup table (``TABLES.lai_max``, format 1.0
  ``lookup_tables.lai_max``) with the maximum leaf area index of each land use
  class, selected by the constant ``lai_max_from_table`` (default ``false``:
  the ``lai_max`` constant is used as before). When read, the table must be
  positive, at most the admissible maximum of the constant and keyed by the
  classes of the area fraction tables (skipped with ``-s``); the switch
  without a table blocks the run even with ``-s``, and a table without the
  switch is reported as ignored
  (`#353 <https://github.com/LabSid-USP/RUBEM/issues/353>`__).

Changed
```````

- Library operations raise exceptions instead of exiting: the runtime, preprocessing and calibration dependency checks raise ``MissingDependencyError`` (an ``ImportError``) instead of ``SystemExit``, and only the command line turns it into an exit. Error messages from ``migrate_legacy_file()`` and ``calibrate()`` no longer name command-line options; the CLI adds ``--force`` and ``--workers`` hints. The functions of the legacy preprocessing scripts keep the caller's working directory, and ``tif2map()`` and ``pcrTss2Tif()`` report each source path through an optional ``on_file`` callback, and Ruff rejects command-line imports in library modules. The configuration file check moves to ``rubem.validation.config_path.validate_config_path()``, which raises ``ValueError``; the ``--configfile`` option translates it and no longer reports unexpected errors as invalid arguments (`#406 <https://github.com/LabSid-USP/RUBEM/issues/406>`__, `#407 <https://github.com/LabSid-USP/RUBEM/issues/407>`__).
- The model overview states, next to the equations they modify, the six rules the model applies
  beyond the published formulation and confirmed by the model authors: the zero floor of the
  root zone storage, the saturated root zone of open water cells, the saturation-excess runoff
  ``SR = P - I``, the cap of the open water evapotranspiration at the precipitation and the zero
  floor of the open water runoff, the constant impervious evapotranspiration ``i_imp`` (1 to
  3 mm), and the domains ``kp > 0`` and ``0 <= C_wp <= 1``
  (`#331 <https://github.com/LabSid-USP/RUBEM/issues/331>`__).
- The station time series the model keeps as PCRaster ``.tss`` files carry the
  PCRaster header (title, number of columns, ``timestep`` line and one line per
  station id), so PCRaster's own tools read them; the CSV conversion reads the
  header, refuses a file without it or whose ids differ from the configured
  stations, and converts the data rows only, leaving the CSV tables unchanged
  (`#347 <https://github.com/LabSid-USP/RUBEM/issues/347>`__).
- The impervious area interception ``i_imp`` must lie between 1 and 3 mm, the range of the
  published formulation (`#327 <https://github.com/LabSid-USP/RUBEM/issues/327>`__);
  the model overview and the user guide state the same range.
- Packaged RUBEM with ``pyproject.toml``: ``pip install`` support, the
  ``rubem`` console script and a single PEP 440 version source.
- Stated the license expression consistently as ``GPL-3.0-or-later`` (the
  source headers' "version 3 or any later version") in ``CITATION.cff``,
  the README and the FAQ; the license itself is unchanged.
- Rebuilt the CI (lint, OS/Python matrix, documentation build, packaging
  smokes) and updated the documentation build mechanics.
- Enabled time series per output variable and made the CSV conversion
  transactional over the run's own ``.tss`` files.
- Gave ``rubem.cli.main`` an argument list parameter, removed the PyInstaller
  launcher module, and made the GeoTIFF writer reject unsupported formats.
  Run the model with ``rubem`` or ``python -m rubem``; executing the package
  directory as a script (``python rubem``) is no longer supported.
- Moved the package to ``pathlib`` (enforced by ruff's ``PTH`` and ``UP``
  rules); every public path parameter accepts ``str`` or ``os.PathLike``, and
  ``bytes`` paths are deprecated (accepted with a ``DeprecationWarning`` for
  one minor release).
- Rebuilt the configuration value objects (``SimulationPeriod``,
  ``RasterGrid``, ``CalibrationParameters``, ``InitialSoilConditions``,
  ``ModelConstants``) as frozen Pydantic models with the same keywords,
  attributes and messages; ``pydantic`` is now a runtime dependency. New
  checks: the grid size must be finite with a finite square, the FPAR bounds
  must satisfy ``0 < min < max < 1`` and ``lai_max`` must be positive.
- Rebuilt the output configuration objects as Pydantic models:
  ``OutputVariables`` holds ``OutputVariable`` objects (attribute access; the
  dictionary-style ``get()`` is deprecated), ``OutputDataDirectory`` creates
  the directory in ``ensure_exists()`` rather than on construction, and
  ``OutputRasterBase.from_file()`` reads the geometry.
- Rebuilt the input file objects (``InputRasterFiles``,
  ``InputRasterSeries``, ``InputTableFiles``) as frozen Pydantic models with
  the same keywords, attributes and exceptions; validation problems are
  ``Problem`` objects and ``ConfigurationError`` carries the blocking ones.
- Rebuilt the application settings as a plain Pydantic model
  (``AppSettings.default()`` selects the ``PYTHON_ENVIRONMENT`` file at call
  time; the ranges singleton is gone) and made the command line report an
  invalid configuration with its message instead of a traceback.
- Moved the command line to Typer: ``rubem run -c <config> [-s]`` runs a
  simulation and ``rubem config schema --format legacy`` prints the JSON
  Schema of the configuration file; ``rubem -c <config>`` still works for one
  minor release with a deprecation warning. ``typer`` is a runtime
  dependency.
- Hardened the supply chain: every GitHub Action is pinned to a commit SHA
  and checked by a blocking ``workflow-lint`` job (actionlint, zizmor, pin
  check); checkouts no longer persist credentials; an OpenSSF Scorecard
  workflow publishes its results; releases are signed with Sigstore, carry a
  build provenance attestation, a CycloneDX SBOM of the published wheel and
  the conda inventory of the byte-exact environment.
- Wrote ``metadata.json`` only after a successful format 1.0 run instead of
  while loading the configuration, made every ``GENERATE_FILE`` flag required
  again in the legacy file (as before the Pydantic rewrite), and restricted
  ``rubem preprocess krige --variogram-model`` to ``spherical``,
  ``exponential`` and ``gaussian``, the models the variogram fit and the
  interpolation share.

Fixed
`````

- The terrain slope of the runoff coefficient of permeable areas (equation S9) is now in percent, as the formulation and its WetSpass-M origin take it; the model used PCRaster's rise over run, so ``S / (10 + S)`` almost vanished on a DEM in metres and was almost 1 on a DEM in degrees. The horizontal unit of the DEM is identified from its coordinate reference system: a grid in degrees, or a grid without one (the default, assumed to be in degrees unless its coordinates cannot be, in either the ±180° or the 0–360° convention; a grid without one that can be in degrees and whose cell size equals the declared ``grid`` in metres stops the validation as ambiguous), is converted to metres with the length of a degree at the latitude of each row (a geographic system in grads is converted to degrees first), and the unit is reported to the user; except on a projected system in metres, a warning recommends one. Values of ``w3`` calibrated before this change are not comparable and must be calibrated again. A calibration checkpoint now records the model formulation among its settings, and ``--resume`` stops with an error on a checkpoint of another formulation or of none, which includes every checkpoint written before this change; a version that predates the check refuses a newer checkpoint as well (`#413 <https://github.com/LabSid-USP/RUBEM/issues/413>`__).

- Kept valid ``-9999`` cells as data in ``rubem preprocess tif2map`` and ``tif2mapseries``, which used ``-9999`` as their own missing-value marker and erased those cells even when the GeoTIFF declared another no-data value or none. Both commands now log, per file, the number of ``-9999`` cells kept as data, Boolean and LDD maps reject them, and integer maps reject values that overflow a signed 32-bit integer or equal its reserved missing value. Both commands also reject a complex input before writing any map, where they used to drop its imaginary part (`#388 <https://github.com/LabSid-USP/RUBEM/issues/388>`__).
- Corrected the Gaussian variogram range in ``rubem preprocess krige`` so
  interpolation uses the curve fitted to the station data
  (`#387 <https://github.com/LabSid-USP/RUBEM/issues/387>`__).
- Fixed the regression test oracle (corrected fixture inputs, structured
  comparators, byte-exact reproduction on a frozen environment).
- Stopped changing the process working directory during a run; time series
  and raster outputs are addressed by absolute paths.
- Exported time series only after a successful run, replaced library
  ``print()`` calls with log records, and fixed the output summary flags.
- Failed clearly when the first NDVI or land-use raster cannot be read.
- Honoured ``RASTER_FILE_FORMAT.map_raster_series`` (PCRaster maps can now be
  disabled; a configuration with output variables but no raster format is
  rejected), added the optional ``RASTER_FILE_FORMAT.no_data_value`` for the
  GeoTIFF series (default ``-9999``), and matched raster series file names
  with the prefix taken literally.
- Corrected the spelling of ``Interception.get_reflectances_simple_ratio``,
  ``soil_moisture_content_wilting_point`` and the
  ``rubem.file._file_conversions`` module; the old names still work for one
  minor release and emit a ``DeprecationWarning``.
- Closed the validation gaps found in review: no-data values must fit a
  Float32 band, format 1.0 dates must be ISO strings, dated raster ranges are
  compared by month and sorted before the overlap check, lookup tables must
  have one key column with numeric interval bounds, ``ndvi_max`` cells equal
  to 1 are rejected, the blocking content rules only apply to the simulated
  window, the legacy file accepts the documented ``Kp``, ``K_c_min`` and
  ``K_c_max`` spellings, path-like values and rejects two spellings of one
  key, the legacy JSON schema advertises the ``DD/MM/YYYY`` dates, nested
  output variables agree with ``tss`` and their field, relative series
  directories are frozen at construction, a time-series-only configuration
  is no longer reported as producing no output, and the cached application
  settings are read-only.
- Reported a ``ValueError`` raised by the run or by the CSV export as an
  unexpected failure (with its traceback) instead of an invalid configuration,
  gave ``rubem preprocess info`` the same error handling as the other
  subcommands, and normalised ``bytes`` and bytes-valued path-like inputs in
  ``as_path()`` and ``tss2csv()``.
- Preprocessing: directional maps keep fractional values, south-up or
  mirrored geometries are refused, geometry checks compare the coordinate
  reference system, ``mapseries2tif`` checks the geometry without a
  georeference and promotes the band type when the no-data value does not
  fit the source type, a stale ``manifest.csv`` or skipped member never
  survives a rerun, ``minmax`` refuses identical output paths, and kriging
  fits the variogram with the great-circle distance on geographic
  coordinates, rejects non-finite station cells and stations sharing a
  coordinate.
- GeoTIFF inputs: ``.map`` LDD rasters are converted with ``pcr.ldd`` again,
  series members are checked against the clone's coordinate reference
  system, members are found regardless of the extension case, flipped clone
  transforms are refused, sample and zone identifiers must fit a 32-bit
  integer, and the point-sampling field is released once the writers hold
  the file path.
- CI: the Scorecard job reads the repository again, the release SBOM is
  generated from an environment holding only the wheel, the pre-commit file
  hooks run in the lint job, and ``.editorconfig`` leaves the PCRaster
  series members alone.
- CI: pushes to ``main`` no longer cancel each other (one concurrency group
  per commit; pull request runs still supersede each other), and the Codecov
  statuses carry explicit thresholds (``codecov.yml``: the project value may
  move by 0.5%, the patch status is informational; the hard gate stays
  pytest-cov's ``fail_under``).
- Outputs and inputs: a GeoTIFF output whose valid cell equals the no-data
  value fails the run instead of reading back as missing, a categorical
  GeoTIFF input (soil, land use, LDD, samples, zones) with a non-integer
  value or one outside the 32-bit integer range is refused at validation
  and at read time instead of being rounded or wrapped, a valid ``False``
  cell of a boolean GeoTIFF is no longer read as missing, and the ``.tss``
  to CSV conversion checks the column count of every data row.
- Preprocessing: ``minmax`` writes the common type of the series' bands
  (Float64 sources no longer overflow to ``inf`` in a Float32 output),
  kriging removes a stale ``manifest.csv`` before writing, and the unused
  ``--seed`` option of ``rubem preprocess krige`` is gone (nothing in the
  kriging path draws random numbers, and it reseeded the process's global
  NumPy generator).
- Configuration: the ``logging`` settings of the cached ``AppSettings`` are
  read-only all the way down (``get_setting`` and ``model_dump`` hand out
  plain copies), and the per-variable output flags follow Pydantic's bool
  parsing (``"false"`` disables a variable instead of enabling it; an
  unparsable string is rejected).
- Interception: positive monthly precipitation reaches the denominator of the
  interception-rate equation unchanged; the ``1e-5`` guard against a zero
  precipitation was being added to every value
  (`#319 <https://github.com/LabSid-USP/RUBEM/issues/319>`__). The golden
  fixtures were regenerated (see ``tests/fixtures/AUDIT.md``).
- Evapotranspiration: a cell whose NDVI equals ``1.1 * NDVI_min`` takes the
  ``kc_min`` branch of the crop coefficient, as documented, instead of a
  crop coefficient of zero
  (`#320 <https://github.com/LabSid-USP/RUBEM/issues/320>`__). The reference
  dataset has no cell on the threshold, so the golden fixtures are unchanged.
- Baseflow: the recession baseflow is limited to the water available in the
  saturated zone (``TU_S`` of the previous step plus the recharge), so the
  saturated-zone storage can no longer become negative
  (`#322 <https://github.com/LabSid-USP/RUBEM/issues/322>`__).

Removed
```````

- ``rubem.validation.cli_validators.file_path_cli_arg_validator()``, the argparse check of the configuration file path: the ``--configfile`` option calls ``rubem.validation.config_path.validate_config_path()`` instead (`#406 <https://github.com/LabSid-USP/RUBEM/issues/406>`__).
- Replaced the PyInstaller bundles with sdist/wheel distributions verified by
  the release pipeline.

Version 0.9.0-beta.3
---------------------

**Date**: Mar 21, 2024

- `@soaressgabriel <https://github.com/soaressgabriel>`__ Fix unsuccessful execution without station locations map (`#123 <https://github.com/LabSid-USP/RUBEM/pull/123>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ Implement a configuration system within the application that can handle multiple formats (`#103 <https://github.com/LabSid-USP/RUBEM/pull/103>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ Fix error in the description of the series of rasters resulting from the model simulation (`#129 <https://github.com/LabSid-USP/RUBEM/pull/129>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ Rename "Total Runoff" resulting raster series to "Accumulated Total Runoff" (`#130 <https://github.com/LabSid-USP/RUBEM/pull/130>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ Remove unused input directory specification from doc pages (`#134 <https://github.com/LabSid-USP/RUBEM/pull/134>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ [tests] Add integration test for Sphinx documentation build (`#136 <https://github.com/LabSid-USP/RUBEM/pull/136>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ [tests] Migrate tests from `unittest` to `pytest` (`#137 <https://github.com/LabSid-USP/RUBEM/pull/137>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ Add validation rules for input rasters (`#111 <https://github.com/LabSid-USP/RUBEM/pull/111>`__);
- `@dependabot <https://github.com/dependabot>`__ [actions] Bump actions/checkout from 2 to 4 (`#138 <https://github.com/LabSid-USP/RUBEM/pull/138>`__);
- `@dependabot <https://github.com/dependabot>`__ [actions] Bump github/codeql-action from 1 to 3 (`#139 <https://github.com/LabSid-USP/RUBEM/pull/139>`__);
- `@dependabot <https://github.com/dependabot>`__ [actions] Bump actions/setup-python from 2 to 5 (`#140 <https://github.com/LabSid-USP/RUBEM/pull/140>`__);
- `@dependabot <https://github.com/dependabot>`__ [actions] Bump conda-incubator/setup-miniconda from 2 to 3 (`#141 <https://github.com/LabSid-USP/RUBEM/pull/141>`__);
- `@dependabot <https://github.com/dependabot>`__ [actions] Bump actions/stale from 3 to 9 (`#142 <https://github.com/LabSid-USP/RUBEM/pull/142>`__);
- `@dependabot <https://github.com/dependabot>`__ [actions] Bump codecov/codecov-action from 2 to 4 (`#143 <https://github.com/LabSid-USP/RUBEM/pull/143>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ [doc] Add Zenodo DOI badges to README and documentation (`#145 <https://github.com/LabSid-USP/RUBEM/pull/145>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ Add optional specification of a LDD raster in the model simulation configuration (`#132 <https://github.com/LabSid-USP/RUBEM/pull/132>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ Make timespans human-readable (`#148 <https://github.com/LabSid-USP/RUBEM/pull/148>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ Fix checking for files in the output directory when it doesn't exist (`#149 <https://github.com/LabSid-USP/RUBEM/pull/149>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ [readthedocs] Fix Read the Docs Sphinx build (`#152 <https://github.com/LabSid-USP/RUBEM/pull/152>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ Wrap PCRaster's raster file, raster series and lookup table reading functions (`#153 <https://github.com/LabSid-USP/RUBEM/pull/153>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ Remove DEM raster (GeoTIFF) from simulation configuration and model report (`#154 <https://github.com/LabSid-USP/RUBEM/pull/154>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ Make sample points raster in model simulation configuration optional (`#150 <https://github.com/LabSid-USP/RUBEM/pull/150>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ Enable export of the resulting Total Runoff (RNF) raster series and time series (`#147 <https://github.com/LabSid-USP/RUBEM/pull/147>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ [doc] Update Code of Conduct links (`#160 <https://github.com/LabSid-USP/RUBEM/pull/160>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ [doc] Update README with latest information and links to doc (`#161 <https://github.com/LabSid-USP/RUBEM/pull/161>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ [doc] Update copyright information in LICENSE file (`#162 <https://github.com/LabSid-USP/RUBEM/pull/162>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ [doc] Use Citation File Format `CITATION.cff` instead of BibTeX entries (`#164 <https://github.com/LabSid-USP/RUBEM/pull/164>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ Configure logging settings based on a configuration file (`#156 <https://github.com/LabSid-USP/RUBEM/pull/156>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ Rename `modules` to `hydrological_processes` and update imports (`#165 <https://github.com/LabSid-USP/RUBEM/pull/165>`__);
- `@dependabot <https://github.com/dependabot>`__ [actions] Bump softprops/action-gh-release from 1 to 2 (`#168 <https://github.com/LabSid-USP/RUBEM/pull/168>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ Refactor codebase and adopt common conventions of open source Python projects (`#167 <https://github.com/LabSid-USP/RUBEM/pull/167>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ [readthedocs] Update build os  and Python versions in `.readthedocs.yaml` (`#177 <https://github.com/LabSid-USP/RUBEM/pull/177>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ [readthedocs] Fix Read the Docs Sphinx build II (`#175 <https://github.com/LabSid-USP/RUBEM/pull/175>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ Implement Relative import for source files within model directory (`#172 <https://github.com/LabSid-USP/RUBEM/pull/172>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ Add check if selected GDAL driver is available before using it (`#173 <https://github.com/LabSid-USP/RUBEM/pull/173>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ Implement start date alignment for input raster series (`#178 <https://github.com/LabSid-USP/RUBEM/pull/178>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ [actions] Update build release workflow (`#185 <https://github.com/LabSid-USP/RUBEM/pull/185>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ Improve handling of file paths for absolute paths internally (`#187 <https://github.com/LabSid-USP/RUBEM/pull/187>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ [actions] Fix file paths in `build-release.yml` (`#188 <https://github.com/LabSid-USP/RUBEM/pull/188>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ [actions] Fix zip file path in build-release workflow (`#189 <https://github.com/LabSid-USP/RUBEM/pull/189>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__ [actions] Update hash computation command in `build-release.yml` (`#190 <https://github.com/LabSid-USP/RUBEM/pull/190>`__);

Version 0.2.3-beta.2
---------------------

**Date**: Jan 24, 2024

- `@soaressgabriel <https://github.com/soaressgabriel>`__: Fix error in the implementation of the Total Discharge equation (`#106 <https://github.com/LabSid-USP/RUBEM/pull/106>`__);

Version 0.2.2-beta.1
---------------------

**Date**: May 17, 2023

- `@soaressgabriel <https://github.com/soaressgabriel>`__: Add Paraíba do Sul dataset (`#86 <https://github.com/LabSid-USP/RUBEM/pull/86>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__: Update 'Initial Soil Conditions' subsection of the 'Soil Parameters' section of the user guide (`#88 <https://github.com/LabSid-USP/RUBEM/pull/88>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__: Update citation information (`#90 <https://github.com/LabSid-USP/RUBEM/pull/90>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__: Add missing information about conditions in the mathematical formulation of the model (`#92 <https://github.com/LabSid-USP/RUBEM/pull/92>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__: Update Sphinx documentation settings and packages (`#82 <https://github.com/LabSid-USP/RUBEM/pull/94>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__: Incorporate RuntimeError exception handling and logging in file reading operations (`#98 <https://github.com/LabSid-USP/RUBEM/pull/98>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__: Implement GitHub Actions Workflow for Building and Releasing Application (`#99 <https://github.com/LabSid-USP/RUBEM/pull/99>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__: Update of Issue and Pull Request Templates (`#101 <https://github.com/LabSid-USP/RUBEM/pull/101>`__);

Version 0.1.3-alpha
-------------------

**Date**: March 23, 2022

- `@soaressgabriel <https://github.com/soaressgabriel>`__: Fix errors and inconsistencies in doc pages (`#82 <https://github.com/LabSid-USP/RUBEM/pull/82>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__: Update copyright strings (`#81 <https://github.com/LabSid-USP/RUBEM/pull/81>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__: Replace download links for the datasets (`#80 <https://github.com/LabSid-USP/RUBEM/pull/80>`__);


Version 0.1.0-alpha
-------------------

**Date**: November 23, 2021

- `@soaressgabriel <https://github.com/soaressgabriel>`__: Update module doc string (`#27 <https://github.com/LabSid-USP/RUBEM/pull/27>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__: Add usage of configuration file via CLI (`#6 <https://github.com/LabSid-USP/RUBEM/pull/6>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__: Add reportMapSeries function (`#29 <https://github.com/LabSid-USP/RUBEM/pull/29>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__: Add user help documentation (`#60 <https://github.com/LabSid-USP/RUBEM/pull/60>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__: Add bug issue, feature request issue and pull request templates (`#67 <https://github.com/LabSid-USP/RUBEM/pull/67>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__: Add export format configuration (`#31 <https://github.com/LabSid-USP/RUBEM/pull/31>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__: Add dynamic readout of land use map-series files (`#30 <https://github.com/LabSid-USP/RUBEM/pull/30>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__: Add check if genTss files is enabled (`#50 <https://github.com/LabSid-USP/RUBEM/pull/50>`__);
- `@LINAMARIAOSORIO <https://github.com/LINAMARIAOSORIO>`__: Add documentation strings to code (`#57 <https://github.com/LabSid-USP/RUBEM/pull/57>`__);
- `@LINAMARIAOSORIO <https://github.com/LINAMARIAOSORIO>`__: Add input data preprocessing scripts (`#58 <https://github.com/LabSid-USP/RUBEM/pull/58>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__: Fix header of the CSV files (`#33 <https://github.com/LabSid-USP/RUBEM/pull/33>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__: Fix area measurement unit (`#36 <https://github.com/LabSid-USP/RUBEM/pull/36>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__: Fix bug that did not consider the entire month in the simulation (`#39 <https://github.com/LabSid-USP/RUBEM/pull/39>`__);
- `@LINAMARIAOSORIO <https://github.com/LINAMARIAOSORIO>`__: Fix unusual values of the Recharge (`#43 <https://github.com/LabSid-USP/RUBEM/pull/43>`__);
- `@LINAMARIAOSORIO <https://github.com/LINAMARIAOSORIO>`__: Fix types of argument and return variables of functions in their docstrings (`#79 <https://github.com/LabSid-USP/RUBEM/pull/79>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__: Adopt new project file structure (`#52 <https://github.com/LabSid-USP/RUBEM/pull/52>`__);
- `@LINAMARIAOSORIO <https://github.com/LINAMARIAOSORIO>`__: Remove Soil Porosity parameter (`#44 <https://github.com/LabSid-USP/RUBEM/pull/44>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__: Remove white background from favicon from user help page (`#70 <https://github.com/LabSid-USP/RUBEM/pull/70>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__: Refactoring unit tests (`#77 <https://github.com/LabSid-USP/RUBEM/pull/77>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__: Refactoring of core module (`#76 <https://github.com/LabSid-USP/RUBEM/pull/76>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__: Review of the source code base (`#5 <https://github.com/LabSid-USP/RUBEM/pull/4 and https://github.com/LabSid-USP/RUBEM/pull/5>`__);
- `@soaressgabriel <https://github.com/soaressgabriel>`__: Clean up the source code base (`#18 <https://github.com/LabSid-USP/RUBEM/pull/18>`__);
