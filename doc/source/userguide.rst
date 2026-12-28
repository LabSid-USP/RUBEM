User Guide
==========

.. role:: raw-html(raw)
   :format: html

Inputs
------

To run RUBEM, several sets of input data are required. Check the :doc:`specification </fileformats>` and :doc:`preprocessing </preprocessing>` of the model's input files.

These input files are listed in a model configuration file that points to the locations of these input files and parameter sets that govern the simulation. Check a model configuration :ref:`template file <userguide:Configuration File Template>`.

Model General Settings
----------------------

Project Directories
```````````````````

Data Output Directory
''''''''''''''''''''''

Mandatory path to the output folder. Must be a valid path to an existing **empty** directory.

.. code-block:: json

   {
      "DIRECTORIES": {
         "output": "/Dataset/UIGCRB/output/",
      }
   }

Digital Elevation Map (DEM)
```````````````````````````

Mandatory path to Digital Elevation Map (DEM) file `[masl] <https://wiki.gis.com/wiki/index.php/Meters_above_sea_level>`_ in PCRaster map format :file:`*.map`: this map contains topographic ground elevation in meters. Must be a valid file path to a PCRaster map format :file:`*.map` file. :ref:`See more. <fileformats:Digital Elevation Map (DEM) raster>`

The model derives from the DEM the terrain slope ``S`` of the runoff coefficient of permeable areas, in percent, as equation S9 of the formulation takes it. The horizontal unit of the grid is identified from the coordinate reference system of the clone, else of the georeference raster, else of the DEM:

- **Degrees** (a geographic system): the model warns that the DEM was identified in degrees and converts the cell lengths to metres with the length of a degree of the WGS 84 ellipsoid at the latitude of each row. A geographic system in another angular unit, such as the grad, is first converted to degrees.
- **Metres** (a projected system in metres): the model reports that the DEM was identified in metres and does not convert it. A projected system in another unit, such as the foot, is converted to metres by the factor of that unit, with a warning.
- **Local system** (not tied to the Earth): its declared linear unit is used as for a projected system, with a warning, in metres too.
- **No coordinate reference system**: when the user supplies none and there is no GeoTIFF reference, as with PCRaster maps alone, **the default is to assume the grid is in degrees** and the conversion is made, with a warning. A grid whose coordinates cannot be longitudes and latitudes (longitudes outside both ±180 and 0–360, or latitudes outside ±90, such as UTM) is taken to be in metres instead, also with a warning. A grid whose coordinates can be longitudes and latitudes but whose cell size also equals the declared ``grid`` in metres, such as 30 m cells near the origin, is ambiguous: the model does not choose a unit, and the validation stops with a blocking problem.

Apart from the ambiguous grid, none of these warnings stops the run. When the coordinate reference system is known, the warning recommends a DEM in a projected system in metres, which needs no conversion. When there is none, the warning asks for it: supply the coordinate reference system of the DEM, for example through the ``georeference`` GeoTIFF, to make the unit explicit.

.. code-block:: json

   {
      "RASTERS": {
         "dem": "/Dataset/UIGCRB/input/maps/dem/dem.map",
      }
   }

Mask of Catchment (Clone)
``````````````````````````

Mandatory path to Mask of Catchment (Clone) file in PCRaster map format :file:`*.map`. This map defines the basin area to simulate in the model. Must be a valid file path to a PCRaster boolean map format file. :ref:`See more. <fileformats:Mask of Catchment (Clone) raster>`

.. code-block:: json

   {
      "RASTERS": {
         "clone": "/Dataset/UIGCRB/input/maps/clone/clone.map",
      }
   }


Local Drain Direction (LDD)
```````````````````````````

Optional path to Local Drain Direction (LDD) file in PCRaster map format :file:`*.map`. This map contains the local flow direction of each cell in the catchment. Must be a valid file path to a PCRaster map format :file:`*.map` file. :ref:`See more. <fileformats:Local Drain Direction (LDD) raster>`

.. warning::

  If not specified in the simulation configuration, it will be automatically generated using ``lddcreate`` from `PCRaster <https://pcraster.geo.uu.nl/pcraster/latest/documentation/pcraster_manual/sphinx/op_lddcreate.html>`_.

  In some circumstances, it may happen that PCRaster generates different LDDs each time the model runs (difference in value in a few pixels), so the stipulated demand zones may present different values between runs. In this case, it is recommended to use the same LDD for all runs.

.. code-block:: json

   {
      "RASTERS": {
         "ldd": "/Dataset/UIGCRB/input/maps/ldd/ldd.map",
      }
   }

Gauge Station Location Map
``````````````````````````

Export Results to Station Locations Map
'''''''''''''''''''''''''''''''''''''''

Optional, if enabled, export time series data of selected output variables (comma-separated values :file:`*.csv` files) for each valid pixel in stations maps. :ref:`A station location map file must be defined. <userguide:Stations Locations (Samples)>`

.. code-block:: json

   {
      "GENERATE_FILE": {
         "tss": true,
      },
   }

.. note::

   Every raster of the ``RASTERS`` section, and every member of the raster
   series, may be given either as a PCRaster map or as a GeoTIFF file
   (:file:`*.tif`, :file:`*.tiff`). GeoTIFF rasters must share the clone's
   geometry (size, cell size and origin; square cells, no rotation) and, when
   both define one, its coordinate reference system; their no-data cells are
   read as missing values. GeoTIFF series members are named like the model's
   GeoTIFF outputs (``<prefix>`` followed by the step zero-padded to ten
   characters, e.g. :file:`prec000001.tif`, matched regardless of case); a
   directory may not mix the two formats for one prefix. When the clone
   itself is a GeoTIFF, it must be north-up and unmirrored (positive cell
   size in x, negative in y), on top of being square and unrotated.

Georeference
''''''''''''

Optional path to a raster (GeoTIFF :file:`*.tif`) whose coordinate reference system is written to the GeoTIFF raster series produced by the simulation. The raster must have exactly the DEM geometry (number of columns and rows, cell size and origin); when both it and the DEM define a coordinate reference system, they must define the same one. Without it, the outputs carry the DEM's coordinate reference system, which a PCRaster map does not have.

.. code-block:: json

   {
      "RASTERS": {
         "georeference": "/Dataset/UIGCRB/input/maps/dem/dem.tif",
      }
   }

Stations Locations (Samples)
''''''''''''''''''''''''''''

Mandatory if ``Export Results to Station Locations`` is enabled. Path to Stations file in PCRaster map format :file:`*.map` and nominal format. This file is a nominal map with unique Ids for cells identified as being a location where time-series output is required. Non-station cells have a value of ``-9999``. Must be a valid path to an existing PCRaster map format :file:`*.map` file. :ref:`See more. <fileformats:Stations (samples) raster>`

.. code-block:: json

   {
      "RASTERS": {
         "samples": "/Dataset/UIGCRB/input/maps/postosFlu/stationsFluCalib.map",
      }
   }

Grid
`````

Mandatory cell dimension value in meters. It is the metric cell size the user asserts for the dataset: the cell area it defines converts the accumulated runoff from millimeters to cubic meters per second, so it has to correspond to the pixel resolution of the dataset's rasters.

.. code-block:: json

   {
      "GRID": {
         "grid": 500.0,
      },
   }

When the coordinate reference system of the dataset is a projected one, the
value is compared with the pixel size of the clone during the validation of the
input rasters (skipped by ``--skip-inputs-validation``): the linear unit of the
system is converted to meters, and a relative difference above ``1e-6`` on
either axis blocks the simulation. The system taken as the reference is the
clone's own one, or, when the clone carries none, the one of the georeference
raster, or the one of the DEM. When that system is a geographic one (degrees,
as the published basins are) the metric cell size cannot be derived from the
rasters, so no comparison is made and the declared value is used as given; the
same holds when none of those rasters carries a coordinate reference system, as
happens with a dataset made only of PCRaster maps. In both cases an
informational message states the declared cell size and the resolution of the
raster.

.. tip::

   ``rubem preprocess info <raster>`` prints the pixel size of a raster, which
   is the value to declare here when the raster is in a projected coordinate
   reference system.

Simulation Period
`````````````````

.. warning::

   All dates must be valid and fall within between the time period of the dataset input time range.

