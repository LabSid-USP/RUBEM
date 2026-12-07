import pcraster as pcr
from pcraster._pcraster import Field


class Soil:
    """Class to calculate soil processes.

    This class contains methods to calculate Lateral Flow (LF), Recharge (REC),
    Baseflow (BF), Actual Soil Moisture Content at non-saturated zone (TUr),
    and Actual Water Content at saturated zone (TUs).
    """

    @staticmethod
    def get_lateral_flow(
        preferred_flow_direction: float,
        hydraulic_cond_coef: Field,
        actual_soil_moist_cont: Field,
        soil_moist_cont_sat_point: Field,
    ):
        """Return the lateral flow of the step in the pixel [mm] (equation S31 of the supplement).

        ``LF = f * K_R * (TU_R / TU_sat)**2``. The ratio ``TU_R / TU_sat`` and ``f`` are
        dimensionless, so ``LF`` has the unit of ``K_R``, a depth per time step. The
        code does not convert ``K_R``: the ``k_sat`` table is in mm/month in monthly
        mode and must be in mm/day in daily mode.

        :param preferred_flow_direction: preferred flow direction parameter [-]
        :type preferred_flow_direction: float

        :param hydraulic_cond_coef: Hydraulic conductivity of the soil class, K_R
            [mm per time step: mm/month in monthly mode, mm/day in daily mode]
        :type hydraulic_cond_coef: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param actual_soil_moist_cont : Actual soil moisture content non-saturated zone [mm]
        :type actual_soil_moist_cont : Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param soil_moist_cont_sat_point: Soil moisture content at saturation point []
        :type soil_moist_cont_sat_point: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :returns: Lateral Flow [mm]
        :rtype: Field ``PCRASTER_VALUESCALE=VS_SCALAR``
        """
        return (
            preferred_flow_direction
            * hydraulic_cond_coef
            * ((actual_soil_moist_cont / soil_moist_cont_sat_point) ** 2)
        )

    @staticmethod
    def get_recharge(
        preferred_flow_direction: float,
        hydraulic_cond_coef: Field,
        actual_soil_moist_cont: Field,
        soil_mois_cont_sat_point: Field,
    ) -> Field:
        """Return the recharge of the step in the pixel [mm] (equation S32 of the supplement).

        ``REC = (1 - f) * K_R * (TU_R / TU_sat)**2``, read like the lateral flow:
        ``REC`` has the unit of ``K_R``, a depth per time step.

        :param preferred_flow_direction: preferred flow direction parameter [-]
        :type preferred_flow_direction: float

        :param hydraulic_cond_coef: Hydraulic conductivity of the soil class, K_R
            [mm per time step: mm/month in monthly mode, mm/day in daily mode]
        :type hydraulic_cond_coef: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param actual_soil_moist_cont : Actual soil moisture content non-saturated zone [mm]
        :type actual_soil_moist_cont : Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param soil_mois_cont_sat_point: Soil moisture content at saturation point [-]
        :type soil_mois_cont_sat_point: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :returns: Recharge of the step [mm]
        :rtype: Field ``PCRASTER_VALUESCALE=VS_SCALAR``
        """
        return (
            (1 - preferred_flow_direction)
            * hydraulic_cond_coef
            * ((actual_soil_moist_cont / soil_mois_cont_sat_point) ** 2)
        )

    @staticmethod
    def get_baseflow(
        previous_baseflow: Field,
        baseflow_recession_coef: float,
        recharge: Field,
        water_cont_sat_zone: Field,
        threshold_for_baseflow_ocurrence: Field,
    ) -> Field:
        """Return Baseflow in the pixel [mm].

        The baseflow given by the recession equation is limited to the water
        available in the saturated zone during the timestep, i.e. the storage
        of the previous timestep plus the recharge, so that the saturated-zone
        balance never becomes negative.

        Equation S33 of the supplement, a linear reservoir discretised over the step:
        ``BF_t = BF_{t-1} * exp(-alpha_gw) + (1 - exp(-alpha_gw)) * REC_t``.
        ``exp(-alpha_gw)`` is the fraction of the baseflow kept from one step to the
        next and ``1/alpha_gw`` is the memory in steps, so ``alpha_gw`` is per time
        step: the same value gives a memory of ``1/alpha_gw`` months in monthly mode
        and of ``1/alpha_gw`` days in daily mode. The code does not convert it; in
        daily mode the value should come from the observed daily recession. The
        baseflow equation of SPHY (Terink et al., 2015), a daily model, has the same
        form.

        :param previous_baseflow: Baseflow at timestep t-1 [mm per time step]
        :type previous_baseflow: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param baseflow_recession_coef: Baseflow recession coefficient alpha_gw (calibrated),
            per time step [-]
        :type baseflow_recession_coef: float

        :param recharge: Recharge at timestep t [mm]
        :type recharge: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param water_cont_sat_zone: Water content at saturated zone at timestep t-1 [mm]
        :type water_cont_sat_zone: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param threshold_for_baseflow_ocurrence: Threshold for baseflow occurrence [mm]
        :type threshold_for_baseflow_ocurrence: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :returns: Baseflow of the step [mm], limited to ``water_cont_sat_zone + recharge``
        :rtype: Field ``PCRASTER_VALUESCALE=VS_SCALAR``
        """

        # Baseflow occurs only above the defined saturated-zone threshold
        cond_lim_for_baseflow = pcr.scalar(water_cont_sat_zone > threshold_for_baseflow_ocurrence)

        # Baseflow calculated according to the RUBEM recession equation
        calculated_baseflow = (
            (previous_baseflow * ((pcr.exp(1)) ** -baseflow_recession_coef))
            + (1 - ((pcr.exp(1)) ** -baseflow_recession_coef)) * recharge
        ) * cond_lim_for_baseflow

        # Water effectively available in the saturated zone
        available_water = water_cont_sat_zone + recharge

        # Baseflow cannot exceed available water
        return pcr.min(
            calculated_baseflow,
            available_water,
        )

    # First soil layer
    @staticmethod
    def get_actual_soil_moist_cont(
        previous_soil_moist_cont: Field,
        precipitation: Field,
        interception: Field,
        surface_runoff: Field,
        lateral_flow: Field,
        recharge: Field,
        actual_evapotranspiration: Field,
        open_water_area_fraction: Field,
        soil_moist_cont_sat_point: Field,
    ) -> Field:
        """Return Actual Soil Moisture Content at non-saturated zone in the pixel [mm].

        Equations S1, S2 and S12 of the supplement:
        ``TU_R,t = TU_R,t-1 + (P - I) - SR - LF - REC - ET_R``, bounded to
        ``[0, TU_sat]``; on a cell fully covered by water, ``TU_R = TU_sat``. It is an
        explicit mass balance without a time constant: it holds in both modes, with
        the storage in mm and the fluxes in mm per time step (mm/month or mm/day).
        The outgoing fluxes (SR, LF, REC, ET_R) use the moisture at the start of the
        step.

        :param previous_soil_moist_cont: Soil moisture content at timestep t-1 [mm]
        :type previous_soil_moist_cont: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param precipitation: Precipitation of the step [mm]
        :type precipitation: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param interception: Interception of the step [mm]
        :type interception: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param surface_runoff: Surface runoff of the step [mm]
        :type surface_runoff: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param lateral_flow: Lateral flow of the step [mm]
        :type lateral_flow: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param recharge: Recharge of the step [mm]
        :type recharge: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param actual_evapotranspiration: Actual evapotranspiration of the step [mm]
        :type actual_evapotranspiration: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param open_water_area_fraction: Open Water Area Fraction [-]
        :type open_water_area_fraction: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param soil_moist_cont_sat_point: Soil moisture content at saturation point []
        :type soil_moist_cont_sat_point: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :returns: Soil Moisture Content [mm]
        :rtype: Field ``PCRASTER_VALUESCALE=VS_SCALAR``
        """

        # condition for pixel of water, if open_water_area_fraction different of 1 (not water)
        cond_water_pixel = pcr.scalar(open_water_area_fraction != 1)
        # soil balance
        balance = (
            previous_soil_moist_cont
            + precipitation
            - interception
            - surface_runoff
            - lateral_flow
            - recharge
            - actual_evapotranspiration
        )
        # condition for positive balance
        cond_positive_balance = pcr.scalar(balance > 0)
        # if balance is negative TUR = 0, + if pixel is water, TUR = TUsat
        partial_soil_moist_cont = (
            balance * cond_positive_balance
        ) * cond_water_pixel + soil_moist_cont_sat_point * (1 - cond_water_pixel)
        # condition for tur > tursat
        cond_saturation = pcr.scalar(partial_soil_moist_cont < soil_moist_cont_sat_point)
        # If Tur>tsat, TUR=TUsat
        return (partial_soil_moist_cont * cond_saturation) + soil_moist_cont_sat_point * (
            1 - cond_saturation
        )

    # Second soil layer
    @staticmethod
    def get_actual_water_cont_sat_zone(
        previous_water_cont_sat_zone: Field,
        recharge: Field,
        baseflow: Field,
    ) -> Field:
        """Return Actual Water Content at saturated zone in the pixel [mm].

        ``TU_S,t = TU_S,t-1 + REC_t - BF_t``: mass balance of the saturated zone,
        without a time constant. It holds in both modes, with the storage in mm and
        the fluxes in mm per time step.

        :param previous_water_cont_sat_zone: Water content at saturated zone at timestep t-1 [mm]
        :type previous_water_cont_sat_zone: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param recharge: Recharge of the step [mm]
        :type recharge: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :param baseflow: Baseflow of the step [mm]
        :type baseflow: Field ``PCRASTER_VALUESCALE=VS_SCALAR``

        :returns: Water content at saturated zone [mm]
        :rtype: Field ``PCRASTER_VALUESCALE=VS_SCALAR``
        """
        # soil balance
        return previous_water_cont_sat_zone + recharge - baseflow
