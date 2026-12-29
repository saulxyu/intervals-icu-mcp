import json

import httpx
import pytest
from conftest import call_tool, use_mock_transport

import server

SETTINGS_PATH = "/api/v1/athlete/0/sport-settings/Run"


def find_calls(calls, method, path_part=None):
    return [
        c for c in calls if c[0] == method and (path_part is None or path_part in c[1])
    ]


def make_http_error(status, text="error", headers=None):
    request = httpx.Request("GET", "https://intervals.icu/x")
    response = httpx.Response(status, text=text, headers=headers, request=request)
    return httpx.HTTPStatusError(f"HTTP {status}", request=request, response=response)


def run_settings(**overrides):
    s = {
        "id": "run-settings",
        "lthr": 170,
        "max_hr": 190,
        "hr_zones": [144, 163, 172, 185, 190],
        "threshold_pace": 3.0,
        "pace_units": "MINS_KM",
        "pace_zones": [69.9, 84.1, 92.0, 102.0, 112.0, 999.0],
        "pace_zone_names": ["Z1", "Z2", "Z3", "Z4", "Z5", "Z6"],
        "sft_type": "PACE",
        "charts": {"x": 1},
    }
    s.update(overrides)
    return s


def streams_payload(n=60):
    return [
        {"type": "time", "data": list(range(n))},
        {"type": "heartrate", "data": [float(i) for i in range(n)]},
        {"type": "velocity_smooth", "data": [2.5] * n},
    ]


# ── Activities ────────────────────────────────────────────────────────────────


def test_list_activities_builds_request(fake_icu):
    calls, state = fake_icu
    state["get"]["*"] = []
    result = call_tool(
        "list_activities",
        "2026-12-01",
        "2026-12-31",
        athlete_id="i0",
        fields=["id", "name"],
        limit=5,
    )
    assert result == []
    call = find_calls(calls, "GET", "/api/v1/athlete/0/activities")[0]
    assert call[2]["params"] == {
        "oldest": "2026-12-01",
        "newest": "2026-12-31",
        "fields": "id,name",
        "limit": 5,
        "route_id": None,
    }


def test_streams_downsamples_into_time_buckets(fake_icu):
    calls, state = fake_icu
    state["get"]["/api/v1/activity/a1/streams"] = streams_payload()
    result = call_tool(
        "get_activity_streams",
        "a1",
        ["heartrate", "velocity_smooth", "time"],
        resample_secs=10,
    )
    assert result["original_samples"] == 60
    assert result["points"] == 6
    assert result["index"] == [0, 10, 20, 30, 40, 50]
    assert result["heartrate"] == [4.5, 14.5, 24.5, 34.5, 44.5, 54.5]
    assert result["time"] == [
        0,
        10,
        20,
        30,
        40,
        50,
    ]  # cumulative: first sample per bucket
    assert result["velocity_smooth"] == [2.5] * 6
    assert result["velocity_smooth_min_km"] == ["6:40"] * 6
    call = find_calls(calls, "GET", "/streams")[0]
    assert call[2]["params"]["types"] == "heartrate,velocity_smooth,time"


def test_streams_reports_missing_and_dedupes_types(fake_icu):
    calls, state = fake_icu
    state["get"]["/api/v1/activity/a1/streams"] = streams_payload()
    result = call_tool(
        "get_activity_streams", "a1", ["heartrate", "altitude", "heartrate"]
    )
    assert result["missing_streams"] == ["altitude"]
    call = find_calls(calls, "GET", "/streams")[0]
    assert call[2]["params"]["types"] == "heartrate,altitude,time"


def test_streams_rejects_empty_range(fake_icu):
    calls, state = fake_icu
    state["get"]["/api/v1/activity/a1/streams"] = streams_payload()
    with pytest.raises(ValueError, match="Empty range"):
        call_tool(
            "get_activity_streams", "a1", ["heartrate"], start_index=5, end_index=5
        )