Start Date
''''''''''

Mandatory date of the first time step of the simulation scenario (day, month and year of the start period of simulation scenario).

.. code-block:: json

   {
      "SIM_TIME": {
         "start": "01/01/2000",
      },
   }

.. warning::

      The start date must be less than the :ref:`end date. <userguide:End Date>`

End Date
''''''''

Mandatory date of the last time step of the simulation scenario (day, month and year of the last period of simulation scenario).

.. code-block:: json

   {
      "SIM_TIME": {
         "end": "01/08/2000",
      },
   }

.. warning::

   The end date must be greater than the :ref:`start date. <userguide:Start Date>`

Alignment Date
''''''''''''''

Optional date of the alignment time step of the simulation scenario (day, month and year of the alignment period of simulation scenario). If not specified, the alignment date will be the same as the :ref:`start date. <userguide:Start Date>`

.. code-block:: json

   {
      "SIM_TIME": {
         "alignment": "01/01/2000",
      },
   }

.. warning::

   The alignment date must be before the :ref:`start date. <userguide:Start Date>`

.. note::

   In certain scenarios, modelers may need to initiate simulations from a date other than the one corresponding to file ``*.001``. This will allow the transformation of time steps accordingly, ensuring alignment with the desired starting date for the simulation.

Soil Parameters
----------------

Soil Map
````````

Mandatory path to Soil map in PCRaster map format :file:`*.map` and nominal format. It represents the soil classes of the study area. The number of classes is defined by the user and is related to hydraulic properties. Must be a valid path to an existing PCRaster map format :file:`*.map` file. :ref:`See more. <fileformats:Soil raster>`

.. code-block:: json

   {
      "RASTERS": {
         "soil": "/Dataset/UIGCRB/input/maps/soil/soil.map",
      }
   }

Bulk Density
````````````

Mandatory path to a tabular file with values :raw-html:`[g/cm<sup>3</sup>]` of Bulk density for each soil class. Must be a valid path to an existing text file :file:`*.txt` or comma-separated values (CSV) file :file:`*.csv`. :ref:`See more. <fileformats:Bulk Density table>`

.. code-block:: json

   {
      "TABLES": {
         "bulk_density": "/Dataset/UIGCRB/input/txt/soil/dg.txt",
      },
   }

:raw-html:`Saturated Hydraulic Conductivity (K<sub>SAT</sub>)`
````````````````````````````````````````````````````````````````````````````````

Mandatory path to a tabular file with values [mm/month] of saturated hydraulic conductivity for each soil class. Must be a valid path to an existing text file :file:`*.txt` or comma-separated values (CSV) file :file:`*.csv`. :ref:`See more. <saturated-hydraulic-conductivity-table>`

.. code-block:: json

   {
      "TABLES": {
         "K_sat": "/Dataset/UIGCRB/input/txt/soil/Tsat.txt",
      },
   }

:raw-html:`Field Capacity (θ<sub>FC</sub>)`
`````````````````````````````````````````````````````````````

Mandatory path to a tabular file with values :raw-html:`[θ (cm<sup>3</sup>/cm<sup>3</sup>)]` of field capacity water content (θ) for each soil class. Must be a valid path to an existing text file :file:`*.txt` or comma-separated values (CSV) file :file:`*.csv`. :ref:`See more. <field-capacity-table>`

.. code-block:: json

   {
      "TABLES": {
         "T_fcap": "/Dataset/UIGCRB/input/txt/soil/Tcc.txt",
      },
   }

:raw-html:`Wilting Point (θ<sub>WP</sub>)`
```````````````````````````````````````````````````````````

Mandatory path to a tabular file with values :raw-html:`[θ (cm<sup>3</sup>/cm<sup>3</sup>)]` of Wilting Point for each soil class. Must be a valid path to an existing text file :file:`*.txt` or comma-separated values (CSV) file :file:`*.csv`. :ref:`See more. <wilting-point-table>`

.. code-block:: json

   {
      "TABLES": {
         "T_wp": "/Dataset/UIGCRB/input/txt/soil/Tw.txt",
      },
   }

:raw-html:`Saturated Content (θ<sub>SAT</sub>)`
````````````````````````````````````````````````````````````````

Mandatory path to a tabular file with values :raw-html:`[θ (cm<sup>3</sup>/cm<sup>3</sup>)]` of saturated content for each soil class. Must be a valid path to an existing text file :file:`*.txt` or comma-separated values (CSV) file :file:`*.csv`. :ref:`See more. <saturated-content-table>`

.. code-block:: json

   {
      "TABLES": {
         "T_sat": "/Dataset/UIGCRB/input/txt/soil/Tsat.txt",
      },
   }

Depth Rootzone
````````````````

Mandatory path to a tabular file with values [cm] of depth rootzone for each soil class. Must be a valid path to an existing text file :file:`*.txt` or comma-separated values (CSV) file :file:`*.csv`. :ref:`See more. <fileformats:Depth Rootzone table>`

.. code-block:: json

   {
      "TABLES": {
         "rootzone_depth": "/Dataset/UIGCRB/input/txt/soil/Zr.txt",
      },
   }

Initial Soil Conditions
```````````````````````

Initial Baseflow
''''''''''''''''

Mandatory float value [mm] representing the baseflow (in the cell) at the beginning of the simulation. See :ref:`overview:Baseflow` for more details.

.. math::
   :label: initialbaseflow
   :nowrap:

    \[BF_{ini} = \frac{Q \cdot t}{A \cdot N_{cell}} \cdot 10^{-3}\]

where:

- :math:`BF_{ini}` - Initial baseflow (mm);
- :math:`t` - Number of seconds in a month (86,400s);
- :math:`Q` - Mean discharge in the gauge station (:raw-html:`m<sup>3</sup>/s`);
- :math:`A`- Contribution area of the gauge station (:raw-html:`m<sup>2</sup>`);
- :math:`N_{cell}` - Number of cells of the contribution area (calculated by the ratio of :math:`A` and the grid area (:raw-html:`m<sup>2</sup>`)).

.. code-block:: json

   {
      "INITIAL_SOIL_CONDITIONS": {
         "bfw_ini": 10.0,
      },
   }

.. _baseflow-threshold-userguide-section:

Baseflow Threshold
''''''''''''''''''

Mandatory float value [mm] representing the minimum water store in the saturated zone for generating Baseflow. See :ref:`baseflow-overview-section` for more details. It can be set using the minimum discharge at the gauge station by the relation:

.. math::
   :label: baseflowthreshold
   :nowrap:

    \[BF_{thresh} = \frac{Q_{min} \cdot t}{A \cdot N_{cell}} \cdot 10^{-3}\]

where:

- :math:`BF_{thresh}` - Baseflow threshold(mm);
- :math:`t` - Number of seconds in a month (86,400s);
- :math:`Q_{min}` - Minimum discharge in the gauge station (:raw-html:`m<sup>3</sup>/s`);
- :math:`A`- Contribution area of the gauge station (:raw-html:`m<sup>2</sup>`);
- :math:`N_{cell}` - Number of cells of the contribution area (calculated by the ratio of :math:`A` and the grid area (:raw-html:`m<sup>2</sup>`)).

.. code-block:: json

   {
      "INITIAL_SOIL_CONDITIONS": {
         "bfw_lim": 5.0,
      },
   }

:raw-html:`Initial Soil Moisture Content (θ<sub>INI</sub>)`
''''''''''''''''''''''''''''''''''''''''''''''''''''''''''''''''''''''''''''

Mandatory float value :raw-html:`[θ (cm<sup>3</sup>/cm<sup>3</sup>)]` representing the Rootzone Soil Moisture Content value at the beginning of the simulation.

.. code-block:: json

   {
      "INITIAL_SOIL_CONDITIONS": {
         "T_ini": 0.5,
      },
   }

:raw-html:`Initial Saturated Zone Storage (S<sub>SAT</sub>)`
''''''''''''''''''''''''''''''''''''''''''''''''''''''''''''''''''''''''''''''

Mandatory Saturated Zone Moisture Content value [mm] at the beginning of the simulation.

.. warning::

   To generate baseflow at the initial step this value must be much greater than the baseflow threshold (:math:`S_{sat} \gg BF_{thresh}`), see :ref:`baseflow-threshold-userguide-section`.


.. code-block:: json

   {
      "INITIAL_SOIL_CONDITIONS": {
         "S_sat_ini": 100.0,
      },
   }


Land Use Parameters
-------------------

Land Use Map-series
````````````````````

.. note::

   The map-series consists of a spatial map for each time-step in the model. This means if the model has 100 monthly time-steps, 100 maps of land-use are mandatory.

   A map-series in PCRaster always starts with the :file:`*.001` extension, corresponding with the start date of your model simulation period. According to `PCRaster documentation <https://pcraster.geo.uu.nl/pcraster/4.3.1/documentation/python_modelling_framework/PCRasterPythonFramework.html#pcraster.framework.frameworkBase.generateNameT>`_ the name of each of the files in the series should have eight characters before the dot, and 3 characters after the dot. The name of each map starts with a prefix, and ends with the number of the time step. All characters in between are filled with zeroes.

Mandatory path to a directory containing the land use map-series. The directory containing these files must contain the maps that representing the mean monthly LUC, where each map represents the variable's value at a particular time step. If some file is missing, the map of the previous step will be used. Must be a valid path to an existing directory. Note that it is also necessary to indicate the prefix of the filenames of the series. :ref:`See more. <fileformats:Land Use raster series>`

.. code-block:: json

   {
      "DIRECTORIES": {
         "landuse": "/Dataset/UIRB/input/maps/landuse/",
      },
      "FILENAME_PREFIXES": {
         "landuse_prefix": "ldu",
      },
   }

Normalized Difference Vegetation Index (NDVI)
`````````````````````````````````````````````

NDVI Map-series
''''''''''''''''

