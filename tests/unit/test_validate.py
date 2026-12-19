from datetime import UTC, datetime

import pytest

from app.domain.normalize import normalize_name, phone_digits
from app.domain.validate import Rejected, validate
from tests.factory import raw, version


def test_names_and_phones_are_normalised():
    assert normalize_name("O'Brién-Smith ") == "obriensmith"
    assert phone_digits("+1 (555) 010-2000") == phone_digits("555.010.2000") == "5550102000"
    assert phone_digits("123") is None


@pytest.mark.parametrize(
    "change",
    [
        {"mbr_id": ""},
        {"first_name": None},
        {"last_name": "--"},
        {"birth_year": "1950"},
        {"birth_year": True},
        {"birth_year": 1850},
        {"outreach_consent": "REVOKED?"},
        {"outreach_consent": None},
        {"enrollment_status": ["active"]},
    ],
)
def test_bad_identity_or_safety_field_is_rejected_without_its_value(change):
    with pytest.raises(Rejected) as error:
        validate(raw(**change))
    assert error.value.reason == f"invalid:{next(iter(change))}"


@pytest.mark.parametrize("value", [None, 7, "text", []])
def test_record_that_is_not_an_object_is_rejected(value):
    with pytest.raises(Rejected):
        validate(value)


def test_bad_operational_field_is_kept_as_unknown_and_flagged():
    member, flags = validate(raw(risk_level="Extreme", care_manager=None, sex=3, phone="12"))
    assert (member.risk_level, member.care_manager, member.sex, member.phone) == (None, None, None, None)
    assert set(flags) == {"invalid:risk_level", "missing:care_manager", "invalid:sex", "invalid:phone"}


def test_contact_time_is_converted_to_utc():
    member, _ = validate(raw(last_contact_at="2026-02-10T22:30:00-05:00"))
    assert member.last_contact_at == datetime(2026, 2, 11, 3, 30, tzinfo=UTC)


def test_contact_time_without_timezone_is_not_guessed():
    member, flags = validate(raw(last_contact_at="2026-02-10T22:30:00"))
    assert member.last_contact_at is None
    assert "timestamp_no_timezone" in flags


def test_no_gaps_and_unknown_gaps_are_different():
    assert validate(raw(open_gaps=[]))[0].open_gaps == ()
    assert validate(raw(open_gaps=None))[0].open_gaps is None


def test_future_contact_time_is_capped_for_ordering():
    v = version(last_contact_at="2027-01-01T00:00:00Z")
    assert v.event_time.date() == v.last_seen_snapshot