def test_streams_slice_uses_raw_indices(fake_icu):
    calls, state = fake_icu
    state["get"]["/api/v1/activity/a1/streams"] = streams_payload()
    result = call_tool(
        "get_activity_streams",
        "a1",
        ["heartrate"],
        start_index=10,
        end_index=20,
        resample_secs=10,
    )
    assert result["index"] == [10]
    assert result["range_samples"] == 10
    assert result["heartrate"] == [14.5]


def test_streams_grows_buckets_beyond_max_points(fake_icu):
    calls, state = fake_icu
    state["get"]["/api/v1/activity/a1/streams"] = streams_payload(5000)
    result = call_tool("get_activity_streams", "a1", ["heartrate"], resample_secs=1)
    assert result["resample_secs"] == 4  # 1 -> 2 -> 4 until <= 2000 points
    assert result["points"] == 1250


def test_interval_stats_adds_pace_and_passes_indices(fake_icu):
    calls, state = fake_icu
    state["get"]["*"] = {"average_speed": 2.5, "average_heartrate": 150}
    result = call_tool("get_interval_stats", "a1", 10, 20)
    assert result["average_speed"] == 2.5
    assert result["average_speed_min_km"] == "6:40"
    call = find_calls(calls, "GET", "/api/v1/activity/a1/interval-stats")[0]
    assert call[2]["params"] == {"start_index": 10, "end_index": 20}


def test_find_best_efforts_requires_exactly_one_length(fake_icu):
    with pytest.raises(ValueError, match="exactly one of"):
        call_tool("find_best_efforts", "a1", "velocity_smooth")
    with pytest.raises(ValueError, match="exactly one of"):
        call_tool(
            "find_best_efforts", "a1", "velocity_smooth", distance=1000, duration=60
        )


def test_find_best_efforts_annotates_speed_averages(fake_icu):
    calls, state = fake_icu
    state["get"]["*"] = {
        "efforts": [{"start_index": 0, "end_index": 100, "average": 2.5}]
    }
    result = call_tool("find_best_efforts", "a1", "velocity_smooth", distance=1000)
    assert result["efforts"][0]["average_min_km"] == "6:40"
    call = find_calls(calls, "GET", "best-efforts")[0]
    assert call[2]["params"]["stream"] == "velocity_smooth"
    assert call[2]["params"]["distance"] == 1000


def test_find_best_efforts_leaves_non_speed_streams_alone(fake_icu):
    calls, state = fake_icu
    state["get"]["*"] = {"efforts": [{"average": 150}]}
    result = call_tool("find_best_efforts", "a1", "heartrate", duration=600)
    assert "average_min_km" not in result["efforts"][0]


def test_activity_pace_curve_adds_min_km(fake_icu):
    calls, state = fake_icu
    state["get"]["*"] = {"distance": [1000, 2000], "values": [295, 610]}
    result = call_tool("get_activity_pace_curve", "a1", gap=True)
    assert result["pace_min_km"] == ["4:55", "5:05"]
    call = find_calls(calls, "GET", "pace-curve")[0]
    assert call[2]["params"] == {"gap": True}


def test_athlete_pace_curves_summarizes_cs_model(fake_icu):
    calls, state = fake_icu
    state["get"]["*"] = {
        "list": [
            {
                "id": "c1",
                "label": "90d",
                "start_date_local": "2026-09-01",
                "end_date_local": "2026-11-30",
                "distance": [400, 800, 1600],
                "paceModels": [
                    {
                        "type": "CS",
                        "criticalSpeed": 3.0,
                        "dPrime": 12000,
                        "r2": 0.98,
                        "inputPointIndexes": [0, 1, 2],
                    }
                ],
            }
        ]
    }
    result = call_tool("get_athlete_pace_curves", athlete_id="i0")
    model = result["pace_models"][0]
    assert model["curve"] == "c1"
    assert model["critical_speed_mps"] == 3.0
    assert model["critical_speed_min_km"] == "5:33"
    assert model["d_prime_m"] == 12000
    assert model["r2"] == 0.98
    assert model["input_distances_m"] == [400, 800, 1600]
    assert model["period"] == ["2026-09-01", "2026-11-30"]
    # distance was only fetched to label the fit points, then dropped
    assert "distance" not in result["list"][0]
    call = find_calls(calls, "GET", "pace-curves")[0]
    assert "list.paceModels" in call[2]["params"]["fields"]