.. note::

   The map-series consists of a spatial map for each time-step in the model. This means if the model has 100 monthly time-steps, 100 maps of NDVI are mandatory.

   A map-series in PCRaster always starts with the :file:`*.001` extension, corresponding with the start date of your model simulation period. According to `PCRaster documentation <https://pcraster.geo.uu.nl/pcraster/4.3.1/documentation/python_modelling_framework/PCRasterPythonFramework.html#pcraster.framework.frameworkBase.generateNameT>`_ the name of each of the files in the series should have eight characters before the dot, and 3 characters after the dot. The name of each map starts with a prefix, and ends with the number of the time step. All characters in between are filled with zeroes.

Mandatory path to a directory containing the monthly Normalized Difference Vegetation Index (NDVI) map-series format. The directory containing these files must contain the maps representing the mean monthly NDVI, where each map represents the variable's value at a particular time step. If some file is missing, the map of the previous step will be used. Must be a valid path to an existing directory. Note that it is also necessary to indicate the prefix of the filenames of the series. :ref:`See more. <fileformats:Normalized Difference Vegetation Index (NDVI) raster series>`

.. code-block:: json

   {
      "FILES": {
         "ndvi": "/Dataset/UIRB/input/maps/ndvi/",
      },
      "FILENAME_PREFIXES": {
         "ndvi_prefix": "ndvi",
      },
   }

Maximum NDVI Map
'''''''''''''''''

Mandatory path to maximum NDVI file in PCRaster map format :file:`*.map`. This file is a scalar pcraster map with values for each cell, representing the maximum value of NDVI in the historic series available for the cell. Must be a valid path to an existing PCRaster map format :file:`*.map` file. :ref:`See more. <fileformats:Maximum NDVI raster>`

.. code-block:: json

   {
      "RASTERS": {
         "ndvi_max": "/Dataset/UIGCRB/input/maps/ndvi/ndvi_max.map",
      }
   }

Minimum NDVI Map
''''''''''''''''

Mandatory path to minimum NDVI file in PCRaster map format :file:`*.map`. This file is a scalar pcraster map with values for each cell, representing the minimum value of NDVI in the historic series available for the cell. Must be a valid path to an existing PCRaster map format :file:`*.map` file. :ref:`See more. <fileformats:Minimum NDVI raster>`

.. code-block:: json

   {
      "RASTERS": {
         "ndvi_min": "/Dataset/UIGCRB/input/maps/ndvi/ndvi_min.map",
      }
   }

Manning's Roughness Coefficient
````````````````````````````````

Mandatory path to a tabular file with values of Manning's roughness coefficient values for each land-use class. Must be a valid path to an existing text file :file:`*.txt` or comma-separated values (CSV) file :file:`*.csv`. :ref:`See more. <fileformats:Manning's Roughness Coefficient table>`

.. code-block:: json

   {
      "TABLES": {
         "manning": "/Dataset/UIGCRB/input/txt/landuse/manning.txt",
      },
   }

Area Fractions
``````````````

Impervious Area Fraction (ai)
''''''''''''''''''''''''''''''

Mandatory path to file with values of fraction of impervious surface area values for each land-use class. This file is a text file :file:`*.txt` or comma-separated values (CSV) file :file:`*.csv` with values, representing the fraction of impervious surface area for each land-use class. Must be a valid path to an existing text file :file:`*.txt` or comma-separated values (CSV) file :file:`*.csv`. :ref:`See more. <impervious-area-fraction-table>`

.. code-block:: json

   {
      "TABLES": {
         "a_i": "/Dataset/UIGCRB/input/txt/landuse/a_i.txt",
      },
   }

Open Water Area Fraction (ao)
''''''''''''''''''''''''''''''

Mandatory path to file with values of fraction of open-water area values for each land-use class. This file is a text file :file:`*.txt` or comma-separated values (CSV) file :file:`*.csv` with values, representing the fraction of open-water area for each land-use class. Must be a valid path to an existing text file :file:`*.txt` or comma-separated values (CSV) file :file:`*.csv`. :ref:`See more. <open-water-area-fraction-table>`

.. code-block:: json

   {
      "TABLES": {
         "a_o": "/Dataset/UIGCRB/input/txt/landuse/a_o.txt",
      },
   }

Bare Soil Area Fraction (as)
'''''''''''''''''''''''''''''

Mandatory path to file with values of fraction of bare soil area values for each land-use class. This file is a text file :file:`*.txt` or comma-separated values (CSV) file :file:`*.csv` with values, representing the fraction of bare soil area for each land-use class. Must be a valid path to an existing text file :file:`*.txt` or comma-separated values (CSV) file :file:`*.csv`. :ref:`See more. <bare-soil-area-fraction-table>`

.. code-block:: json

   {
      "TABLES": {
         "a_s": "/Dataset/UIGCRB/input/txt/landuse/a_s.txt",
      },
   }

Vegetated Area Fraction (av)
''''''''''''''''''''''''''''

Mandatory path to file with values of fraction of vegetated area values for each land-use class. This file is a text file :file:`*.txt` or comma-separated values (CSV) file :file:`*.csv` with values, representing the fraction of vegetated area for each land-use class. Must be a valid path to an existing text file :file:`*.txt` or comma-separated values (CSV) file :file:`*.csv`. :ref:`See more. <vegetated-area-fraction-table>`

.. code-block:: json

   {
      "TABLES": {
         "a_v": "/Dataset/UIGCRB/input/txt/landuse/a_v.txt",
      },
   }


Crop Coefficient (K\ :sub:`C`\)
```````````````````````````````

:raw-html:`Maximum K<sub>C</sub>`
''''''''''''''''''''''''''''''''''''''''''''''''''''

Mandatory path to a tabular file with values of maximum crop coefficient for each land-use class. Must be a valid path to an existing text file :file:`*.txt` or comma-separated values (CSV) file :file:`*.csv`. :ref:`See more. <maximum-crop-coefficient-table>`

.. code-block:: json

   {
      "TABLES": {
         "K_c_max": "/Dataset/UIGCRB/input/txt/landuse/kcmax.txt",
      },
   }

:raw-html:`Minimum K<sub>C</sub>`
''''''''''''''''''''''''''''''''''''''''''''''''''''

Mandatory path to a tabular file with values of minimum crop coefficient for each land-use class. Must be a valid path to an existing text file :file:`*.txt` or comma-separated values (CSV) file :file:`*.csv`. :ref:`See more. <minimum-crop-coefficient-table>`

.. code-block:: json

   {
      "TABLES": {
         "K_c_min": "/Dataset/UIGCRB/input/txt/landuse/kcmin.txt",
      },
   }

:raw-html:`Maximum Leaf Area Index (LAI<sub>MAX</sub>)`
````````````````````````````````````````````````````````````````````````

Mandatory maximum float value [dimensionless quantity] that characterizes plant canopies. It is defined as the one-sided green leaf area per unit ground surface area. When ``lai_max_from_table`` is ``true`` (see below) the value no longer enters the LAI, which takes the maximum of each land-use class from the ``lai_max`` table; ``lai_max`` remains a mandatory constant and is still validated against its range.

.. math:: 1 \leq LAI_{MAX} \leq 12

.. code-block:: json

   {
      "CONSTANTS": {
         "lai_max": 12.0,
      },
   }

:raw-html:`Maximum Leaf Area Index (LAI<sub>MAX</sub>) table`
```````````````````````````````````````````````````````````````````````````````

Optional path to a tabular file with values of maximum leaf area index for each land-use class. Must be a valid path to an existing text file :file:`*.txt` or comma-separated values (CSV) file :file:`*.csv`. :ref:`See more. <maximum-leaf-area-index-table>`

The table is an opt-in extension of the published formulation, in which :math:`LAI_{MAX}` is a single value for the whole catchment. It is read only when the constant ``lai_max_from_table`` is ``true``; the table is then mandatory and the ``lai_max`` constant no longer enters the LAI (it remains mandatory and validated). With ``lai_max_from_table`` absent or ``false`` (the default) the constant is used; a table that is given must exist but is otherwise ignored, which is reported. When the table is read, its values must be positive and at most 12, and it must list, one per row, the land-use classes of the area fraction tables.

.. code-block:: json

   {
      "TABLES": {
         "lai_max": "/Dataset/UIGCRB/input/txt/landuse/lai_max.txt",
      },
      "CONSTANTS": {
         "lai_max": 12.0,
         "lai_max_from_table": true,
      },
   }

:raw-html:`Impervious Area Interception (I<sub>I</sub>)`
``````````````````````````````````````````````````````````````````````````

Mandatory float value [mm] that represents the rainfall interception in impervious areas.

.. math:: 1 \leq I_I \leq 3

.. code-block:: json

   {
      "CONSTANTS": {
         "i_imp": 2.5,
      },
   }

Fraction Photosynthetically Active Radiation (FPAR)
```````````````````````````````````````````````````

