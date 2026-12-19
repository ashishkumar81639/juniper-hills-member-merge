import pytest

from app.domain.matching import Decision, compare, resolve
from tests.factory import record


def compare_raw(a: dict, b: dict):
    return compare(record("A", **a).current.member, record("B", **b).current.member)[0]


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        ({}, {}, Decision.AUTO),
        ({}, {"first_name": "Bob"}, Decision.AUTO),  # nickname
        ({}, {"first_name": "Rob", "phone": "1 555 010 2000"}, Decision.AUTO),
        ({}, {"birth_year": 1951}, Decision.NONE),  # same name, another person
        ({}, {"sex": "F"}, Decision.NONE),
        ({}, {"last_name": "Other", "first_name": "Zelda"}, Decision.NONE),  # shared phone only
        ({}, {"phone": "555-010-9999"}, Decision.REVIEW),
        ({}, {"phone": None}, Decision.REVIEW),
        ({"phone": None}, {"phone": None}, Decision.REVIEW),  # two unknowns are not a match
        ({}, {"sex": None}, Decision.REVIEW),
        ({}, {"first_name": "Edgar"}, Decision.REVIEW),  # twins
        ({}, {"last_name": "Newname"}, Decision.REVIEW),  # name change
    ],
)
def test_decision_table(a, b, expected):
    assert compare_raw(a, b) is expected
    assert compare_raw(b, a) is expected


def people(*records):
    return {r.key: r for r in records}


def test_merges_only_the_same_person():
    records = people(record("A"), record("B", first_name="Bob"), record("C", birth_year=1971))
    result = resolve(records, {}, block_cap=50)
    assert result.clusters == [["corvana:A", "corvana:B"], ["corvana:C"]]
    assert result.reviews == {}


def test_chain_of_names_is_not_merged():
    """Jon fits Jonathan and Jonas, but those two are different names."""
    records = people(
        record("A", first_name="Jonathan"), record("B", first_name="Jon"), record("C", first_name="Jonas")
    )
    result = resolve(records, {}, block_cap=50)
    assert result.clusters == [["corvana:A"], ["corvana:B"], ["corvana:C"]]
    assert len(result.reviews) == 3


def test_human_decisions_beat_the_rules():
    records = people(record("A"), record("B"), record("C", phone="555-010-9999"))
    pair_ab, pair_ac, pair_bc = (
        ("corvana:A", "corvana:B"),
        ("corvana:A", "corvana:C"),
        ("corvana:B", "corvana:C"),
    )
    split = resolve(records, {pair_ab: "never_merge"}, 50)
    assert ["corvana:A", "corvana:B"] not in split.clusters
    assert pair_ab not in split.reviews  # already answered
    joined = resolve(records, {pair_ac: "force_merge", pair_bc: "force_merge"}, 50)
    assert joined.clusters == [["corvana:A", "corvana:B", "corvana:C"]]


def test_huge_block_skips_reviews_but_never_an_automatic_merge():
    records = people(*(record(f"{i}", phone=f"555-011-{i:04d}") for i in range(5)), record("X"), record("Y"))
    result = resolve(records, {}, block_cap=3)
    assert ["corvana:X", "corvana:Y"] in result.clusters
    assert result.reviews == {}