def test_athlete_pace_curves_notes_missing_model(fake_icu):
    calls, state = fake_icu
    state["get"]["*"] = {"list": [{"id": "c1", "paceModels": []}]}
    result = call_tool("get_athlete_pace_curves", athlete_id="i0")
    assert result["pace_models"] == []
    assert "note" in result


def test_athlete_pace_curves_include_curves_adds_pace_array(fake_icu):
    calls, state = fake_icu
    state["get"]["*"] = {
        "list": [{"id": "c1", "distance": [1000], "values": [295], "paceModels": []}]
    }
    result = call_tool("get_athlete_pace_curves", include_curves=True, athlete_id="i0")
    assert result["list"][0]["pace_min_km"] == ["4:55"]
    assert result["list"][0]["distance"] == [1000]


# ── Interval search ───────────────────────────────────────────────────────────


def test_search_intervals_validates_and_normalizes_type(fake_icu):
    calls, state = fake_icu
    with pytest.raises(ValueError, match="type must be"):
        call_tool("search_intervals", 300, 1200, 95, 105, type="SWIM", athlete_id="i0")
    state["get"]["*"] = []
    result = call_tool(
        "search_intervals", 300, 1200, 95, 105, type="hr", athlete_id="i0"
    )
    assert result["type"] == "HR"
    assert "note" not in result  # the HR hint only applies to PACE/AUTO
    call = find_calls(calls, "GET", "interval-search")[-1]
    assert call[2]["params"]["type"] == "HR"


def test_search_intervals_suggests_hr_when_pace_is_empty(fake_icu):
    calls, state = fake_icu
    state["get"]["*"] = []
    result = call_tool(
        "search_intervals", 300, 1200, 95, 105, type="PACE", athlete_id="i0"
    )
    assert result["count"] == 0
    assert "HR" in result["note"]


def test_search_intervals_filters_work_and_annotates_paces(fake_icu):
    calls, state = fake_icu
    state["get"]["/api/v1/athlete/0/activities/interval-search"] = [
        {
            "id": "a1",
            "name": "Reps",
            "average_speed": 2.5,
            "secret": "x",
            "distance": None,
        }
    ]
    state["get"]["/api/v1/activity/a1/intervals"] = {
        "icu_intervals": [
            {"id": "w1", "type": "WORK", "label": "rep", "average_speed": 3.0},
            {"id": "r1", "type": "RECOVERY", "average_speed": 1.5},
        ]
    }
    result = call_tool(
        "search_intervals", 300, 1200, 95, 105, include_intervals=True, athlete_id="i0"
    )
    act = result["activities"][0]
    assert act["average_speed_min_km"] == "6:40"
    assert "secret" not in act
    assert "distance" not in act
    assert act["work_intervals"] == [
        {
            "id": "w1",
            "type": "WORK",
            "label": "rep",
            "average_speed": 3.0,
            "average_speed_min_km": "5:33",
        }
    ]
    call = find_calls(calls, "GET", "/api/v1/activity/a1/intervals")[0]
    assert call[2]["params"]["fields"].startswith("icu_intervals.id")


def test_search_intervals_one_failure_does_not_sink_the_rest(fake_icu):
    calls, state = fake_icu
    state["get"]["/api/v1/athlete/0/activities/interval-search"] = [
        {"id": "a1"},
        {"id": "a2"},
    ]
    state["get"]["/api/v1/activity/a1/intervals"] = {
        "icu_intervals": [{"id": "w1", "type": "WORK"}]
    }
    state["get"]["/api/v1/activity/a2/intervals"] = make_http_error(404, "not found")
    result = call_tool(
        "search_intervals", 300, 1200, 95, 105, include_intervals=True, athlete_id="i0"
    )
    by_id = {a["id"]: a for a in result["activities"]}
    assert by_id["a1"]["work_intervals"] == [{"id": "w1", "type": "WORK"}]
    assert by_id["a2"]["intervals_error"] == "404: not found"
    assert "work_intervals" not in by_id["a2"]


