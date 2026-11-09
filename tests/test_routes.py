"""Route-level tests on an isolated in-memory database."""

import html
import io
import re
import zipfile
from html.parser import HTMLParser

import pytest

from app import db
from app.models import ClientConfig, ServerConfig
from app.services.config_builder import (
    build_client_config,
    build_existing_router_fixup,
    build_server_config,
)
from app.services.keygen import generate_keypair, generate_preshared_key

REQUIRED = "192.168.10.0/23"

FORM = {
    "endpoint": "1.2.3.4",
    "port": "13231",
    "interface_name": "wg0",
    "network": "172.22.0",
    "start_ip": "2",
    "client_count": "2",
    "allowed_nets": "192.168.10.0/23,0.0.0.0/0",
    "dns": "192.168.10.1",
}

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


class _InputParser(HTMLParser):
    """Collect name -> value for every <input> that has a name attribute."""

    def __init__(self):
        super().__init__()
        self.inputs: dict[str, str] = {}

    def handle_starttag(self, tag, attrs):
        if tag != "input":
            return
        attributes = dict(attrs)
        if "name" in attributes:
            self.inputs[attributes["name"]] = attributes.get("value") or ""


def _form_inputs(page: str) -> dict[str, str]:
    parser = _InputParser()
    parser.feed(page)
    return parser.inputs


def _pre_text(page: str) -> str:
    match = re.search(r'<pre[^>]*id="routeros-pre"[^>]*>(.*?)</pre>', page, re.DOTALL)
    assert match is not None
    return html.unescape(match.group(1))


def _allowed_ips(conf: str) -> list[str]:
    for line in conf.splitlines():
        if line.startswith("AllowedIPs = "):
            return line.removeprefix("AllowedIPs = ").split(",")
    raise AssertionError("no AllowedIPs line")


def _fresh_server(server_id: int) -> ServerConfig:
    db.session.expire_all()
    return db.session.get(ServerConfig, server_id)


def _generate(client, **overrides):
    return client.post("/api/generate-server", data={**FORM, **overrides})


def _key_snapshot():
    db.session.expire_all()
    servers = [
        (s.id, s.private_key, s.public_key, s.allowed_nets) for s in ServerConfig.query.order_by(ServerConfig.id)
    ]
    clients = [
        (c.id, c.private_key, c.public_key, c.preshared_key) for c in ClientConfig.query.order_by(ClientConfig.id)
    ]
    return servers, clients


def _create_legacy_server() -> tuple[int, int]:
    server_kp = generate_keypair()
    client_kp = generate_keypair()
    server = ServerConfig(
        endpoint=FORM["endpoint"],
        port=int(FORM["port"]),
        interface_name=FORM["interface_name"],
        network=FORM["network"],
        start_ip=int(FORM["start_ip"]),
        allowed_nets="10.0.0.0/8",
        dns=FORM["dns"],
        private_key=server_kp["private_key"],
        public_key=server_kp["public_key"],
    )
    db.session.add(server)
    db.session.flush()
    client = ClientConfig(
        server_id=server.id,
        name="Client_2",
        ip_octet=2,
        private_key=client_kp["private_key"],
        public_key=client_kp["public_key"],
        preshared_key=generate_preshared_key(),
    )
    db.session.add(client)
    db.session.commit()
    return server.id, client.id


def test_generate_server_pre_is_exact_config(client):
    resp = _generate(client)

    assert resp.status_code == 200
    assert resp.headers["HX-Trigger"] == "serverGenerated"
    server = ServerConfig.query.one()
    assert _pre_text(resp.get_data(as_text=True)) == build_server_config(server, [])


def test_form_defaults_route_lan(client):
    defaults = _form_inputs(client.get("/").get_data(as_text=True))
    assert defaults["allowed_nets"]

    resp = client.post("/api/generate-server", data=defaults)
    assert resp.status_code == 200
    page_inputs = _form_inputs(resp.get_data(as_text=True))

    resp = client.post(
        "/api/generate-clients",
        data={"server_id": page_inputs["server_id"], "client_count": page_inputs["client_count"]},
    )
    assert resp.status_code == 200
    server = _fresh_server(int(page_inputs["server_id"]))
    assert len(server.clients) == int(defaults["client_count"])
    for c in server.clients:
        assert REQUIRED in _allowed_ips(build_client_config(server, c, REQUIRED))


def test_split_tunnel(client):
    assert _generate(client, allowed_nets=REQUIRED).status_code == 200
    server = ServerConfig.query.one()
    assert client.post("/api/generate-clients", data={"server_id": server.id, "client_count": "2"}).status_code == 200

    server = _fresh_server(server.id)
    for c in server.clients:
        conf = build_client_config(server, c, REQUIRED)
        assert "AllowedIPs = 172.22.0.1/32,192.168.10.0/23" in conf.splitlines()


