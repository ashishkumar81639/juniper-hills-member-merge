import pytest

from app.config import Settings


@pytest.fixture(autouse=True)
def no_sources_from_the_environment(monkeypatch):
    monkeypatch.delenv("VENDOR_SOURCES")


def sources(**values) -> dict:
    base = {"database_url": "postgresql://db/x", "golden_id_namespace": "n", "_env_file": None}
    return Settings(**base | values).vendor_sources


def test_invented_people_only_reach_the_demo_tenant():
    assert list(sources(mock_corvana=True)) == ["demo-mock"]


def test_the_mock_does_not_replace_a_real_vendor():
    real = {"juniper-hills": {"base_url": "https://vendor.test/v1", "token": "t"}}
    both = sources(mock_corvana=True, vendor_sources=real)
    assert both["juniper-hills"].base_url == "https://vendor.test/v1"
    assert "/mock/" in both["demo-mock"].base_url


@pytest.mark.parametrize("versions", ["[]", '["v1", "v3"]'])
def test_a_wrong_version_list_stops_the_start(monkeypatch, versions):
    monkeypatch.setenv("ACCEPTED_SCHEMA_VERSIONS", versions)
    with pytest.raises(ValueError, match="choose one or more"):
        sources()


def test_the_example_file_as_it_is_starts_without_a_schedule(monkeypatch):
    monkeypatch.setenv("DAILY_PULL_UTC", "")
    assert Settings(database_url="postgresql://db/x", golden_id_namespace="n").daily_pull_utc is None