def test_search_intervals_retries_transient_500(fake_icu, monkeypatch):
    calls, state = fake_icu
    state["get"]["/api/v1/athlete/0/activities/interval-search"] = [{"id": "a1"}]
    attempts = {"n": 0}

    def flaky(path, kwargs):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise make_http_error(500, "server error")
        return {"icu_intervals": [{"id": "w1", "type": "WORK"}]}

    state["get"]["/api/v1/activity/a1/intervals"] = flaky
    sleeps = []
    monkeypatch.setattr(server.time, "sleep", lambda s: sleeps.append(s))
    result = call_tool(
        "search_intervals", 300, 1200, 95, 105, include_intervals=True, athlete_id="i0"
    )
    assert result["activities"][0]["work_intervals"] == [{"id": "w1", "type": "WORK"}]
    assert attempts["n"] == 2
    assert sleeps == [1]


def test_search_intervals_honours_retry_after_on_429(fake_icu, monkeypatch):
    calls, state = fake_icu
    state["get"]["/api/v1/athlete/0/activities/interval-search"] = [{"id": "a1"}]
    attempts = {"n": 0}

    def flaky(path, kwargs):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise make_http_error(429, "slow down", headers={"Retry-After": "3"})
        return {"icu_intervals": []}

    state["get"]["/api/v1/activity/a1/intervals"] = flaky
    sleeps = []
    monkeypatch.setattr(server.time, "sleep", lambda s: sleeps.append(s))
    result = call_tool(
        "search_intervals", 300, 1200, 95, 105, include_intervals=True, athlete_id="i0"
    )
    assert sleeps == [3.0]
    assert "intervals_error" not in result["activities"][0]


def test_search_intervals_gives_up_after_final_attempt(fake_icu, monkeypatch):
    calls, state = fake_icu
    state["get"]["/api/v1/athlete/0/activities/interval-search"] = [{"id": "a1"}]
    state["get"]["/api/v1/activity/a1/intervals"] = make_http_error(500, "server error")
    sleeps = []
    monkeypatch.setattr(server.time, "sleep", lambda s: sleeps.append(s))
    result = call_tool(
        "search_intervals", 300, 1200, 95, 105, include_intervals=True, athlete_id="i0"
    )
    act = result["activities"][0]
    assert act["intervals_error"] == "500: server error"
    assert len(find_calls(calls, "GET", "/api/v1/activity/a1/intervals")) == 3
    assert sleeps == [1, 2]


# ── Wellness ──────────────────────────────────────────────────────────────────


def test_update_wellness_bulk_validates_records(fake_icu):
    with pytest.raises(ValueError, match="records is empty"):
        call_tool("update_wellness_bulk", [], athlete_id="i0")
    with pytest.raises(ValueError, match="Each record needs id = date"):
        call_tool("update_wellness_bulk", [{"id": "01-12-2026"}], athlete_id="i0")


def test_update_wellness_bulk_reports_null_fields_as_unchanged(fake_icu):
    calls, state = fake_icu
    records = [
        {"id": "2026-12-01", "soreness": 2, "comments": None},
        {"id": "2026-12-02", "fatigue": 3},
    ]
    result = call_tool("update_wellness_bulk", records, athlete_id="i0")
    put = find_calls(calls, "PUT", "wellness-bulk")[0]
    assert put[1] == "/api/v1/athlete/0/wellness-bulk"
    assert put[2]["json"] == records
    assert result["status"] == "updated"
    assert result["days"] == ["2026-12-01", "2026-12-02"]
    assert result["unchanged_null_fields"] == {"2026-12-01": ["comments"]}
    assert "warning" in result


