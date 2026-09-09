"""Common unit conversions for OpenStudio/EnergyPlus workflows."""


class Convert:
    # flow
    M3_PER_SECOND_TO_CFM = 2118.88
    CFM_TO_M3_PER_SECOND = 1 / M3_PER_SECOND_TO_CFM
    W_PER_M3_PER_SECOND_TO_W_PER_CFM = 1 / M3_PER_SECOND_TO_CFM
    W_PER_CFM_TO_W_PER_M3_PER_SECOND = M3_PER_SECOND_TO_CFM

    # air flow in litres per second (L/s)
    M3_PER_SECOND_TO_L_PER_SECOND = 1000.0
    L_PER_SECOND_TO_M3_PER_SECOND = 1 / M3_PER_SECOND_TO_L_PER_SECOND
    CFM_TO_L_PER_SECOND = CFM_TO_M3_PER_SECOND * M3_PER_SECOND_TO_L_PER_SECOND  # ~0.471947
    L_PER_SECOND_TO_CFM = 1 / CFM_TO_L_PER_SECOND

    # flow per area
    M3_S_M2_TO_L_S_M2 = 1000.0
    L_S_M2_TO_M3_S_M2 = 1 / M3_S_M2_TO_L_S_M2
    M3_S_M2_TO_CFM_FT2 = 196.85  # 1 m³/(s·m²) = 196.85 cfm/ft²
    CFM_FT2_TO_M3_S_M2 = 1 / M3_S_M2_TO_CFM_FT2
    L_S_M2_TO_CFM_FT2 = M3_S_M2_TO_CFM_FT2 / M3_S_M2_TO_L_S_M2  # ~0.19685
    CFM_FT2_TO_L_S_M2 = 1 / L_S_M2_TO_CFM_FT2

    # liquid flow (US gallons per minute)
    GPM_TO_CUBIC_METERS_PER_SECOND = 0.0037854118 / 60.0  # ~6.30902e-5
    CUBIC_METERS_PER_SECOND_TO_GPM = 1 / GPM_TO_CUBIC_METERS_PER_SECOND
    GPM_TO_L_PER_SECOND = GPM_TO_CUBIC_METERS_PER_SECOND * 1000.0  # ~0.0630902
    L_PER_SECOND_TO_GPM = 1 / GPM_TO_L_PER_SECOND

    # power per water flow rate (e.g. Sizing:Plant / pump W-s/m³ fields)
    W_S_M3_TO_W_PER_L_S = 1 / 1000.0  # W per m³/s -> W per L/s
    W_PER_L_S_TO_W_S_M3 = 1000.0
    W_S_M3_TO_W_PER_GPM = GPM_TO_CUBIC_METERS_PER_SECOND  # ~6.30902e-5
    W_PER_GPM_TO_W_S_M3 = CUBIC_METERS_PER_SECOND_TO_GPM  # ~15850.3

    # blower-door pressure exponent: scale infiltration from 75 Pa to 5 Pa
    PA_FACTOR_75_TO_5 = (5.0 / 75.0) ** 0.6  # ~0.1969 (flow exponent n=0.6)

    # area
    M2_TO_FT2 = 10.7639
    FT2_TO_M2 = 1 / M2_TO_FT2

    # length
    M_TO_FT = 3.28084
    FT_TO_M = 1 / M_TO_FT

    # power / capacity
    W_TO_BTU_PER_HOUR = 3.41214
    BTU_PER_HOUR_TO_W = 1 / W_TO_BTU_PER_HOUR

    MBH_TO_W = 1000 * BTU_PER_HOUR_TO_W  # MBh = thousand Btu/h
    W_TO_MBH = 1 / MBH_TO_W
    MBH_TO_KW = MBH_TO_W / 1000.0

    TON_TO_W = 12000 * BTU_PER_HOUR_TO_W  # 1 ton = 12,000 Btu/h
    W_TO_TON = 1 / TON_TO_W

    KW_TO_W = 1000.0
    W_TO_KW = 1 / KW_TO_W

    HP_TO_W = 745.699872  # mechanical hp
    W_TO_HP = 1 / HP_TO_W

    # temperature difference (delta) - offset cancels, scale ratio only
    DELTA_F_TO_DELTA_C = 5 / 9
    DELTA_C_TO_DELTA_F = 9 / 5

    # static pressure (in H2O at 60F)
    IN_H2O_TO_PA = 248.84
    PA_TO_IN_H2O = 1 / IN_H2O_TO_PA

    # pressure (pounds per square inch)
    PSI_TO_PA = 6_894.757
    PA_TO_PSI = 1 / PSI_TO_PA

    # mass flow (pounds per hour)
    LB_PER_HR_TO_KG_PER_S = 0.45359237 / 3600  # ~1.25998e-4
    KG_PER_S_TO_LB_PER_HR = 1 / LB_PER_HR_TO_KG_PER_S

    # EER / IEER (Btu/W.h) -> COP (W/W)
    EER_TO_COP = BTU_PER_HOUR_TO_W
    COP_TO_EER = W_TO_BTU_PER_HOUR
    IEER_TO_COP = EER_TO_COP
    COP_TO_IEER = COP_TO_EER

    # energy (gigajoules) - EnergyPlus reports energy in J; utilities in GJ
    J_TO_GJ = 1e-9
    GJ_TO_J = 1 / J_TO_GJ
    MJ_TO_GJ = 1e-3
    GJ_TO_MJ = 1 / MJ_TO_GJ
    WH_TO_GJ = 3600 * J_TO_GJ  # 3.6e-6
    GJ_TO_WH = 1 / WH_TO_GJ
    KWH_TO_GJ = 1000 * WH_TO_GJ  # 3.6e-3
    GJ_TO_KWH = 1 / KWH_TO_GJ
    MWH_TO_GJ = 1e6 * WH_TO_GJ  # 3.6
    GJ_TO_MWH = 1 / MWH_TO_GJ
    # "kW" here is shorthand for kWh (energy over the reporting interval).
    KW_TO_GJ = KWH_TO_GJ
    GJ_TO_KW = GJ_TO_KWH
    BTU_TO_GJ = BTU_PER_HOUR_TO_W * 3600 * J_TO_GJ  # 1 Btu ~ 1055.06 J
    GJ_TO_BTU = 1 / BTU_TO_GJ
    KBTU_TO_GJ = 1000 * BTU_TO_GJ
    GJ_TO_KBTU = 1 / KBTU_TO_GJ
    THERM_TO_GJ = 100_000 * BTU_TO_GJ  # 1 therm = 100,000 Btu ~ 0.105506 GJ
    GJ_TO_THERM = 1 / THERM_TO_GJ
    TON_HOURS_TO_GJ = TON_TO_W * 3600 * J_TO_GJ  # 1 ton-hour = 12,000 Btu
    GJ_TO_TON_HOURS = 1 / TON_HOURS_TO_GJ

    @staticmethod
    def m3_per_second_to_cfm(value: float) -> float:
        return value * Convert.M3_PER_SECOND_TO_CFM

    @staticmethod
    def cfm_to_m3_per_second(value: float) -> float:
        return value * Convert.CFM_TO_M3_PER_SECOND

    @staticmethod
    def w_per_m3_per_second_to_w_per_cfm(value: float) -> float:
        return value * Convert.W_PER_M3_PER_SECOND_TO_W_PER_CFM

    @staticmethod
    def w_per_cfm_to_w_per_m3_per_second(value: float) -> float:
        return value * Convert.W_PER_CFM_TO_W_PER_M3_PER_SECOND

    @staticmethod
    def m3_per_second_to_l_per_second(value: float) -> float:
        return value * Convert.M3_PER_SECOND_TO_L_PER_SECOND

    @staticmethod
    def l_per_second_to_m3_per_second(value: float) -> float:
        return value * Convert.L_PER_SECOND_TO_M3_PER_SECOND

    @staticmethod
    def cfm_to_l_per_second(value: float) -> float:
        return value * Convert.CFM_TO_L_PER_SECOND

    @staticmethod
    def l_per_second_to_cfm(value: float) -> float:
        return value * Convert.L_PER_SECOND_TO_CFM

    @staticmethod
    def m3_s_m2_to_l_s_m2(value: float) -> float:
        return value * Convert.M3_S_M2_TO_L_S_M2

    @staticmethod
    def l_s_m2_to_m3_s_m2(value: float) -> float:
        return value * Convert.L_S_M2_TO_M3_S_M2

    @staticmethod
    def m3_s_m2_to_cfm_ft2(value: float) -> float:
        return value * Convert.M3_S_M2_TO_CFM_FT2

    @staticmethod
    def cfm_ft2_to_m3_s_m2(value: float) -> float:
        return value * Convert.CFM_FT2_TO_M3_S_M2

    @staticmethod
    def l_s_m2_to_cfm_ft2(value: float) -> float:
        return value * Convert.L_S_M2_TO_CFM_FT2

    @staticmethod
    def cfm_ft2_to_l_s_m2(value: float) -> float:
        return value * Convert.CFM_FT2_TO_L_S_M2

    @staticmethod
    def gpm_to_cubic_meters_per_second(value: float) -> float:
        return value * Convert.GPM_TO_CUBIC_METERS_PER_SECOND

    @staticmethod
    def cubic_meters_per_second_to_gpm(value: float) -> float:
        return value * Convert.CUBIC_METERS_PER_SECOND_TO_GPM

    @staticmethod
    def gpm_to_l_per_second(value: float) -> float:
        return value * Convert.GPM_TO_L_PER_SECOND

    @staticmethod
    def l_per_second_to_gpm(value: float) -> float:
        return value * Convert.L_PER_SECOND_TO_GPM

    @staticmethod
    def w_s_m3_to_w_per_l_s(value: float) -> float:
        """Power per water flow: W-s/m³ (W per m³/s) -> W per L/s."""
        return value * Convert.W_S_M3_TO_W_PER_L_S

    @staticmethod
    def w_per_l_s_to_w_s_m3(value: float) -> float:
        """Power per water flow: W per L/s -> W-s/m³ (W per m³/s)."""
        return value * Convert.W_PER_L_S_TO_W_S_M3

    @staticmethod
    def w_s_m3_to_w_per_gpm(value: float) -> float:
        """Power per water flow: W-s/m³ (W per m³/s) -> W per US GPM."""
        return value * Convert.W_S_M3_TO_W_PER_GPM

    @staticmethod
    def w_per_gpm_to_w_s_m3(value: float) -> float:
        """Power per water flow: W per US GPM -> W-s/m³ (W per m³/s)."""
        return value * Convert.W_PER_GPM_TO_W_S_M3

    @staticmethod
    def pa_75_to_5(value: float) -> float:
        """Scale a 75 Pa infiltration rate down to 5 Pa via the n=0.6 exponent."""
        return value * Convert.PA_FACTOR_75_TO_5

    @staticmethod
    def m2_to_ft2(value: float) -> float:
        return value * Convert.M2_TO_FT2

    @staticmethod
    def ft2_to_m2(value: float) -> float:
        return value * Convert.FT2_TO_M2

    @staticmethod
    def m_to_ft(value: float) -> float:
        return value * Convert.M_TO_FT

    @staticmethod
    def ft_to_m(value: float) -> float:
        return value * Convert.FT_TO_M

    @staticmethod
    def c_to_f(value: float) -> float:
        return value * 9 / 5 + 32

    @staticmethod
    def f_to_c(value: float) -> float:
        return (value - 32) * 5 / 9

    @staticmethod
    def delta_f_to_delta_c(value: float) -> float:
        return value * Convert.DELTA_F_TO_DELTA_C

    @staticmethod
    def delta_c_to_delta_f(value: float) -> float:
        return value * Convert.DELTA_C_TO_DELTA_F

    @staticmethod
    def w_to_btu_per_hour(value: float) -> float:
        return value * Convert.W_TO_BTU_PER_HOUR

    @staticmethod
    def btu_per_hour_to_w(value: float) -> float:
        return value * Convert.BTU_PER_HOUR_TO_W

    @staticmethod
    def mbh_to_w(value: float) -> float:
        return value * Convert.MBH_TO_W

    @staticmethod
    def w_to_mbh(value: float) -> float:
        return value * Convert.W_TO_MBH

    @staticmethod
    def mbh_to_kw(mbh: float) -> float:
        return mbh * Convert.MBH_TO_KW

    @staticmethod
    def ton_to_w(value: float) -> float:
        return value * Convert.TON_TO_W

    @staticmethod
    def w_to_ton(value: float) -> float:
        return value * Convert.W_TO_TON

    @staticmethod
    def kw_to_w(value: float) -> float:
        return value * Convert.KW_TO_W

    @staticmethod
    def w_to_kw(value: float) -> float:
        return value * Convert.W_TO_KW

    @staticmethod
    def hp_to_w(value: float) -> float:
        return value * Convert.HP_TO_W

    @staticmethod
    def w_to_hp(value: float) -> float:
        return value * Convert.W_TO_HP

    @staticmethod
    def in_h2o_to_pa(value: float) -> float:
        return value * Convert.IN_H2O_TO_PA

    @staticmethod
    def pa_to_in_h2o(value: float) -> float:
        return value * Convert.PA_TO_IN_H2O

    @staticmethod
    def psi_to_pa(value: float) -> float:
        return value * Convert.PSI_TO_PA

    @staticmethod
    def pa_to_psi(value: float) -> float:
        return value * Convert.PA_TO_PSI

    @staticmethod
    def lb_per_hr_to_kg_per_s(value: float) -> float:
        return value * Convert.LB_PER_HR_TO_KG_PER_S

    @staticmethod
    def kg_per_s_to_lb_per_hr(value: float) -> float:
        return value * Convert.KG_PER_S_TO_LB_PER_HR

    @staticmethod
    def eer_to_cop(value: float) -> float:
        return value * Convert.EER_TO_COP

    @staticmethod
    def cop_to_eer(value: float) -> float:
        return value * Convert.COP_TO_EER

    @staticmethod
    def ieer_to_cop(value: float) -> float:
        return value * Convert.IEER_TO_COP

    @staticmethod
    def cop_to_ieer(value: float) -> float:
        return value * Convert.COP_TO_IEER

    @staticmethod
    def j_to_gj(value: float) -> float:
        return value * Convert.J_TO_GJ

    @staticmethod
    def gj_to_j(value: float) -> float:
        return value * Convert.GJ_TO_J

    @staticmethod
    def mj_to_gj(value: float) -> float:
        return value * Convert.MJ_TO_GJ

    @staticmethod
    def gj_to_mj(value: float) -> float:
        return value * Convert.GJ_TO_MJ

    @staticmethod
    def wh_to_gj(value: float) -> float:
        return value * Convert.WH_TO_GJ

    @staticmethod
    def gj_to_wh(value: float) -> float:
        return value * Convert.GJ_TO_WH

    @staticmethod
    def kwh_to_gj(value: float) -> float:
        return value * Convert.KWH_TO_GJ

    @staticmethod
    def gj_to_kwh(value: float) -> float:
        return value * Convert.GJ_TO_KWH

    @staticmethod
    def mwh_to_gj(value: float) -> float:
        return value * Convert.MWH_TO_GJ

    @staticmethod
    def gj_to_mwh(value: float) -> float:
        return value * Convert.GJ_TO_MWH

    @staticmethod
    def kw_to_gj(value: float) -> float:
        """Energy in kWh (loosely "kW" over the interval) -> GJ."""
        return value * Convert.KW_TO_GJ

    @staticmethod
    def gj_to_kw(value: float) -> float:
        """GJ -> energy in kWh (loosely "kW" over the interval)."""
        return value * Convert.GJ_TO_KW

    @staticmethod
    def btu_to_gj(value: float) -> float:
        return value * Convert.BTU_TO_GJ

    @staticmethod
    def gj_to_btu(value: float) -> float:
        return value * Convert.GJ_TO_BTU

    @staticmethod
    def kbtu_to_gj(value: float) -> float:
        return value * Convert.KBTU_TO_GJ

    @staticmethod
    def gj_to_kbtu(value: float) -> float:
        return value * Convert.GJ_TO_KBTU

    @staticmethod
    def therm_to_gj(value: float) -> float:
        return value * Convert.THERM_TO_GJ

    @staticmethod
    def gj_to_therm(value: float) -> float:
        return value * Convert.GJ_TO_THERM

    @staticmethod
    def ton_hours_to_gj(value: float) -> float:
        return value * Convert.TON_HOURS_TO_GJ

    @staticmethod
    def gj_to_ton_hours(value: float) -> float:
        return value * Convert.GJ_TO_TON_HOURS


class Area(float):
    """A floor area stored in square meters with imperial accessors.

    Behaves as its m² float value everywhere a number is expected, while also
    exposing ``.m2`` and ``.ft2`` for explicit, unit-tagged reads.
    """

    __slots__ = ()

    @property
    def m2(self) -> float:
        """Area in square meters."""
        return float(self)

    @property
    def ft2(self) -> float:
        """Area in square feet."""
        return Convert.m2_to_ft2(float(self))
