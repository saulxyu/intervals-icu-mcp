import httpx
import pytest

import icu_client
import server


@pytest.mark.parametrize("value", ["abc", "A1_b-2", "123", "i0"])
def test_path_id_accepts_safe_ids(value):
    assert server._path_id(value, "test") == value


@pytest.mark.parametrize("value", ["../x", "a/b", "a?b", "a#b", "a b", "", "a..b"])
def test_path_id_rejects_unsafe_ids(value):
    with pytest.raises(ValueError, match="must contain only"):
        server._path_id(value, "test")


def test_day_accepts_iso_date():
    assert server._day("2026-12-01") == "2026-12-01"


@pytest.mark.parametrize(
    "value", ["2026-13-01", "2026-02-30", "01-12-2026", "2026-12-01T10:00:00", ""]
)
def test_day_rejects_invalid_dates(value):
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        server._day(value)


def test_aid_maps_self_reference_to_zero():
    assert server._aid("i0") == "0"
    assert server._aid(" I0 ") == "0"
    assert server._aid("12345") == "12345"


def test_aid_still_validates_the_result():
    with pytest.raises(ValueError):
        server._aid("i0/..")


def test_csv_joins_and_handles_empty():
    assert server._csv(["a", "b"]) == "a,b"
    assert server._csv([1, 2]) == "1,2"
    assert server._csv(None) is None
    assert server._csv([]) is None


def test_mps_to_pace():
    assert server._mps_to_pace(2.5) == "6:40"
    assert server._mps_to_pace(3.0) == "5:33"
    assert server._mps_to_pace(None) is None
    assert server._mps_to_pace(0) is None
    assert server._mps_to_pace(-1) is None


def test_secs_per_km_to_pace_rounds_to_whole_seconds():
    assert server._secs_per_km_to_pace(295) == "4:55"
    assert server._secs_per_km_to_pace(294.6) == "4:55"
    assert server._secs_per_km_to_pace(59.6) == "1:00"
    assert server._secs_per_km_to_pace(0) is None
    assert server._secs_per_km_to_pace(None) is None


def test_pace_to_mps_parses_min_km():
    assert server._pace_to_mps("4:55") == pytest.approx(1000 / 295)
    assert server._pace_to_mps("4:55/km") == pytest.approx(1000 / 295)
    assert server._pace_to_mps(" 4:55/KM ") == pytest.approx(1000 / 295)


@pytest.mark.parametrize("pace", ["4:75", "0:30", "20:00", "abc", "4:55:00"])
def test_pace_to_mps_rejects_bad_input(pace):
    with pytest.raises(ValueError):
        server._pace_to_mps(pace)


def test_pace_round_trip():
    pace = server._mps_to_pace(3.3)
    assert pace is not None
    assert server._pace_to_mps(pace) == pytest.approx(3.3, rel=1e-2)


def test_add_paces_annotates_speed_fields_in_place():
    obj = {"average_speed": 2.5, "gap": 3.0, "name": "run", "average_heartrate": 150}
    result = server._add_paces(obj)
    assert result is obj
    assert obj["average_speed_min_km"] == "6:40"
    assert obj["gap_min_km"] == "5:33"
    assert obj["average_speed"] == 2.5
    assert "average_heartrate_min_km" not in obj
    assert "name_min_km" not in obj


def test_add_paces_ignores_bools_and_non_dicts():
    obj = {"average_speed": True}
    server._add_paces(obj)
    assert "average_speed_min_km" not in obj
    assert server._add_paces([1, 2]) == [1, 2]


def test_pick_keeps_only_listed_non_none_keys():
    assert server._pick({"a": 1, "b": None, "c": 3}, ("a", "b", "d")) == {"a": 1}


def test_same_compares_with_float_tolerance():
    assert server._same(1.0, 1.0 + 1e-7)
    assert not server._same(1.0, 1.001)
    assert server._same([1, 2.0], [1, 2.0 + 1e-7])
    assert not server._same([1, 2], [1, 3])
    assert not server._same([1], [1, 2])
    assert server._same("a", "a")
    assert not server._same("a", "b")


def test_check_zones_accepts_none_and_valid_lists():
    server._check_zones("hr_zones", None)
    server._check_zones("hr_zones", [100, 150, 190])
    server._check_zones("pace_zones", [50.0, 999.0])


@pytest.mark.parametrize("zones", [[], [150, 100], [100, "x"], [100, 100]])
def test_check_zones_rejects_bad_lists(zones):
    with pytest.raises(ValueError):
        server._check_zones("hr_zones", zones)


def test_check_zones_requires_open_ended_top_pace_zone():
    with pytest.raises(ValueError, match="999"):
        server._check_zones("pace_zones", [50.0, 90.0])


def test_sport_settings_path_accepts_type_or_numeric_id():
    assert (
        server._sport_settings_path("i0", "Run")
        == "/api/v1/athlete/0/sport-settings/Run"
    )
    assert (
        server._sport_settings_path("abc", "123")
        == "/api/v1/athlete/abc/sport-settings/123"
    )