def test_update_wellness_bulk_without_nulls_has_no_warning(fake_icu):
    calls, state = fake_icu
    result = call_tool(
        "update_wellness_bulk", [{"id": "2026-12-01", "soreness": 2}], athlete_id="i0"
    )
    assert "unchanged_null_fields" not in result
    assert "warning" not in result


# ── Sport settings ────────────────────────────────────────────────────────────


def test_get_sport_settings_filters_and_adds_pace_views(fake_icu):
    calls, state = fake_icu
    state["get"][SETTINGS_PATH] = run_settings(
        pace_zones=[50.0, 999.0], pace_zone_names=["Easy", "Hard"]
    )
    result = call_tool("get_sport_settings", "Run", athlete_id="i0")
    assert "charts" not in result
    assert set(server._SPORT_SUMMARY_FIELDS) <= set(result)
    assert result["threshold_pace_min_km"] == "5:33"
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


def test_get_sport_settings_full_keeps_every_field(fake_icu):
    calls, state = fake_icu
    state["get"][SETTINGS_PATH] = run_settings()
    result = call_tool("get_sport_settings", "Run", full=True, athlete_id="i0")
    assert result["charts"] == {"x": 1}


def test_get_sport_settings_skips_min_km_for_non_run_units(fake_icu):
    calls, state = fake_icu
    state["get"][SETTINGS_PATH] = run_settings(pace_units="SECS_100M")
    result = call_tool("get_sport_settings", "Run", athlete_id="i0")
    assert "threshold_pace_min_km" not in result
    assert "pace_zones_min_km" not in result


def test_update_sport_settings_requires_a_field(fake_icu):
    with pytest.raises(ValueError, match="Nothing to update"):
        call_tool("update_sport_settings", athlete_id="i0")


def test_update_sport_settings_rejects_hr_zones_with_recalc(fake_icu):
    with pytest.raises(ValueError, match="either hr_zones"):
        call_tool(
            "update_sport_settings",
            hr_zones=[140, 150, 160],
            recalc_hr_zones=True,
            athlete_id="i0",
        )


def test_update_sport_settings_rejects_bad_sft_type(fake_icu):
    with pytest.raises(ValueError, match="sft_type must be"):
        call_tool("update_sport_settings", sft_type="bogus", athlete_id="i0")


def test_update_sport_settings_rejects_zone_count_mismatch(fake_icu):
    calls, state = fake_icu
    state["get"][SETTINGS_PATH] = run_settings()
    with pytest.raises(ValueError, match="has 4 zones but Run has 5"):
        call_tool(
            "update_sport_settings", hr_zones=[140, 150, 160, 180], athlete_id="i0"
        )


def test_update_sport_settings_rejects_pace_for_non_run_units(fake_icu):
    calls, state = fake_icu
    state["get"][SETTINGS_PATH] = run_settings(pace_units="SECS_100M")
    with pytest.raises(ValueError, match="pace_units"):
        call_tool("update_sport_settings", threshold_pace="4:55", athlete_id="i0")


def test_update_sport_settings_unchanged_makes_no_write(fake_icu):
    calls, state = fake_icu
    state["get"][SETTINGS_PATH] = run_settings()
    result = call_tool("update_sport_settings", lthr=170, athlete_id="i0")
    assert result["status"] == "unchanged"
    assert result["current"] == {"lthr": 170}
    assert find_calls(calls, "PUT") == []


def test_update_sport_settings_normalizes_sft_type(fake_icu):
    calls, state = fake_icu
    state["get"][SETTINGS_PATH] = run_settings()
    result = call_tool("update_sport_settings", sft_type="pace", athlete_id="i0")
    assert result["status"] == "unchanged"


def test_update_sport_settings_sends_only_changes(fake_icu):
    calls, state = fake_icu
    state["get"][SETTINGS_PATH] = run_settings()
    state["put"][SETTINGS_PATH] = run_settings(lthr=175)
    result = call_tool("update_sport_settings", lthr=175, max_hr=190, athlete_id="i0")
    put = find_calls(calls, "PUT")[0]
    assert put[2]["json"] == {"lthr": 175}
    assert put[2]["params"] == {"recalcHrZones": False}
    assert result["status"] == "updated"
    assert result["changes"]["lthr"] == {"before": 170, "after": 175}
    assert result["settings"]["threshold_pace_min_km"] == "5:33"
    assert "warning" not in result