.. math:: 0 \leq FPAR_{MAX} \leq 1

.. math:: FPAR_{MAX} > FPAR_{MIN}

Maximum FPAR
''''''''''''''

Mandatory maximum float value [dimensionless quantity] of fraction photosynthetically active radiation. This parameter is related to the maximum Leaf Area Index and allows the calculation of canopy storage.

.. code-block:: json

   {
      "CONSTANTS": {
         "fpar_max": 0.95,
      },
   }

Minimum FPAR
'''''''''''''

Mandatory minimum float value [dimensionless quantity] of fraction photosynthetically active radiation. This parameter is related to the minimum Leaf Area Index and allows the calculation of canopy storage.

.. code-block:: json

   {
      "CONSTANTS": {
         "fpar_min": 0.001,
      },
   }



Climate Data Series
--------------------

.. note::

   The map-series consists of a spatial map for each time-step in the model. This means if the model has 100 monthly time-steps, 100 maps of rainfall/:raw-html:`ET<sub>P</sub>`/:raw-html:`K<sub>P</sub>` are mandatory.

   A map-series in PCRaster always starts with the :file:`*.001` extension, corresponding with the start date of your model simulation period. According to `PCRaster documentation <https://pcraster.geo.uu.nl/pcraster/4.3.1/documentation/python_modelling_framework/PCRasterPythonFramework.html#pcraster.framework.frameworkBase.generateNameT>`_ the name of each of the files in the series should have eight characters before the dot, and 3 characters after the dot. The name of each map starts with a prefix, and ends with the number of the time step. All characters in between are filled with zeroes.

:raw-html:`Monthly Rainfall (P<sub>M</sub>)`
````````````````````````````````````````````

Mandatory path to a directory containing the Monthly Rainfall map-series format [mm/month]. The directory containing these files must contain the maps representing the variable's value at a particular time step the mean monthly :raw-html:`P<sub>M</sub>`, where each map represents the variable's value at a particular time step. If some file is missing, the map of the previous step will be used. Must be a valid path to an existing directory. Note that it is also necessary to indicate the prefix of the filenames of the series. :ref:`See more. <rainfall-raster-series>`

.. code-block:: json

   {
      "FILES": {
         "prec": "/Dataset/UIRB/input/maps/prec/",
      },
      "FILENAME_PREFIXES": {
         "prec_prefix": "prec",
      },
   }

:raw-html:`Monthly Potential Evapotranspiration (ET<sub>P</sub>)`
``````````````````````````````````````````````````````````````````

Mandatory path to a directory containing the Monthly Potential Evapotranspiration map-series format [mm/month]. The directory containing these files must contain the maps representing the mean monthly :raw-html:`ET<sub>P</sub>`, where each map represents the variable's value at a particular time step. If some file is missing, the map of the previous step will be used. Must be a valid path to an existing directory. Note that it is also necessary to indicate the prefix of the filenames of the series. :ref:`See more. <potential-evapotranspiration-raster-series>`

.. code-block:: json

   {
      "FILES": {
         "etp": "/Dataset/UIRB/input/maps/etp/",
      },
      "FILENAME_PREFIXES": {
         "etp_prefix": "etp",
      },
   }

:raw-html:`Class A Pan Coefficient (K<sub>P</sub>)`
````````````````````````````````````````````````````

Mandatory path to a directory containing the Class A Pan Coefficient map-series format[mm/month]. The directory containing these files must contain the maps representing the mean monthly :raw-html:`K<sub>P</sub>`, where each map represents the variable's value at a particular time step. If some file is missing, the map of the previous step will be used. Must be a valid path to an existing directory. Note that it is also necessary to indicate the prefix of the filenames of the series. :ref:`See more. <class-a-pan-coefficient-raster-series>` If only wind speed and relative humidity raster series are available, ``rubem preprocess kp`` computes this series from them, see :ref:`Class A Pan Coefficient (Kp) Series <preprocessing:Class A Pan Coefficient (Kp) Series>`.

.. code-block:: json

   {
      "FILES": {
         "kp": "/Dataset/UIRB/input/maps/kp/",
      },
      "FILENAME_PREFIXES": {
         "kp_prefix": "kp",
      },
   }

Monthly Rainy Days
```````````````````

Set this path to the :ref:`Monthly Rainy Days table <fileformats:Monthly Rainy Days table>` in days/month. To build it from daily precipitation, see :ref:`preprocess-rainy-days`.

.. code-block:: json

   {
      "TABLES": {
         "rainydays": "/Dataset/UIGCRB/input/txt/rainydays.txt",
      },
   }

Model Parameters
-----------------

Interception Parameter (α)
``````````````````````````

Mandatory float value [dimensionless quantity] that affects the daily interception threshold that depends on land use.

.. math:: 0.01 \leq \alpha \leq 10

Surface runoff is directly related to interception, an optimal value can be obtained by calibration surface runoff against direct runoff separated from streamflow observations.

.. code-block:: json

   {
      "CALIBRATION": {
         "alpha": 4.5,
      },
   }

Rainfall Intensity Coefficient (b)
``````````````````````````````````

Mandatory float exponent value [dimensionless quantity]  that represents the effect of rainfall intensity in the runoff.

.. math:: 0.01 \leq b \leq 1

The value is higher for low rainfall intensities resulting in less surface runoff, and approaches to one for high rainfall intensities. If :math:`b = 1`, a linear relationship is assumed between rainfall excess and soil moisture.

.. code-block:: json

   {
      "CALIBRATION": {
         "b": 0.5,
      },
   }

Regional Consecutive Dryness Level (RCD)
`````````````````````````````````````````

Mandatory float value [mm] that incorporates the intensity of rain and the number of consecutive days in runoff calculation.

.. math:: 1.0 \leq RCD \leq 10

:math:`RCD = 1.0` can be used for very heavy or torrential rainfall and more than 10 consecutive rainy days/month, and :math:`RCD = 10.0` for low regional intensity rainfall less than 2 consecutive rainy days per month.

.. code-block:: json

   {
      "CALIBRATION": {
         "rcd": 5.0,
      },
   }

Flow Direction Factor (f)
``````````````````````````

Mandatory float value [dimensionless quantity] used to partition the flow out of the root zone between interflow and flow to the saturated zone.

.. math:: 0.01 \leq f \leq 1

:math:`f = 1.0` corresponds to a 100% horizontal flow direction, and :math:`f = 0` corresponds to a 100% vertical flow direction.

.. code-block:: json

   {
      "CALIBRATION": {
         "f": 0.5,
      },
   }

:raw-html:`Baseflow Recession Coefficient (α<sub>GW</sub>)`
````````````````````````````````````````````````````````````````````````````

Mandatory float value [dimensionless quantity] that relates the baseflow response to changes in groundwater recharge.

.. math:: 0.01 \leq \alpha_{GW} \leq 1

Therefore, lower values for :math:`\alpha_{GW}` therefore correspond to areas that respond slowly to groundwater recharge, whereas higher values indicate areas that rapidly respond to groundwater recharge.

.. code-block:: json

   {
      "CALIBRATION": {
         "alpha_gw": 0.5,
      },
   }

Flow Recession Coefficient (x)
````````````````````````````````

Mandatory float value [dimensionless quantity] that incorporates a flow delay in the accumulated amount of water that flows out of the cell into its neighboring downstream cell.

.. math:: 0 \leq x \leq 1

:math:`x \approx 0` corresponds to a fast responding catchment, and :math:`x \approx 1` corresponds to a slow responding catchment.

.. code-block:: json

   {
      "CALIBRATION": {
         "x": 0.5,
      },
   }

Weight Factors
``````````````

Land Use (:math:`w_1`), Soil Moisture (:math:`w_2`) and Slope (:math:`w_3`) are the weight factors for the three components contributing to the runoff coefficient for permeable areas, used in surface runoff formulation. Their sum must be equal to 1.

.. math:: w_1 + w_2 + w_3 = 1

Together with Manning's roughness coefficient, the wilting point and the impervious and open water area fractions, these weights must keep the weighted runoff coefficient of every land use and soil class pair within its domain, :math:`C_{wp} \le 1`, since above 1 the denominator of the actual runoff coefficient crosses zero and the surface runoff can exceed the precipitation. The input validation reports the pairs of land use and soil classes that violate this domain: blocking when the part of :math:`C_{wp}` that does not depend on the slope already reaches 1, and as a warning naming the slope above which the coefficient reaches 1 otherwise.