@pytest.mark.parametrize("sport", ["Run/x", "", "run run", "Run!"])
def test_sport_settings_path_rejects_other_input(sport):
    with pytest.raises(ValueError, match="sport must be"):
        server._sport_settings_path("i0", sport)


def test_retry_after_prefers_header_capped_at_ten_seconds():
    assert (
        server._retry_after(httpx.Response(429, headers={"Retry-After": "5"}), 0) == 5.0
    )
    assert (
        server._retry_after(httpx.Response(429, headers={"Retry-After": "30"}), 0)
        == 10.0
    )


def test_retry_after_falls_back_to_backoff():
    assert server._retry_after(httpx.Response(429), 2) == 3.0
    assert (
        server._retry_after(httpx.Response(429, headers={"Retry-After": "abc"}), 1)
        == 2.0
    )
    assert (
        server._retry_after(httpx.Response(429, headers={"Retry-After": "-5"}), 0)
        == 0.0
    )


def test_round_uses_magnitude_based_precision():
    assert server._round(3.14159) == 3.142
    assert server._round(123.456) == 123.5
    assert server._round(3.14159, 2) == 3.14


def test_bucket_value_averages_numeric_samples_only():
    assert server._bucket_value([1, None, True, 3], 0, 4, cumulative=False) == 2.0
    assert server._bucket_value([None, None], 0, 2, cumulative=False) is None


def test_bucket_value_cumulative_takes_first_numeric():
    assert server._bucket_value([None, 5, 7], 0, 3, cumulative=True) == 5
    assert server._bucket_value([None], 0, 1, cumulative=True) is None


def test_curve_paces_adds_min_km_array():
    curve = {"distance": [1000, 2000], "values": [295, 610]}
    server._curve_paces(curve)
    assert curve["pace_min_km"] == ["4:55", "5:05"]


def test_curve_paces_skips_mismatched_lengths():
    curve = {"distance": [1000], "values": [295, 610]}
    server._curve_paces(curve)
    assert "pace_min_km" not in curve


def test_add_target_paces_walks_nested_workout_docs():
    obj = {
        "workout_doc": {
            "threshold_pace": 3.0,
            "steps": [{"_pace": {"value": 2.5, "start": 2.0, "end": 3.0}}],
        }
    }
    server._add_target_paces(obj)
    doc = obj["workout_doc"]
    assert doc["threshold_pace_min_km"] == "5:33"
    pace = doc["steps"][0]["_pace"]
    assert pace["value_min_km"] == "6:40"
    assert pace["start_min_km"] == "8:20"
    assert pace["end_min_km"] == "5:33"


def test_describe_sport_settings_adds_run_pace_views():
    s = {
        "pace_units": "MINS_KM",
        "threshold_pace": 3.0,
        "sft_threshold_pace": 2.8,
        "pace_zones": [50.0, 999.0],
        "pace_zone_names": ["Easy", "Hard"],
    }
    result = server._describe_sport_settings(s)
    assert result["threshold_pace_min_km"] == "5:33"
    assert result["sft_threshold_pace_min_km"] == "5:57"
    assert result["pace_zones_min_km"] == [
        {
            "zone": "Z1",
            "name": "Easy",
            "max_pct": 50.0,
            "slowest_min_km": None,
            "fastest_min_km": "11:07",
        },
        {
            "zone": "Z2",
            "name": "Hard",
            "max_pct": None,
            "slowest_min_km": "11:07",
            "fastest_min_km": None,
        },
    ]


def test_describe_sport_settings_leaves_other_units_alone():
    s = {"pace_units": "SECS_100M", "threshold_pace": 3.0, "pace_zones": [50.0]}
    result = server._describe_sport_settings(s)
    assert "threshold_pace_min_km" not in result
    assert "pace_zones_min_km" not in result


def test_describe_sport_settings_handles_missing_threshold():
    s = {"pace_units": "MINS_KM", "threshold_pace": None, "pace_zones": [50.0]}
    result = server._describe_sport_settings(s)
    assert result["threshold_pace_min_km"] is None
    assert "pace_zones_min_km" not in result


def test_pace_view():
    assert server._pace_view(3.0) == {"mps": 3.0, "min_km": "5:33"}
    assert server._pace_view(None) is None
    assert server._pace_view("fast") is None


def test_clean_drops_none_and_empty_string_only():
    assert icu_client._clean(None) is None
    assert icu_client._clean({"a": None, "b": "", "c": 0, "d": False, "e": "x"}) == {
        "c": 0,
        "d": False,
        "e": "x",
    }


def test_json_or_status_handles_empty_bodies():
    assert icu_client._json_or_status(httpx.Response(200, content=b"")) == {
        "status": "ok",
        "code": 200,
    }
    assert icu_client._json_or_status(httpx.Response(200, json={"a": 1})) == {"a": 1}