def test_update_sport_settings_converts_pace_input_to_mps(fake_icu):
    calls, state = fake_icu
    new_mps = 1000 / 295
    state["get"][SETTINGS_PATH] = run_settings()
    state["put"][SETTINGS_PATH] = run_settings(threshold_pace=new_mps)
    result = call_tool("update_sport_settings", threshold_pace="4:55", athlete_id="i0")
    put = find_calls(calls, "PUT")[0]
    assert put[2]["json"]["threshold_pace"] == pytest.approx(new_mps)
    change = result["changes"]["threshold_pace"]
    assert change["before"] == {"mps": 3.0, "min_km": "5:33"}
    assert change["after"]["min_km"] == "4:55"
    assert change["after"]["mps"] == pytest.approx(new_mps)


def test_update_sport_settings_recalc_resends_unchanged_values(fake_icu):
    calls, state = fake_icu
    state["get"][SETTINGS_PATH] = run_settings()
    state["put"][SETTINGS_PATH] = run_settings()
    result = call_tool(
        "update_sport_settings", lthr=170, recalc_hr_zones=True, athlete_id="i0"
    )
    put = find_calls(calls, "PUT")[0]
    assert put[2]["json"] == {"lthr": 170}
    assert put[2]["params"] == {"recalcHrZones": True}
    recalc = result["changes"]["hr_zones (recalculated)"]
    assert recalc["before"] == [144, 163, 172, 185, 190]
    assert "warning" not in result  # top zone still equals max_hr


def test_update_sport_settings_reads_back_empty_put_and_warns_on_max_hr(fake_icu):
    calls, state = fake_icu
    seq = iter([run_settings(), run_settings(max_hr=185)])  # hr_zones still end at 190
    state["get"][SETTINGS_PATH] = lambda path, kwargs: next(seq)
    state["put"][SETTINGS_PATH] = {"status": "ok", "code": 200}  # empty body -> no "id"
    result = call_tool("update_sport_settings", max_hr=185, athlete_id="i0")
    assert len(find_calls(calls, "GET", SETTINGS_PATH)) == 2  # initial read + read-back
    assert "max_hr is 185 but the top HR zone ends at 190" in result["warning"]


# ── Full stack through the real client ────────────────────────────────────────


def test_create_event_full_stack(monkeypatch):
    seen = {}

    def handler(request):
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["params"] = dict(request.url.params)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"id": "e1"})

    use_mock_transport(monkeypatch, handler)
    event = {"category": "WORKOUT", "start_date_local": "2026-12-30T07:00:00"}
    result = call_tool("create_event", event, upsert_on_uid=True, athlete_id="i0")
    assert result == {"id": "e1"}
    assert seen["method"] == "POST"
    assert seen["path"] == "/api/v1/athlete/0/events"
    assert seen["params"] == {"upsertOnUid": "true"}
    assert seen["body"] == event


def test_bulk_create_events_full_stack(monkeypatch):
    seen = {}

    def handler(request):
        seen["path"] = request.url.path
        seen["params"] = dict(request.url.params)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"created": 1})

    use_mock_transport(monkeypatch, handler)
    events = [{"category": "WORKOUT", "start_date_local": "2026-12-30T07:00:00"}]
    result = call_tool(
        "bulk_create_events",
        events,
        upsert=True,
        upsert_on_uid=True,
        update_plan_applied=True,
        athlete_id="i0",
    )
    assert result == {"created": 1}
    assert seen["path"] == "/api/v1/athlete/0/events/bulk"
    assert seen["params"] == {
        "upsert": "true",
        "upsertOnUid": "true",
        "updatePlanApplied": "true",
    }
    assert seen["body"] == events
