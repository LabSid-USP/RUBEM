import pcraster as pcr
from pcraster._pcraster import Field


class SurfaceRunoff:
    """Class to calculate surface runoff.

    This class contains methods to calculate coefficient representing soil moisture conditions (Ch),
    potential runoff coefficient for permeable areas (Cper), percentage of impervious surface per grid cell and
    the potential runoff coefficient of the impervious area (Cimp), weighted potential runoff coefficient (Cwp),
    actual runoff coefficient (Csr), and surface runoff.
    """

    @staticmethod
    def get_coef_soil_moist_conditions(
        actual_soil_moist_cont: Field,
        soil_bulk_density: Field,
        rootzone_depth: Field,
        soil_moist_cont_sat_point: Field,
        beta: float,
    ) -> Field:
        """Return coefficient representing soil moisture conditions (Ch).

        :param actual_soil_moist_cont: Actual Soil moisture content [mm]
        :type actual_soil_moist_cont: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param soil_bulk_density: Soil Bulk Density [g/cm3]
        :type soil_bulk_density:Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param rootzone_depth: Depth Rootzone [cm]
        :type rootzone_depth: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param soil_moist_cont_sat_point: Soil moisture content at saturation point [-]
        :type soil_moist_cont_sat_point: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param beta: Rainfall Intensity parameter (calibrated)
        :type beta: float

        :returns: Coefficient representing soil moisture conditions [-]
        :rtype: Field ``PCRASTER_VALUESCALE=VS_SCALAR``
        """

        return (actual_soil_moist_cont / soil_moist_cont_sat_point) ** beta

    @staticmethod
    def get_runoff_coef_permeable_areas(
        soil_water_coef_permeable_area: Field,
        soil_bulk_density: Field,
        rootzone_depth: Field,
        land_surface_slope: Field,
        manning: Field,
        w1: float,
        w2: float,
        w3: float,
    ) -> Field:
        """Return the potential runoff coefficient for permeable areas (Cper).

        :param soil_water_coef_permeable_area: Soil water content at wilting point
        :type soil_water_coef_permeable_area: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param soil_bulk_density: Soil Bulk Density [g/cm3]
        :type soil_bulk_density:Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param rootzone_depth: Depth Rootzone [cm]
        :type rootzone_depth: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param land_surface_slope: Land surfafe slope [%]
        :type land_surface_slope: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param manning: Manning's roughness coefficient [-]
        :type manning: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param w1: Weight for landuse component [-]
        :type w1: float

        :param w2: Weight for soil component [-]
        :type w2: float

        :param w3: Weight for slope component [-]
        :type w3: float

        :returns: Potential runoff coefficient for permeable areas (Cper).
        :rtype: Field ``PCRASTER_VALUESCALE=VS_SCALAR``
        """
        tuw = soil_water_coef_permeable_area / (
            soil_bulk_density * rootzone_depth * 10
        )  # [%] soil wilting point
        return (
            w1 * (0.02 / manning)
            + w2 * (tuw / (1 - tuw))
            + w3 * (land_surface_slope / (10 + land_surface_slope))
        )

    @staticmethod
    def get_impervious_surface_percent_per_grid_cell(
        open_water_area_fraction: Field, impervious_area_fraction: Field
    ) -> Field:
        """Return percentage of impervious surface per grid cell.

        :param open_water_area_fraction: Open Water Area Fraction [-]
        :type open_water_area_fraction: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param impervious_area_fraction: Impervious Area Fraction [-]
        :type impervious_area_fraction: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :returns: Percentage of impervious surface per grid cell
        :rtype: Field ``PCRASTER_VALUESCALE=VS_SCALAR``
        """

        return open_water_area_fraction + impervious_area_fraction

    @staticmethod
    def get_runoff_coef_impervious_area(
        percent_impervious_surface_per_grid_cell: Field,
    ) -> Field:
        """Return the Potential runoff coefficient of the impervious area.

        :param percent_impervious_surface_per_grid_cell: percentage of impervious surface per grid cell
        :type percent_impervious_surface_per_grid_cell: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :returns: Potential runoff coefficient of the impervious area
        :rtype: Field ``PCRASTER_VALUESCALE=VS_SCALAR``
        """
        return 0.09 * pcr.exp(2.4 * percent_impervious_surface_per_grid_cell)

    @staticmethod
    def get_weighted_pot_runoff_coef(
        percent_impervious_surface_per_grid_cell: Field,
        runoff_coef_permeable_areas: Field,
        runoff_coef_impervious_area: Field,
    ) -> Field:
        """Return weighted potential runoff coefficient (Cwp).

        :param percent_impervious_surface_per_grid_cell: Percentage of impervious surface per grid cell
        :type percent_impervious_surface_per_grid_cell: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param runoff_coef_permeable_areas: Runoff coefficient for permeable areas (Cper)
        :type runoff_coef_permeable_areas: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param runoff_coef_impervious_area: Runoff coefficient of the impervious area [-]
        :type runoff_coef_impervious_area: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :returns: Weighted potential runoff coefficient (Cwp)
        :rtype: Field ``PCRASTER_VALUESCALE=VS_SCALAR``
        """
        return (
            (1 - percent_impervious_surface_per_grid_cell) * runoff_coef_permeable_areas
            + percent_impervious_surface_per_grid_cell * runoff_coef_impervious_area
        )

    @staticmethod
    def get_actual_runoff_coef(
        weighted_pot_runoff_coef: Field,
        average_daily_rainfall: Field,
        regional_consec_dryness: float,
    ) -> Field:
        """Return the actual runoff coefficient C_SR (equation S5 of the supplement).

        ``C_SR = C_wp * P_MD / (C_wp * P_MD - RCD * C_wp + RCD)``

        ``P_MD`` is the mean daily rainfall on rainy days, in mm/day, in both modes:
        ``P/n_r`` in monthly mode (the rainfall of the month divided by its rainy
        days) and the rainfall of the day in daily mode (``n_r = 1``). Since ``P_MD``
        is already a daily depth in monthly mode, ``RCD`` (mm, on the scale of
        ``P_MD``) keeps its meaning with the time step.

        On a dry step ``P_MD = 0`` gives ``C_SR = 0`` without computing the
        division: with ``C_wp = 1`` the denominator, ``RCD * (1 - C_wp)``, is zero
        as well, and the 0/0 would become a missing value that the root zone
        moisture would carry to every later step. The configuration check
        (``check_runoff_coefficient_domain``) blocks ``C_wp >= 1`` coming from the
        tables and the weights, but computes in float64, and a ``C_wp`` of
        0.9999... can round to 1 in the float32 of PCRaster; it also warns when
        the slope can bring ``C_wp`` to 1. With ``P_MD = 0`` the runoff of the
        step is zero whatever ``C_SR`` is: the value 0 only avoids the missing
        value.

        :param weighted_pot_runoff_coef: Weighted potential runoff coefficient (Cwp)
        :type weighted_pot_runoff_coef: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param average_daily_rainfall: Mean daily rainfall on rainy days, P_MD [mm/day]
        :type average_daily_rainfall: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param regional_consec_dryness: Regional consecutive dryness level, RCD [mm]
        :type regional_consec_dryness: float

        :returns: Actual runoff coefficient (Csr) [-]
        :rtype: Field ``PCRASTER_VALUESCALE=VS_SCALAR``
        """
        denominator = (
            weighted_pot_runoff_coef * average_daily_rainfall
            - regional_consec_dryness * weighted_pot_runoff_coef
            + regional_consec_dryness
        )
        dry = average_daily_rainfall == 0
        return pcr.ifthenelse(
            dry,
            pcr.scalar(0),
            (weighted_pot_runoff_coef * average_daily_rainfall)
            / pcr.ifthenelse(dry, pcr.scalar(1), denominator),
        )

    @staticmethod
    def get_surface_runoff(
        actual_runoff_coef: Field,
        soil_moist_cond_coef: Field,
        precipitation: Field,
        interception: Field,
        open_water_area_fraction: Field,
        evapotranspiration_open_water_area: Field,
        actual_soil_moist_cont: Field,
        soil_moist_cont_sat_point: Field,
    ) -> Field:
        """Return the surface runoff of the step [mm] (equations S4 and S13 of the supplement).

        ``SR = C_SR * C_h * (P - I)`` on a permeable unsaturated cell; ``P - I`` on a
        saturated soil; ``P - ET_ow`` (when positive) on a water cell. The equation
        partitions the depth of the step and has no time constant: it holds for the
        monthly and the daily modes, with every depth in the unit of the step
        (mm/month or mm/day).

        :param actual_runoff_coef: Actual runoff coefficient (Csr) [-]
        :type actual_runoff_coef: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param soil_moist_cond_coef: Coefficient representing soil moisture conditions (Ch)
        :type soil_moist_cond_coef: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param precipitation: Precipitation of the step [mm]
        :type precipitation: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param interception: Interception of the step [mm]
        :type interception: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param open_water_area_fraction: Open Water Area Fraction [-]
        :type open_water_area_fraction: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param evapotranspiration_open_water_area: Evaporation of Open Water Area [mm]
        :type evapotranspiration_open_water_area: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param actual_soil_moist_cont : Actual soil moisture content non-saturated zone [mm]
        :type actual_soil_moist_cont : Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param soil_moist_cont_sat_point: Soil moisture content at saturation point [-]
        :type soil_moist_cont_sat_point: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :returns: Surface runoff of the step [mm]
        :rtype: Field ``PCRASTER_VALUESCALE=VS_SCALAR``
        """
        # condition for pixel of water
        cond_water_pixel = pcr.scalar(open_water_area_fraction == 1)
        # condition for positive value for (prec - ETao)
        cond_positive_prec_etowa = pcr.scalar(
            (precipitation - evapotranspiration_open_water_area) > 0
        )
        partial_surface_runoff = (
            actual_runoff_coef * soil_moist_cond_coef * (precipitation - interception)
        ) * (1 - cond_water_pixel) + (
            precipitation - evapotranspiration_open_water_area
        ) * cond_positive_prec_etowa * cond_water_pixel

        # condition for tur > tursat
        cond_saturation = pcr.scalar(actual_soil_moist_cont == soil_moist_cont_sat_point)
        return (
            (partial_surface_runoff * (1 - cond_saturation))
            + (precipitation - interception) * (cond_saturation) * (1 - cond_water_pixel)
            + partial_surface_runoff * (cond_water_pixel)
        )
