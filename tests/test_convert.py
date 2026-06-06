from osmosis import Convert


def test_flow_conversion_constants_and_helpers():
    assert Convert.M3_PER_SECOND_TO_CFM == 2118.88
    assert Convert.m3_per_second_to_cfm(1) == 2118.88
    assert round(Convert.cfm_to_m3_per_second(2118.88), 6) == 1


def test_temperature_conversion_helpers():
    assert Convert.c_to_f(0) == 32
    assert Convert.f_to_c(32) == 0


def test_power_per_flow_conversion_helpers():
    assert round(Convert.w_per_m3_per_second_to_w_per_cfm(2118.88), 6) == 1
    assert Convert.w_per_cfm_to_w_per_m3_per_second(1) == 2118.88


def test_capacity_conversion_helpers():
    # 184.59 MBh gross total capacity -> ~54.1 kW
    assert round(Convert.mbh_to_w(184.59), 0) == 54098
    assert round(Convert.w_to_mbh(Convert.mbh_to_w(184.59)), 2) == 184.59
    # 1 ton of refrigeration = 12,000 Btu/h ~ 3516.85 W
    assert round(Convert.ton_to_w(1), 2) == 3516.85
    assert round(Convert.btu_per_hour_to_w(12000), 2) == 3516.85


def test_power_conversion_helpers():
    # Supply motor rated at 2.9 hp -> ~2162.5 W
    assert round(Convert.hp_to_w(2.9), 2) == 2162.53
    assert round(Convert.w_to_hp(Convert.hp_to_w(2.9)), 4) == 2.9
    # System power reported in kW on the cutsheet
    assert Convert.kw_to_w(17.28) == 17280
    assert Convert.w_to_kw(17280) == 17.28


def test_static_pressure_conversion_helpers():
    # 0.6 in H2O design ESP -> ~149.3 Pa fan pressure rise
    assert round(Convert.in_h2o_to_pa(0.6), 2) == 149.30
    assert round(Convert.pa_to_in_h2o(Convert.in_h2o_to_pa(0.6)), 4) == 0.6


def test_efficiency_conversion_helpers():
    # EER / IEER on the cutsheet -> dimensionless cooling COP for E+
    assert round(Convert.eer_to_cop(10.60), 3) == 3.107
    assert round(Convert.ieer_to_cop(13.50), 3) == 3.956
    assert round(Convert.cop_to_eer(Convert.eer_to_cop(10.60)), 2) == 10.60
    assert round(Convert.cop_to_ieer(Convert.ieer_to_cop(13.50)), 2) == 13.50
