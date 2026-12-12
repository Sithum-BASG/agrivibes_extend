from datetime import date

import pytest

from agrivibe.agents.orchestrator.memory import (
    facts_namespace,
    merge_facts,
    normalise_variety,
    parse_sowing_date,
    threads_namespace,
)

TODAY = date(2026, 12, 16)
M, KW = "SL-PADDY-MINNERIYA", "SL-PADDY-KALA-WEWA"
THREE = {"field_id": M, "variety": "Bg 300", "sowing_date": "2026-10-10"}


def test_namespaces():
    assert facts_namespace("farmer-1") == ("farmers", "farmer-1")
    assert threads_namespace("farmer-1") == ("farmers", "farmer-1", "threads")


@pytest.mark.parametrize("raw", ["BG 300", "bg300", "BG-300", "Bg300", " bg 300 "])
def test_variety_forms_normalise(raw):
    assert normalise_variety(raw) == "Bg 300"


def test_non_bg_variety_kept():
    assert normalise_variety("Suduru Samba") == "Suduru Samba"


@pytest.mark.parametrize(
    "raw,expected",
    [("2026-10-10", date(2026, 10, 10)), ("10-10", date(2026, 10, 10)), ("12-20", date(2025, 12, 20))],
)
def test_sowing_date(raw, expected):
    assert parse_sowing_date(raw, TODAY) == expected


@pytest.mark.parametrize("raw", ["2027-01-05", "02-31", "tenth of October"])
def test_bad_sowing_date_rejected(raw):
    with pytest.raises(ValueError, match="future|not a valid date"):
        parse_sowing_date(raw, TODAY)


def test_first_save_lists_three_changes():
    facts, changes = merge_facts(None, THREE)
    assert facts == THREE
    assert changes == [
        "field_id: set to SL-PADDY-MINNERIYA",
        "variety: set to Bg 300",
        "sowing_date: set to 2026-10-10",
    ]


def test_field_change_clears_crop_details():
    facts, changes = merge_facts(THREE, {"field_id": KW})
    assert facts == {"field_id": KW}
    assert changes == [
        f"field_id: {M} → {KW}",
        "variety: cleared (field changed)",
        "sowing_date: cleared (field changed)",
    ]


def test_same_values_no_changes():
    assert merge_facts(THREE, {"field_id": M})[1] == []


def test_date_correction():
    assert merge_facts(THREE, {"sowing_date": "2026-10-12"})[1] == ["sowing_date: 2026-10-10 → 2026-10-12"]


def test_leap_day_without_year_takes_the_last_leap_year():
    assert parse_sowing_date("02-29", TODAY) == date(2024, 2, 29)


def test_today_is_a_valid_sowing_date():
    assert parse_sowing_date("12-16", TODAY) == TODAY
    assert parse_sowing_date("2026-12-16", TODAY) == TODAY


def test_field_change_keeps_crop_details_given_with_it():
    facts, changes = merge_facts(THREE, {"field_id": KW, "variety": "Bg 300", "sowing_date": "2026-11-01"})
    assert facts == {"field_id": KW, "variety": "Bg 300", "sowing_date": "2026-11-01"}
    assert changes == [f"field_id: {M} → {KW}", "sowing_date: 2026-10-10 → 2026-11-01"]