@pytest.mark.parametrize(
    "override",
    [
        {"allowed_nets": "999.1.1.1/24"},
        {"allowed_nets": ""},
        {"allowed_nets": "10.0.0.0/8"},
        {"dns": "router"},
        {"endpoint": "https://vpn.example.com:13231"},
        {"endpoint": "2001:db8::1"},
    ],
    ids=["bad_net", "empty_net", "missing_lan", "bad_dns", "url_endpoint", "ipv6_endpoint"],
)
def test_invalid_input_422(client, override):
    resp = _generate(client, **override)

    assert resp.status_code == 422
    assert ServerConfig.query.count() == 0


def test_normalized_storage_and_dns(client):
    resp = _generate(client, allowed_nets="192.168.10.5/23", dns="192.168.10.1, 1.1.1.1")
    assert resp.status_code == 200
    server = ServerConfig.query.one()
    assert server.allowed_nets == REQUIRED
    assert server.dns == "192.168.10.1,1.1.1.1"

    client.post("/api/generate-clients", data={"server_id": server.id, "client_count": "1"})
    server = _fresh_server(server.id)
    conf = build_client_config(server, server.clients[0], REQUIRED)
    assert "DNS = 192.168.10.1,1.1.1.1" in conf.splitlines()


def test_hostname_endpoint_accepted(client):
    resp = _generate(client, endpoint="vpn.example.com")

    assert resp.status_code == 200
    assert ServerConfig.query.one().endpoint == "vpn.example.com"


def test_generate_clients_mtu_and_fixup(client):
    _generate(client)
    server = ServerConfig.query.one()

    resp = client.post("/api/generate-clients", data={"server_id": server.id, "client_count": "2"})

    assert resp.status_code == 200
    assert html.escape("remove [find interface=wg0]") in resp.get_data(as_text=True)
    server = _fresh_server(server.id)
    assert len(server.clients) == 2
    for c in server.clients:
        assert "MTU = 1280" in build_client_config(server, c, REQUIRED).splitlines()


def test_legacy_record_gets_required_lan(client):
    server_id, client_id = _create_legacy_server()
    before = _key_snapshot()
    expected = ["172.22.0.1/32", "10.0.0.0/8", REQUIRED]

    zip_resp = client.get(f"/api/download/clients/{server_id}")
    assert zip_resp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(zip_resp.data)) as zf:
        assert _allowed_ips(zf.read("Client_2.conf").decode()) == expected

    detail = client.get(f"/configs/{server_id}")
    assert detail.status_code == 200
    detail_text = html.unescape(detail.get_data(as_text=True))
    assert "AllowedIPs = " + ",".join(expected) in detail_text

    qr = client.get(f"/api/qr/{client_id}")
    assert qr.status_code == 200
    assert qr.mimetype == "image/png"
    assert qr.data.startswith(PNG_MAGIC)

    assert _key_snapshot() == before
    assert _fresh_server(server_id).allowed_nets == "10.0.0.0/8"


def test_zip_contents_match_builders(client):
    _generate(client)
    server = ServerConfig.query.one()
    client.post("/api/generate-clients", data={"server_id": server.id, "client_count": "2"})
    before = _key_snapshot()

    resp = client.get(f"/api/download/clients/{server.id}")

    assert resp.status_code == 200
    assert resp.mimetype == "application/zip"
    server = _fresh_server(server.id)
    with zipfile.ZipFile(io.BytesIO(resp.data)) as zf:
        assert set(zf.namelist()) == {
            "server_routeros.rsc",
            "server_existing_router_fixup.rsc",
            "Client_2.conf",
            "Client_2_qr.png",
            "Client_3.conf",
            "Client_3_qr.png",
        }
        assert zf.read("server_routeros.rsc").decode() == build_server_config(server, server.clients)
        assert zf.read("server_existing_router_fixup.rsc").decode() == build_existing_router_fixup(
            server, server.clients
        )
        for c in server.clients:
            assert zf.read(f"{c.name}.conf").decode() == build_client_config(server, c, REQUIRED)
            assert zf.read(f"{c.name}_qr.png").startswith(PNG_MAGIC)
    assert _key_snapshot() == before


def test_repeated_downloads_do_not_regenerate_keys(client):
    _generate(client)
    server = ServerConfig.query.one()
    client.post("/api/generate-clients", data={"server_id": server.id, "client_count": "2"})

    first = client.get(f"/api/download/clients/{server.id}")
    second = client.get(f"/api/download/clients/{server.id}")

    with zipfile.ZipFile(io.BytesIO(first.data)) as z1, zipfile.ZipFile(io.BytesIO(second.data)) as z2:
        for name in z1.namelist():
            assert z1.read(name) == z2.read(name)


def test_isolation_uses_in_memory_db(app, client):
    assert app.config["SQLALCHEMY_DATABASE_URI"] == "sqlite:///:memory:"
    assert ServerConfig.query.count() == 0
    _generate(client)
    assert ServerConfig.query.count() == 1


def test_isolation_state_does_not_leak(app):
    assert ServerConfig.query.count() == 0
    assert ClientConfig.query.count() == 0