:raw-html:`Land Use Factor Weight (w<sub>1</sub>)`
''''''''''''''''''''''''''''''''''''''''''''''''''''''''''''''''''

Mandatory float value [dimensionless quantity] that contributes to calculating permeables areas runoff, and is related to the Manning coefficient for each land use class. It measures the effect of the land use on the potential runoff produced.

.. code-block:: json

   {
      "CALIBRATION": {
         "w_1": 0.333,
      },
   }

:raw-html:`Soil Factor Weight (w<sub>2</sub>)`
''''''''''''''''''''''''''''''''''''''''''''''''''''''''''''''

Mandatory float value [dimensionless quantity] that contributes to calculating permeables area runoff, and is related to wilting points for each soil class. It measures the effect of the soil class on the potential runoff produced.

.. code-block:: json

   {
      "CALIBRATION": {
         "w_2": 0.333,
      },
   }

:raw-html:`Slope Factor Weight (w<sub>3</sub>)`
'''''''''''''''''''''''''''''''''''''''''''''''''''''''''''''''''

Mandatory float value [dimensionless quantity] that contributes to calculating of permeables areas runoff, and is related to pixel slope. It measures the effect of the slope on the potential runoff produced. The slope enters as ``S / (10 + S)`` with ``S`` in percent (see the DEM section above), so values of ``w3`` calibrated before the slope was computed in percent are not comparable and must be calibrated again.

.. code-block:: json

   {
      "CALIBRATION": {
         "w_3": 0.334,
      },
   }


Model Output Formats
---------------------

At least one of these two options must be set to ``True`` to define the format of the generated raster files. The default format option is PCRaster map format ``map_raster_series": true,``.

PCRaster Map Format
````````````````````

Default ``True`` boolean, the raster data generated by the model will be exported in PCRaster map format. See the `related documentation <https://gdal.org/drivers/raster/pcraster.html>`__ for more information.

.. code-block:: json

   {
      "RASTER_FILE_FORMAT": {
         "map_raster_series": true,
      },
   }


TIFF/GeoTIFF
````````````

Default ``False`` boolean, the raster data generated by the model will be exported in TIFF/GeoTIFF map format. See the `related documentation <https://gdal.org/drivers/raster/gtiff.html>`__ for more information.

.. code-block:: json

   {
      "RASTER_FILE_FORMAT": {
         "tiff_raster_series": true,
      },
   }

No-data value
`````````````

Optional finite number written as the no-data value of the TIFF/GeoTIFF raster series (declared on the band and stored in the cells the model leaves missing). Default ``-9999``.

.. code-block:: json

   {
      "RASTER_FILE_FORMAT": {
         "tiff_raster_series": true,
         "no_data_value": -32768,
      },
   }


Model Output Parameters
------------------------

.. warning::
   At least one output variable must be enabled for the respective time series raster files to be generated.

.. note::
   If ``genTss`` option is enabled and a valid ``samples`` raster is provided, a comma-separated values (CSV) file :file:`*.csv` will be generated for each of the enabled options. The :file:`*.csv` file is structured as follows: each row represents a time step and each column represents a measurement station, and the cell data represents the value of the respective pixel in the selected raster map.

Total Interception
``````````````````

Optional boolean value. If enabled, this option allows the generation of Total Interception (ITP) [mm] result maps in raster format for each of the time steps included in the simulation period. :ref:`See more. <fileformats:Total Interception raster series>`

.. code-block:: json

   {
      "GENERATE_FILE": {
         "itp": true,
      },
   }

Baseflow
````````

Optional boolean value. If enabled, this option allows the generation of  Baseflow (BFW) [mm] result maps in raster format for each of the time steps included in the simulation period. :ref:`See more. <fileformats:Baseflow raster series>` When the :ref:`MODFLOW coupling <userguide:MODFLOW Groundwater Coupling>` is enabled, the baseflow is the leakage from the aquifer to the river cells of the step, as a depth over the cell. :ref:`See more. <groundwater:Baseflow>`

.. code-block:: json

   {
      "GENERATE_FILE": {
         "bfw": true,
      },
   }

Surface Runoff
``````````````

Optional boolean value. If enabled, this option allows the generation of  Surface runoff (SRN) [mm] result maps in raster format for each of the time steps included in the simulation period. :ref:`See more. <fileformats:Surface Runoff raster series>`

.. code-block:: json

   {
      "GENERATE_FILE": {
         "srn": true,
      },
   }

Actual Evapotranspiration
``````````````````````````

Optional boolean value. If enabled, this option allows the generation of Actual Evapotranspiration (ETA) [mm] result maps in raster format for each of the time steps included in the simulation period. :ref:`See more. <fileformats:Actual Evapotranspiration raster series>`


.. code-block:: json

   {
      "GENERATE_FILE": {
         "eta": true,
      },
   }

Lateral Flow
````````````

Optional boolean value. If enabled, this option allows to generate  the resulting maps of Lateral Flow (LFW) [mm] result maps in raster format for each of the time steps included in the simulation period. :ref:`See more. <fileformats:Lateral Flow raster series>`

.. code-block:: json

   {
      "GENERATE_FILE": {
         "lfw": true,
      },
   }

Recharge
`````````

Optional boolean value. If enabled, this option allows the generation of Recharge (REC) [mm] result maps in raster format for each of the time steps included in the simulation period. :ref:`See more. <fileformats:Recharge raster series>`

.. code-block:: json

   {
      "GENERATE_FILE": {
         "rec": true,
      },
   }

Soil Moisture Content
``````````````````````

Optional boolean value. If enabled, this option allows the generation of Soil Moisture Content (SMC) [mm] result maps in raster format for each of the time steps included in the simulation period. :ref:`See more. <fileformats:Soil Moisture Content raster series>`

.. code-block:: json

   {
      "GENERATE_FILE": {
         "smc": true,
      },
   }

Total Runoff
````````````

Optional boolean value. If enabled, this option allows the generation of Total Runoff (RNF) [mm] result maps in raster format for each of the time steps included in the simulation period. :ref:`See more. <fileformats:Accumulated Total Runoff raster series>`

.. code-block:: json

   {
      "GENERATE_FILE": {
         "rnf": true,
      },
   }


Accumulated Total Runoff
````````````````````````

Optional boolean value. If enabled, this option allows the generation of Accumulated Total Runoff (ARN) [:raw-html:`m<sup>3</sup>s<sup>-1</sup>`] result maps in raster format for each of the time steps included in the simulation period. :ref:`See more. <fileformats:Accumulated Total Runoff raster series>`

.. code-block:: json

   {
      "GENERATE_FILE": {
         "arn": true,
      },
   }

MODFLOW Groundwater Coupling
----------------------------

The optional ``MODFLOW`` section (``modflow`` in configuration format 1.0)
couples the model to MODFLOW-2005 through the PCRaster MODFLOW extension: the
recharge of each step feeds the groundwater model and the leakage from the
aquifer to the rivers becomes the baseflow. Without the section, or with
``enabled`` set to ``false``, the run is not coupled and the saturated zone is
the lumped reservoir of the model. The coupling, the rules the inputs must
follow, the outputs and the limitations are documented in
:doc:`Groundwater Coupling with MODFLOW </groundwater>`; this section lists the
keys. Relative paths are anchored on the directory of the configuration file,
lengths are in metres and times in days, and a key the section does not know is
refused.

MODFLOW Section
```````````````

Optional boolean value ``enabled`` (default ``false``) that turns the coupling
on, and mandatory path ``top`` to a raster of the elevation of the model top
[m] when it is on. A section given with ``enabled`` set to ``false`` is
reported as ignored. The coupling needs the PCRaster MODFLOW extension and the
``mf2005`` executable, both installed by the conda-forge ``pcraster`` package;
when either is missing, or a MODFLOW input file does not exist, the validation
reports a blocking problem, even with ``-s``. :ref:`See more. <groundwater:Requirements>`

.. code-block:: json

   {
      "MODFLOW": {
         "enabled": true,
         "top": "/Dataset/UIGCRB/input/modflow/top_model.map",
      },
   }

MODFLOW Layers
``````````````

Mandatory list ``layers`` of one to nine layers, listed **from the top down**:
layer 1 is the top layer, and that number is the one every other key uses.
Each layer has a unique ``name``; the paths ``bottom`` (elevation of the bottom
of the layer [m]), ``initial_head`` [m] and ``boundary`` (the MODFLOW
``IBOUND`` raster: ``1`` active, ``0`` inactive, ``-1`` constant head); the BCF
``laytype`` (units digit ``LAYCON``: ``0`` confined, ``1`` unconfined, top
layer only, ``2`` and ``3`` convertible; tens digit the interblock averaging);
``horizontal_conductivity`` [m/day], a raster path, a positive number or an
object with a nominal class ``map`` and a lookup ``table``;
``vertical_conductivity`` [m/day], a raster path or a positive number;
``specific_storage`` (the confined storage coefficient, given to MODFLOW as it
is) and ``specific_yield`` [dimensionless quantity], each a raster path or a
number; and ``compute_conductivity`` (default ``true``). A transient run needs
``specific_storage`` for ``LAYCON`` 0, ``specific_yield`` for ``LAYCON`` 1 and
both for ``LAYCON`` 2 and 3. Every layer must have the same
``compute_conductivity`` value, since the extension applies it globally.
When it is ``false``, the inputs use the units of the BCF transmissivity,
conductivity or vertical leakance arrays they replace. A source specific
storage in :math:`m^{-1}` must first be multiplied by layer thickness to
obtain the dimensionless ``specific_storage`` coefficient. Numbers are
written without quotes. :ref:`See more. <groundwater:Layer keys>`

.. code-block:: json

   {
      "MODFLOW": {
         "layers": [
            {
               "name": "upper",
               "bottom": "/Dataset/UIGCRB/input/modflow/bottom1.map",
               "initial_head": "/Dataset/UIGCRB/input/modflow/head1.map",
               "boundary": "/Dataset/UIGCRB/input/modflow/bound.map",
               "laytype": 1,
               "horizontal_conductivity": {
                  "map": "/Dataset/UIGCRB/input/modflow/kh_classes1.map",
                  "table": "/Dataset/UIGCRB/input/modflow/kh1.tbl",
               },
               "vertical_conductivity": "/Dataset/UIGCRB/input/modflow/kv1.map",
               "specific_yield": 0.15,
               "specific_storage": 1e-6,
            },
            {
               "name": "lower",
               "bottom": "/Dataset/UIGCRB/input/modflow/bottom2.map",
               "initial_head": "/Dataset/UIGCRB/input/modflow/head2.map",
               "boundary": "/Dataset/UIGCRB/input/modflow/bound.map",
               "laytype": 2,
               "horizontal_conductivity": 0.1,
               "vertical_conductivity": 0.02,
               "specific_yield": 0.15,
               "specific_storage": 1e-6,
            },
         ],
      },
   }

MODFLOW Time Discretization
```````````````````````````

Optional object ``dis``: ``nstp``, the number of MODFLOW time steps in each
stress period (default ``1``); ``tsmult``, their length multiplier (default
``1.0``); and ``steady_state`` (default ``false``). One RUBEM step is one
monthly stress period, whose length is the number of days of its month.
RUBEM runs each substep with native ``NSTP = 1`` and integrates the flow
rates over the substep durations. A solver failure at any substep raises an
error identifying the period and substep; calibration records it as a failed
evaluation. A steady-state month is solved once; ``nstp`` and ``tsmult`` apply
to transient runs. :ref:`See more. <groundwater:Time discretization>`

.. code-block:: json

   {
      "MODFLOW": {
         "dis": {"nstp": 5, "tsmult": 1.0, "steady_state": false},
      },
   }

MODFLOW Solver
``````````````

Optional object ``solver`` with the settings of the preconditioned
conjugate-gradient solver (PCG), the only one available: ``mxiter`` (default
``2000``), ``iter1`` (``20``), ``npcond`` (``1`` or ``2``, default ``1``),
``hclose`` [m] (``5.0``), ``rclose`` [:raw-html:`m<sup>3</sup>day<sup>-1</sup>`]
(``3.0``), ``relax`` (``1.0``), ``nbpol`` (``2``) and ``damp`` (``0.5``). The
default convergence criteria are coarse. :ref:`See more. <groundwater:Solver>`

.. code-block:: json

   {
      "MODFLOW": {
         "solver": {"hclose": 0.01, "rclose": 1.0},
      },
   }

MODFLOW Wetting
```````````````

Optional object ``wetting`` for the rewetting of dry cells: ``enabled``
(default ``false``); ``map``, the path to the ``WETDRY`` raster [m], mandatory
when enabled; ``layers``, the layers it applies to (default ``null``: every
layer whose ``LAYCON`` is 1 or 3; a listed layer must be of one of those
types); ``wetfct`` (``1.0``), ``iwetit`` (``3``) and ``ihdwet`` (``0`` or
``1``, default ``0``). The map must share the clone geometry. Its thresholds
must be finite on active cells of the wetting layers; missing values mean
no rewetting. :ref:`See more. <groundwater:Wetting>`

.. code-block:: json

   {
      "MODFLOW": {
         "wetting": {
            "enabled": true,
            "map": "/Dataset/UIGCRB/input/modflow/wet.map",
            "layers": [1],
         },
      },
   }

MODFLOW Rivers
``````````````

Mandatory object ``river`` when the section is enabled, with ``enabled`` set
to ``true``: the leakage from the aquifer to the river cells is the baseflow
of the coupled run. Each of its ``entries`` lists its ``layers`` and the paths
``stage`` [m] and ``bottom`` (riverbed bottom) [m]; ``conductance``
[:raw-html:`m<sup>2</sup>day<sup>-1</sup>`] is a raster path or a positive
number, which then needs ``mask``, the path to a raster whose positive cells
are the river cells. Conductance maps must be finite and non-negative in those cells.
The stage is prescribed; river-to-aquifer leakage is reported but is not
deducted from RUBEM's routed river flow, so this coupling does not close the
combined basin water balance. :ref:`See more. <groundwater:Rivers, general-head boundaries and drains>`

.. code-block:: json

   {
      "MODFLOW": {
         "river": {
            "enabled": true,
            "entries": [
               {
                  "layers": [1],
                  "stage": "/Dataset/UIGCRB/input/modflow/riv_stage.map",
                  "bottom": "/Dataset/UIGCRB/input/modflow/riv_bot.map",
                  "conductance": 0.387,
                  "mask": "/Dataset/UIGCRB/input/modflow/riv_cells.map",
               },
            ],
         },
      },
   }

MODFLOW General-Head Boundaries
```````````````````````````````

Optional object ``ghb`` (default disabled) whose ``entries`` list their
``layers`` and the raster paths ``head`` [m] and ``conductance``
[:raw-html:`m<sup>2</sup>day<sup>-1</sup>`]. The same maps apply to every
listed layer, so the boundary conductance of a column adds up over its
layers. :ref:`See more. <groundwater:Rivers, general-head boundaries and drains>`

.. code-block:: json

   {
      "MODFLOW": {
         "ghb": {
            "enabled": true,
            "entries": [
               {
                  "layers": [1, 2],
                  "head": "/Dataset/UIGCRB/input/modflow/ghb_head.map",
                  "conductance": "/Dataset/UIGCRB/input/modflow/ghb_cond.map",
               },
            ],
         },
      },
   }

MODFLOW Drains
``````````````

Optional object ``drain`` (default disabled) whose ``entries`` list their
``layers`` and the raster paths ``elevation`` [m] and ``conductance``
[:raw-html:`m<sup>2</sup>day<sup>-1</sup>`]. :ref:`See more. <groundwater:Rivers, general-head boundaries and drains>`

.. code-block:: json

   {
      "MODFLOW": {
         "drain": {
            "enabled": true,
            "entries": [
               {
                  "layers": [1],
                  "elevation": "/Dataset/UIGCRB/input/modflow/drn_elev.map",
                  "conductance": "/Dataset/UIGCRB/input/modflow/drn_cond.map",
               },
            ],
         },
      },
   }

MODFLOW Root-Depth Coupling
```````````````````````````

Optional object ``coupling.dynamic_root_depth``, experimental and disabled by
default, with which the water table of a step restricts the roots of the
vegetation at the next one: ``enabled``; ``minimum_depth_table``, the path to
a lookup table of the minimum root depth [cm] of each soil class, mandatory
when enabled, with values in :math:`(0, Z_r]`; and ``water_table``, whose
``method`` is ``highest_unconfined`` (default), ``highest_active_head`` or
``layer``, the last one with the ``layer`` number. :ref:`See more. <groundwater:Roots and the water table>`

.. code-block:: json

   {
      "MODFLOW": {
         "coupling": {
            "dynamic_root_depth": {
               "enabled": true,
               "minimum_depth_table": "/Dataset/UIGCRB/input/txt/soil/Dpz_min.txt",
               "water_table": {"method": "highest_active_head"},
            },
         },
      },
   }

MODFLOW Outputs
```````````````

Optional object ``output`` of boolean values selecting the MODFLOW
diagnostics written as raster series, in the raster formats of the run:
``heads`` (default ``true``, ``mfh<n>`` [m]), ``river_leakage`` (default
``true``, ``mfaq2rv``, ``mfrv2aq`` and ``mfrvnet``
[:raw-html:`m<sup>3</sup>day<sup>-1</sup>`]), ``storage`` (default ``false``,
``mfst<n>``, transient runs only), ``drain_flow`` (default ``false``,
``mfdrn<n>``) and ``root_depth`` (default ``false``, ``mfwt``, ``mfgwd``,
``mfzr`` and ``mfzfrac``, with the root-depth coupling). River exchange,
storage and drain outputs are duration-weighted monthly mean rates; heads
are those of the final substep. No time series is written for them.
:ref:`See more. <groundwater:Outputs of a coupled run>`

.. code-block:: json

   {
      "MODFLOW": {
         "output": {
            "heads": true,
            "river_leakage": true,
            "storage": false,
            "drain_flow": false,
            "root_depth": false,
         },
      },
   }

Configuration File Template
---------------------------

.. code-block:: json

   {
      "SIM_TIME": {
         "start": "01/01/2000",
         "end": "01/02/2000",

      "DIRECTORIES": {
         "input": "/Dataset/UIRB/",
         "output": "/Dataset/UIRB/output/",
         "etp": "/Dataset/UIRB/input/maps/etp/",
         "prec": "/Dataset/UIRB/input/maps/prec/",
         "ndvi": "/Dataset/UIRB/input/maps/ndvi/",
         "Kp": "/Dataset/UIRB/input/maps/kp/",
         "landuse": "/Dataset/UIRB/input/maps/landuse/",
      },
      "FILENAME_PREFIXES": {
         "etp_prefix": "etp",
         "prec_prefix": "prec",
         "ndvi_prefix": "ndvi",
         "kp_prefix": "kp",
         "landuse_prefix": "ldu",
      },
      "RASTERS": {
         "dem": "/Dataset/UIRB/input/maps/dem/dem.map",
         "clone": "/Dataset/UIRB/input/maps/clone/clone.map",
         "ndvi_max": "/Dataset/UIRB/input/maps/ndvi/ndvi_max.map",
         "ndvi_min": "/Dataset/UIRB/input/maps/ndvi/ndvi_min.map",
         "soil": "/Dataset/UIRB/input/maps/soil/soil.map",
         "samples": "/Dataset/UIRB/input/maps/samples/samples.map",
      },
      "TABLES": {
         "rainydays": "/Dataset/UIRB/input/tables/rainydays.txt",
         "a_i": "/Dataset/UIRB/input/tables/landuse/a_i.txt",
         "a_o": "/Dataset/UIRB/input/tables/landuse/a_o.txt",
         "a_s": "/Dataset/UIRB/input/tables/landuse/a_s.txt",
         "a_v": "/Dataset/UIRB/input/tables/landuse/a_v.txt",
         "manning": "/Dataset/UIRB/input/tables/landuse/manning.txt",
         "bulk_density": "/Dataset/UIRB/input/tables/soil/dg.txt",
         "K_sat": "/Dataset/UIRB/input/tables/soil/Kr.txt",
         "T_fcap": "/Dataset/UIRB/input/tables/soil/Tcc.txt",
         "T_sat": "/Dataset/UIRB/input/tables/soil/Tsat.txt",
         "T_wp": "/Dataset/UIRB/input/tables/soil/Tw.txt",
         "rootzone_depth": "/Dataset/UIRB/input/tables/soil/Zr.txt",
         "K_c_min": "/Dataset/UIRB/input/tables/landuse/kcmin.txt",
         "K_c_max": "/Dataset/UIRB/input/tables/landuse/kcmax.txt",
      },
      "GRID": {
         "grid": 500.0,
      },
      "CALIBRATION": {
         "alpha": 4.5,
         "b": 0.5,
         "w_1": 0.333,
         "w_2": 0.333,
         "w_3": 0.334,
         "rcd": 5.0,
         "f": 0.5,
         "alpha_gw": 0.5,
         "x": 0.5,
      },
      "INITIAL_SOIL_CONDITIONS": {
         "T_ini": 1.0,
         "bfw_ini": 10.0,
         "bfw_lim": 5.0,
         "S_sat_ini": 100.0,
      },
      "CONSTANTS": {
         "fpar_max": 0.95,
         "fpar_min": 0.001,
         "lai_max": 12.0,
         "i_imp": 2.5,
      },
      "GENERATE_FILE": {
         "itp": true,
         "bfw": true,
         "srn": true,
         "eta": true,
         "lfw": true,
         "rec": true,
         "smc": true,
         "rnf": true,
         "arn": true,
         "tss": true,
      },
      "RASTER_FILE_FORMAT": {
         "map_raster_series": true,
         "tiff_raster_series": true,
      },
      "MODFLOW": {
         "enabled": false,
         "top": "/Dataset/UIRB/input/modflow/top.map",
         "layers": [
            {
               "name": "aquifer",
               "bottom": "/Dataset/UIRB/input/modflow/bottom.map",
               "initial_head": "/Dataset/UIRB/input/modflow/head.map",
               "boundary": "/Dataset/UIRB/input/modflow/bound.map",
               "laytype": 1,
               "horizontal_conductivity": 0.5,
               "vertical_conductivity": 0.1,
               "specific_yield": 0.15,
            },
         ],
         "river": {
            "enabled": true,
            "entries": [
               {
                  "layers": [1],
                  "stage": "/Dataset/UIRB/input/modflow/riv_stage.map",
                  "bottom": "/Dataset/UIRB/input/modflow/riv_bot.map",
                  "conductance": "/Dataset/UIRB/input/modflow/riv_cond.map",
               },
            ],
         },
      },
   }

The ``MODFLOW`` section is optional. The template shows it disabled, which the
validation reports as ignored: remove it, or set ``enabled`` to ``true`` to
couple the run to MODFLOW, see :ref:`userguide:MODFLOW Groundwater Coupling`.

------------------

Running RUBEM
-------------

The ``rubem`` command groups its work in subcommands: ``run`` executes a
simulation, ``calibrate`` fits the calibration parameters to an observed
series, ``config schema`` prints the JSON Schema of the configuration file and
``preprocess`` prepares the input rasters and tables. Running it without arguments shows
the available commands:

.. code-block:: console

   $ rubem
   Usage: rubem [OPTIONS] COMMAND [ARGS]...

     Rainfall rUnoff Balance Enhanced Model (RUBEM)

   Options:
     -V, --version  Show the version and exit.
     -h, --help     Show this message and exit.

   Commands:
     run         Run a simulation from a configuration file.
     calibrate   Calibrate the model parameters against an observed series.
     config      Inspect the configuration file format.
     preprocess  Prepare model inputs: inspect and convert rasters, build...

.. note::

   The former ``rubem -c <config>`` spelling (without ``run``) still works for
   one minor release and prints a deprecation warning.

Command Line Options
````````````````````

Use ``-h`` or ``--help`` to get a brief description of each command and its arguments.

.. code-block:: console

   $ rubem run -h
   Usage: rubem run [OPTIONS]

     Run a simulation from a configuration file.

   Options:
     -c, --configfile <path>       Path to the configuration file (JSON).
                                   [required]
     -s, --skip-inputs-validation  Disable input files validation before running
                                   the model.
     --allow-blocking-problems     Run the model even if the input validation
                                   finds blocking problems; they are logged as
                                   errors instead of stopping the run.
     -h, --help                    Show this message and exit.

.. code-block:: console

   $ rubem calibrate -h
   Usage: rubem calibrate [OPTIONS]

     Calibrate the model parameters against an observed series.

   Options:
     -c, --configfile <path>         Path to the configuration file (JSON).
                                     [required]
     --observed <file>               Observed series at the sample stations (CSV
                                     or PCRaster TSS).  [required]
     -o, --run-dir <path>            Directory for the calibration artifacts.
                                     [required]
     --resume                        Resume from the last completed generation in
                                     the run directory.
     --variable <str>                Output variable compared with the observed
                                     series.  [default: arn]
     --efficiency <nse|kge|kge-prime>
                                     Efficiency maximized across the selected
                                     stations.  [default: nse]
     --spinup-steps <int range>      Leading time steps excluded from the
                                     efficiency.  [default: 0; x>=0]
     --maxiter <int range>           Total generation target. Defaults to 100 for
                                     a new search or the saved target on resume.
                                     [x>=1]
     --tol <float range>             Relative tolerance of population energies.
                                     [default: 0.01; x>=0]
     --atol <float range>            Absolute tolerance of population energies.
                                     [default: 0.0; x>=0]
     --stall-generations <int range>
                                     Generations over which to check efficiency
                                     gain (0 disables).  [default: 0; x>=0]
     --stall-min-delta, --stall-min-delta-nse <float range>
                                     Minimum best efficiency gain over the stall
                                     window.  [default: 0.001; x>=0]
     --popsize <int range>           Population multiplier of the search.
                                     [default: 15; x>=1]
     --seed <int>                    Search seed. Omit to draw a new seed or
                                     reuse the saved seed on resume.
     --workers <int range>           Parallel evaluations (default: all cores but
                                     one).  [x>=1]
     --temp-dir <path>               Parent of the per-evaluation output
                                     directories.
     --bound <str>                   Narrow the range of one parameter:
                                     NAME=MIN:MAX. A MODFLOW parameter
                                     (modflow.layers.<n>.specific_yield,
                                     modflow.layers.<n>.specific_storage,
                                     modflow.layers.<n>.kh.<class>,
                                     modflow.river.<i>.conductance) is searched
                                     only when bounded; see the calibration page
                                     of the documentation.
     --fix <str>                     Keep one parameter out of the search:
                                     NAME=VALUE; MODFLOW parameters use the names
                                     of --bound.
     --stations <str>                Station ids of the objective, comma-
                                     separated (default: every shared station).
     --allow-undefined-stations      Ignore selected stations whose observations
                                     cannot be scored.
     --init <sobol|latinhypercube|halton|random>
                                     Initial population of the search.  [default:
                                     sobol]
     --strategy <str>                Differential evolution strategy.  [default:
                                     best1exp]
     --polish / --no-polish          Refine the best candidate with a local
                                     search.  [default: no-polish]
     --sensitivity-check             Check each free parameter and stop before the search.
     --allow-blocking-problems       Search even if the input validation finds
                                     blocking problems; they are logged as errors
                                     instead of stopping the calibration.
     -h, --help                      Show this message and exit.

For a report on which free parameters affect the compared series, use ``--sensitivity-check``. See :ref:`calibration:Sensitivity check`.

The calibration search needs SciPy, which comes with ``pip install
"rubem[calibration]"``. It writes ``observed.csv`` (what the observations offer
at each station, before the search), ``provenance.json`` (the environment and
the command line that produced the run, also before the search),
``evaluations.csv`` (one row per evaluation), ``population.json`` (the
population of the last completed generation, what ``--resume`` continues from),
``stations.csv`` (the goodness of
fit of the best candidate at each station), ``best_<variable>.csv`` (its series
beside the observed one), ``result.json``, ``<config>-calibrated.json`` and the
``evaluations/`` directory of per-evaluation records into the ``--run-dir``,
which must be free of earlier provenance and evaluation records — unless
``--resume`` continues the interrupted search that wrote them, in which case
the records of both parts are consolidated and the summary counts them both.
``--bound`` and ``--fix`` are repeatable, one parameter each; ``--stations`` names
the gauges the objective averages, and the others are still measured and
reported. When the observations cannot support the chosen efficiency at a
selected gauge, RUBEM names the gauge and the cause. Use
``--allow-undefined-stations`` to fit the remaining gauges. At least one must be
usable. ``--allow-blocking-problems`` is the counterpart of the option of
``run``: the inputs are validated once, before the search, and the option lets
a configuration whose inputs carry blocking problems be searched on anyway.
The search ends on SciPy's convergence test
(``--tol``, ``--atol``), on the stall rule of ``--stall-generations`` and
``--stall-min-delta`` (``--stall-min-delta-nse`` is retained as an alias), or at ``--maxiter``. It also stops if every
evaluation in the initial population or a later generation fails. A saved
:file:`result.json` records the reason in ``termination``. For the objective,
parameter bounds, derivation of ``w3``, evaluation budget, progress reports
and configuration requirements, see :doc:`Calibration </calibration>`.

.. code-block:: console

   $ rubem calibrate -c project-config.json --observed observed.csv -o calibration \
       --spinup-steps 12
   Loading configuration and validating inputs...
   Calibration started...
   Seed: 3358297306 (drawn, none was given)
   The calibration compares 216 time step(s); the observed series covers 216 of them, the step(s) 13 to 228.
   Station 1: 198 observed value(s) on the compared steps, 18 dropped as gaps.
   Calibrating 8 free parameter(s) with 128 population member(s) per generation and at most 100 generation(s): up to 12928 model run(s), on 15 worker process(es).
   Generation 1: best objective 1.60757e+06, best NSE 0.599055, 256 evaluation(s) recorded, 1 failed this generation, 247.00 s elapsed.
   Generation 16: best objective 160757, best NSE 0.873210, 2048 evaluation(s) recorded, 0 failed this generation, 238.00 s elapsed.
   Calibration finished after 2048 evaluation(s) in 16 generation(s): best objective 160757, best NSE 0.873210.
   Calibration finished successfully!
   Best NSE: 0.873210
   Best objective: 160757
   Evaluations: 2048
   Generations: 16
   Evaluations table: /basins/ipojuca/calibration/evaluations.csv
   Result: /basins/ipojuca/calibration/result.json
   Calibrated configuration: /basins/ipojuca/calibration/project-config-calibrated.json
   Observed summary: /basins/ipojuca/calibration/observed.csv
   Stations table: /basins/ipojuca/calibration/stations.csv
   Best candidate series: /basins/ipojuca/calibration/best_arn.csv

Use ``-V`` or ``--version`` to get the version of the RUBEM.

.. code-block:: console

   $ rubem --version
   RUBEM v0.10.0.dev0

Use ``config schema`` to print the JSON Schema of the configuration file
(format 1.0 by default; ``--format legacy`` for the format documented in this
guide).

.. code-block:: console

   $ rubem config schema
   $ rubem config schema --format legacy

Use ``config migrate`` to convert a legacy configuration file to format 1.0.
The migrated file is written next to the source as ``<name>-v1.json`` (or to
``-o``), with its paths rebased onto the destination directory; an existing
destination is only overwritten with ``--force``.

.. code-block:: console

   $ rubem config migrate -c project-config.json
   Wrote /path/to/project-config-v1.json

Use ``-c`` or ``--configfile`` to set the path of the RUBEM configuration file.

.. code-block:: console

   $ rubem run --configfile project-config.json
   .## Timestep 1 of 24
   .## Timestep 2 of 24
   .## Timestep 3 of 24
   .## Timestep 4 of 24
   .## Timestep 5 of 24
   .## Timestep 6 of 24
   .## Timestep 7 of 24
   .## Timestep 8 of 24
   .## Timestep 9 of 24
   .## Timestep 10 of 24
   .## Timestep 11 of 24
   .## Timestep 12 of 24
   .## Timestep 13 of 24
   .## Timestep 14 of 24
   .## Timestep 15 of 24
   .## Timestep 16 of 24
   .## Timestep 17 of 24
   .## Timestep 18 of 24
   .## Timestep 19 of 24
   .## Timestep 20 of 24
   .## Timestep 21 of 24
   .## Timestep 22 of 24
   .## Timestep 23 of 24
   .## Timestep 24 of 24

Use ``-s`` or ``--skip-inputs-validation`` to skip the validation of the
content of the input files: the checks do not run at all, so the run neither
stops on a blocking problem nor reports one. Use ``--allow-blocking-problems``
instead to keep the checks and their report, but not the stop: every problem is
still logged, the non-blocking ones as warnings and the blocking ones as
errors, followed by one error line stating that the simulation continues
despite them, and the run goes on. Exploring a dataset, or reproducing a
published run whose inputs fail a check, are the cases the option is meant
for. The two options cannot be combined, since ``-s`` skips the very checks
the other one reports: doing so is a usage error (exit code 2). A run forced
this way exits with 0 when it completes and with 1 when it fails, as it does
when a structural problem (a missing member of a raster series, a member on
another grid) is reached by the simulation. Failures that are not validation
problems still stop the run before it starts: a configuration file that does
not match the schema, a lookup table file that is not there, no raster format
enabled, or a DEM, clone and georeference that do not share their geometry.
With an enabled :ref:`MODFLOW section <userguide:MODFLOW Groundwater Coupling>`,
``-s`` still checks that its input files exist and that the MODFLOW runtime is
installed, since the coupled run cannot start without them.

.. code-block:: console

   $ rubem run -c project-config.json --allow-blocking-problems
   Loading configuration and validating inputs...
   2026-09-22T10:27:30-0300.119 [WRN] rubem.configuration.model_configuration: Configuration problems found: 1
   2026-09-22T10:27:30-0300.119 [ERR] rubem.configuration.model_configuration: Configuration problem: Rainy days lookup table does not cover every month.: Missing months: [12]. The simulation cannot run with this table. /path/to/rainydays.txt
   2026-09-22T10:27:30-0300.119 [ERR] rubem.configuration.model_configuration: Simulation continues despite 1 blocking problem(s).
   Simulation started...
   .## Timestep 1 of 24
   .## Timestep 2 of 24

   -- Omitted for brevity --

   .## Timestep 24 of 24
   Simulation finished successfully!
   Elapsed time: 12 seconds
