from app.config import Settings


def settings(**values) -> Settings:
    base = {"database_url": "postgresql://db/x", "golden_id_namespace": "n", "corvana_base_url": ""}
    return Settings(**base | values)


def test_invented_people_only_reach_the_demo_tenant():
    mock = settings(mock_corvana=True)
    assert mock.may_pull("demo-mock")
    assert not mock.may_pull("juniper-hills")


def test_a_real_vendor_serves_every_tenant_and_no_vendor_serves_none():
    assert settings(corvana_base_url="https://vendor.test/v1", mock_corvana=False).may_pull("juniper-hills")
    assert not settings(mock_corvana=False).may_pull("juniper-hills")
