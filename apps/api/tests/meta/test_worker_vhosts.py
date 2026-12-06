"""A test's RabbitMQ vhost is one test-services.sh made, or the test fails naming why."""

import pytest

from tests.helpers import worker_rabbitmq_url

_BROKER = "amqp://guest:guest@localhost:5672/r3"


def _lane(monkeypatch: pytest.MonkeyPatch, *, worker: str = "gw2") -> None:
    monkeypatch.setenv("GAIA_RABBITMQ_VHOST_BASE", "r3")
    monkeypatch.setenv("GAIA_RABBITMQ_WORKER_VHOSTS", "16")
    monkeypatch.setenv("PYTEST_XDIST_WORKER", worker)


def test_a_worker_gets_its_own_vhost_on_the_lanes_broker(monkeypatch: pytest.MonkeyPatch) -> None:
    _lane(monkeypatch)
    assert worker_rabbitmq_url(_BROKER) == "amqp://guest:guest@localhost:5672/r3_gw2"


@pytest.mark.parametrize("unset", ["GAIA_RABBITMQ_VHOST_BASE", "GAIA_RABBITMQ_WORKER_VHOSTS"])
def test_a_lane_test_services_never_prepared_fails_naming_the_variable(
    monkeypatch: pytest.MonkeyPatch, unset: str
) -> None:
    """B8: an unset base fell back to gaia_test, a vhost no lane had made."""
    _lane(monkeypatch)
    monkeypatch.delenv(unset)
    with pytest.raises(RuntimeError, match=unset):
        worker_rabbitmq_url(_BROKER)


def test_a_worker_past_the_vhosts_made_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    """B8: a 17th worker got gaia_test_gw16, which test-services.sh never made."""
    _lane(monkeypatch, worker="gw16")
    with pytest.raises(RuntimeError, match="gw16"):
        worker_rabbitmq_url(_BROKER)
