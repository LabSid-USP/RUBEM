from __future__ import annotations

import warnings

import pcraster as pcr
from pcraster._pcraster import Field


class Interception:
    """Class to calculate interception.

    This class contains methods to calculate Simple Ratio (SR), Crop Coefficient (Kc),
    Fraction of Photosynthetically Active Radiation (FPAR), Leaf Area Index (LAI),
    and Interception.
    """

    @staticmethod
    def get_reflectances_simple_ratio(ndvi: Field) -> Field:
        """Return Reflectances Simple Ratio (SR).

        :param ndvi: Normalized Difference Vegetation Index (NDVI) at the pixel
        :type ndvi: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :returns: Reflectances Simple Ratio (SR) [-]
        :rtype: Field ``PCRASTER_VALUESCALE=VS_SCALAR``
        """
        return (1 + ndvi) / (1 - ndvi)

    @staticmethod
    def get_reflectances_simple_ration(ndvi: Field) -> Field:
        """Deprecated spelling of :meth:`get_reflectances_simple_ratio`."""
        warnings.warn(
            "get_reflectances_simple_ration is deprecated; use get_reflectances_simple_ratio.",
            DeprecationWarning,
            stacklevel=2,
        )
        return Interception.get_reflectances_simple_ratio(ndvi)

    @staticmethod
    def get_crop_coef(
        ndvi: Field,
        ndvi_min: Field,
        ndvi_max: Field,
        crop_coef_min: Field,
        crop_coef_max: Field,
    ) -> Field:
        """Return Crop Coefficient (Kc).

        :param ndvi: Normalized Difference Vegetation Index (NDVI) at the pixel
        :type ndvi: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param ndvi_min: Minimum Normalized Difference Vegetation Index (NDVI) at the pixel
        :type ndvi_min: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param ndvi_max: Maximum Normalized Difference Vegetation Index (NDVI) at the pixel
        :type ndvi_max: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param crop_coef_min: Minimum Crop Coefficient landuse class [-]
        :type crop_coef_min: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param crop_coef_max: Maximum Crop Coefficient landuse class [-]
        :type crop_coef_max: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :returns: Crop Coefficient (Kc) [-]
        :rtype: Field ``PCRASTER_VALUESCALE=VS_SCALAR``
        """
        return crop_coef_min + (
            (crop_coef_max - crop_coef_min) * ((ndvi - ndvi_min) / (ndvi_max - ndvi_min))
        )

    @staticmethod
    def get_fpar(
        fpar_min: float,
        fpar_max: float,
        reflectances_simple_ratio: Field,
        reflectances_simple_ratio_min: Field,
        reflectances_simple_ratio_max: Field,
    ) -> Field:
        """Return Fraction of Photosynthetically Active Radiation (FPAR).

        :param fpar_min: Minimum Fraction of Photosynthetically Active Radiation [-]
        :type fpar_min: float

        :param fpar_max: Maximum Fraction of Photosynthetically Active Radiation [-]
        :type fpar_max: float

        :param reflectances_simple_ratio: Reflectances Simple Ratio [-]
        :type reflectances_simple_ratio: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param reflectances_simple_ratio_min: Minimum Reflectances Simple Ratio [-]
        :type reflectances_simple_ratio_min: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param reflectances_simple_ratio_max: Maximum Reflectances Simple Ratio [-]
        :type reflectances_simple_ratio_max: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :returns: Fraction of Photosynthetically Active Radiation (FPAR) [-]
        :rtype: Field ``PCRASTER_VALUESCALE=VS_SCALAR``
        """
        fpar_comp = (
            (reflectances_simple_ratio - reflectances_simple_ratio_min)
            * (fpar_max - fpar_min)
            / (reflectances_simple_ratio_max - reflectances_simple_ratio_min)
        ) + fpar_min
        return pcr.min(fpar_comp, fpar_max)

    @staticmethod
    def get_leaf_area_index(
        fpar: Field,
        fpar_max: float,
        leaf_area_index_max: float | Field,
    ) -> Field:
        """Return Leaf Area Index (LAI).

        :param fpar: Fraction of Photosynthetically Active Radiation (FPAR) [-]
        :type fpar: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param fpar_max: Maximum Fraction of Photosynthetically Active Radiation (FPAR) [-]
        :type fpar_max: float

        :param leaf_area_index_max: Maximum Leaf Area Index [-], a constant or a field with
            the maximum of each land use class
        :type leaf_area_index_max: float or Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :returns: Leaf Area Index (LAI) [-]
        :rtype:Field ``PCRASTER_VALUESCALE=VS_SCALAR``
        """
        return leaf_area_index_max * ((pcr.log10(1 - fpar)) / (pcr.log10(1 - fpar_max)))

    @staticmethod
    def get_interception(
        alfa: float,
        leaf_area_index: Field,
        precipitation: Field,
        rainy_days: Field,
        vegetated_area_fraction: Field,
    ) -> Field:
        """Return the interception of the step [mm] (equations S14 to S17 of the supplement).

        The equation is a per-event rainfall interception model, after Rutter and
        Gash: with ``Phi = 1 - exp(-0.463 * LAI)`` and ``k = Phi / (alpha * LAI)``,

        ``I = a_v * P * (1 - exp(-Phi * n_r / (1 + P * k)))``

        and, for a large ``P``, ``I -> a_v * alpha * LAI * n_r``: the canopy storage
        capacity (``alpha * LAI``, in mm) times the number of events in the step. In
        monthly mode ``n_r`` is the number of rainy days of the month (``rainydays``
        table); in daily mode ``n_r = 1`` and the equation is the single-event one,
        which saturates at the canopy storage capacity. The constant 0.463 only
        enters ``Phi`` and does not depend on the time step.

        :param alfa: Canopy storage capacity per unit of LAI [mm]
        :type alfa: float

        :param leaf_area_index: Leaf Area Index (LAI) [-]
        :type leaf_area_index: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param precipitation: Precipitation of the step [mm]
        :type precipitation: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param rainy_days: Number of rain events in the step, ``n_r`` (rainy days of the
            month in monthly mode; 1 in daily mode) [-]
        :type rainy_days: Field ``PCRASTER_VALUESCALE=VS_SCALAR`` or float

        :param vegetated_area_fraction: Vegetated Area Fraction
        :type vegetated_area_fraction: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :returns: Interception of the step [mm]
        :rtype: Field ``PCRASTER_VALUESCALE=VS_SCALAR``
        """
        # condition of precipitation, to divide by non zero number (missing value)
        prec = pcr.ifthenelse(
            precipitation != 0,
            precipitation,
            pcr.scalar(1e-5),
        )

        partial_den = 1 + (
            precipitation * ((1 - pcr.exp(-0.463 * leaf_area_index)) / (alfa * leaf_area_index))
        )

        min_daily_interception_limit = alfa * leaf_area_index * (1 - (1 / partial_den))

        interception_rate = 1 - pcr.exp(-min_daily_interception_limit * rainy_days / prec)

        # Total interception
        return vegetated_area_fraction * precipitation * interception_rate
