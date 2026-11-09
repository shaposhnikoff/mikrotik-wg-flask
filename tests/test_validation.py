import pytest

from app import db
from app.models import ServerConfig
from app.routes.api import _parse_allowed_nets, _parse_dns, _parse_endpoint

REQUIRED = "192.168.10.0/23"


def test_allowed_nets_missing_required_network_rejected():
    with pytest.raises(ValueError):
        _parse_allowed_nets("10.0.0.0/8", REQUIRED)


@pytest.mark.parametrize("value", ["0.0.0.0/0", REQUIRED])
def test_allowed_nets_covering_required_network_accepted(value):
    assert _parse_allowed_nets(value, REQUIRED) == value


def test_allowed_nets_without_required_accepts_any_network():
    assert _parse_allowed_nets("10.0.0.0/8", "") == "10.0.0.0/8"


def test_allowed_nets_normalized():
    assert _parse_allowed_nets(" 192.168.10.5/23 , 0.0.0.0/0,", REQUIRED) == "192.168.10.0/23,0.0.0.0/0"


@pytest.mark.parametrize("value", ["192.168.300.0/23", "", " , "])
def test_allowed_nets_invalid_rejected(value):
    with pytest.raises(ValueError):
        _parse_allowed_nets(value, REQUIRED)


def test_dns_normalized():
    assert _parse_dns("192.168.10.1, 1.1.1.1") == "192.168.10.1,1.1.1.1"


@pytest.mark.parametrize("value", ["router", ""])
def test_dns_invalid_rejected(value):
    with pytest.raises(ValueError):
        _parse_dns(value)


@pytest.mark.parametrize("value", [" 91.226.255.211", "vpn.example.com"])
def test_endpoint_accepted(value):
    assert _parse_endpoint(value) == value.strip()


@pytest.mark.parametrize("value", ["https://vpn.example.com:13231", "2001:db8::1", "", "999.1.1.1", "1.2.3"])
def test_endpoint_invalid_rejected(value):
    with pytest.raises(ValueError):
        _parse_endpoint(value)


FORM = {
    "endpoint": "1.2.3.4",
    "port": "13231",
    "interface_name": "wg0",
    "network": "172.22.0",
    "start_ip": "2",
    "client_count": "2",
    "dns": "192.168.10.1",
}


def test_generate_server_rejects_allowed_nets_without_required_lan(client):
    resp = client.post("/api/generate-server", data={**FORM, "allowed_nets": "10.0.0.0/8"})

    assert resp.status_code == 422
    assert db.session.query(ServerConfig).count() == 0


def test_generate_server_accepts_required_lan(client):
    resp = client.post("/api/generate-server", data={**FORM, "allowed_nets": REQUIRED})

    assert resp.status_code == 200
    assert db.session.query(ServerConfig).count() == 1


def test_generate_server_rejects_invalid_numeric_endpoint(client):
    resp = client.post(
        "/api/generate-server",
        data={**FORM, "endpoint": "999.1.1.1", "allowed_nets": REQUIRED},
    )

    assert resp.status_code == 422
    assert db.session.query(ServerConfig).count() == 0
