from datetime import date, datetime, timezone

from scripts.nyc_metar_threshold_probe import no_asset_id, routine_temperature_f


DAY = date(2026, 12, 10)


def test_routine_metar_uses_t_remark_and_new_york_day():
    line = "METAR KLGA 100651Z 04005KT 10SM 07/00 A3005 RMK AO2 T00670000"
    assert routine_temperature_f(line, DAY) == (datetime(2026, 12, 10, 6, 51,
                                                        tzinfo=timezone.utc), 44)
    assert routine_temperature_f(line.replace("METAR KLGA", "METAR COR KLGA"), DAY)[1] == 44
    assert routine_temperature_f(line.replace("METAR ", "SPECI "), DAY) is None
    assert routine_temperature_f(line.replace("100651Z", "090651Z"), DAY) is None


def test_metar_body_fallback_and_half_rounding():
    assert routine_temperature_f("KLGA 101651Z 01005KT 10SM M01/M02 A3000", DAY)[1] == 30
    # -22.5 C -> -8.5 F, rounded upward to -8, per current contract rule.
    assert routine_temperature_f("KLGA 101651Z 01005KT 10SM M22/M25 A3000 RMK T12251000", DAY)[1] == -8
    assert no_asset_id({"version": "v2", "positionIds": ["yes", "no"]}) == "no"
