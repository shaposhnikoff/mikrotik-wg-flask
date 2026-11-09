from types import SimpleNamespace

from app.services.config_builder import (
    build_client_config,
    build_existing_router_fixup,
    build_server_config,
)


def _server(**overrides):
    defaults = {
        "port": 13231,
        "interface_name": "wg0",
        "network": "172.22.0",
        "private_key": "server-private",
        "allowed_nets": "192.168.10.0/23,0.0.0.0/0",
        "dns": "192.168.10.1",
        "public_key": "server-public",
        "endpoint": "1.2.3.4",
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def _client(**overrides):
    defaults = {
        "name": "Client_2",
        "ip_octet": 2,
        "public_key": "client-public",
        "private_key": "client-private",
        "preshared_key": "client-preshared",
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def test_build_server_config_includes_full_tunnel_firewall_and_nat_rules():
    config = build_server_config(_server(), [])

    assert "/interface wireguard" in config
    assert ('add address=172.22.0.1/24 comment="Wireguard Interface" interface=wg0 network=172.22.0.0') in config
    assert (
        'add action=accept chain=input comment="Allow DNS from Wireguard Users" '
        "dst-port=53 in-interface=wg0 protocol=udp place-before=0"
    ) in config
    assert (
        'add action=accept chain=input comment="Allow DNS from Wireguard Users TCP" '
        "dst-port=53 in-interface=wg0 protocol=tcp place-before=0"
    ) in config
    assert (
        'add action=accept chain=forward comment="Allow Wireguard Users Forward" in-interface=wg0 place-before=0'
    ) in config
    assert (
        'add action=accept chain=forward comment="Allow established to Wireguard Users" '
        "connection-state=established,related out-interface=wg0 place-before=0"
    ) in config
    assert (
        'add action=masquerade chain=srcnat comment="NAT Wireguard Users to Internet" '
        "out-interface-list=WAN src-address=172.22.0.0/24"
    ) in config


def test_build_server_config_peer_uses_allowed_address_without_endpoint_address():
    config = build_server_config(_server(), [_client()])

    assert 'add allowed-address=172.22.0.2/32 comment="Client_2"' in config
    assert "interface=wg0" in config
    assert 'public-key="client-public"' in config
    assert 'preshared-key="client-preshared"' in config
    assert "endpoint-address=172.22.0.2" not in config
    assert "endpoint-address" not in config


def test_filter_rules_are_all_placed_before_first_rule():
    config = build_server_config(_server(), [])
    filter_section = config.split("/ip firewall filter\n")[1].split("\n\n")[0]
    rules = filter_section.splitlines()

    assert len(rules) == 5
    assert all(rule.endswith(" place-before=0") for rule in rules)
    assert config.count("place-before=0") == 5


def test_interface_uses_mtu_1280():
    config = build_server_config(_server(), [])
    iface_line = next(line for line in config.splitlines() if line.startswith("add listen-port="))

    assert "mtu=1280" in iface_line
    assert "mtu=1420" not in config


def test_mangle_clamps_mss_in_both_directions():
    config = build_server_config(_server(), [])

    assert "/ip firewall mangle" in config
    assert (
        'add action=change-mss chain=forward comment="Clamp MSS to WireGuard" '
        "new-mss=clamp-to-pmtu out-interface=wg0 protocol=tcp tcp-flags=syn"
    ) in config.splitlines()
    assert (
        'add action=change-mss chain=forward comment="Clamp MSS from WireGuard" '
        "new-mss=clamp-to-pmtu in-interface=wg0 protocol=tcp tcp-flags=syn"
    ) in config.splitlines()


def test_dns_allows_remote_requests():
    config = build_server_config(_server(), [])

    assert "/ip dns\nset allow-remote-requests=yes" in config


def test_established_related_rules_are_scoped_to_wireguard_interface():
    config = build_server_config(_server(interface_name="wg-home"), [])
    est = [line for line in config.splitlines() if "connection-state=established,related" in line]

    assert est
    assert all("out-interface=wg-home" in line for line in est)
    assert "wg0" not in config


def _section(config, header):
    return config.split(header + "\n")[1].split("\n\n")[0].splitlines()


def test_existing_router_fixup_reuses_rules_and_removes_peers_before_adding():
    server = _server()
    clients = [_client(), _client(name="Client_3", ip_octet=3, public_key="pk3", preshared_key="psk3")]
    full = build_server_config(server, clients)
    fixup = build_existing_router_fixup(server, clients)
    lines = fixup.splitlines()

    assert "set [find name=wg0] mtu=1280" in lines
    assert "/ip dns\nset allow-remote-requests=yes" in fixup
    assert _section(fixup, "/ip firewall filter") == _section(full, "/ip firewall filter")
    assert len(_section(fixup, "/ip firewall filter")) == 5
    assert _section(fixup, "/ip firewall mangle") == _section(full, "/ip firewall mangle")
    assert len(_section(fixup, "/ip firewall mangle")) == 2

    peers = fixup.split("/interface wireguard peers\n")[1].splitlines()
    assert peers[0] == "remove [find interface=wg0]"
    assert peers[1:] == full.split("/interface wireguard peers\n")[1].splitlines()
    assert len(peers[1:]) == 2
    assert lines.index("remove [find interface=wg0]") < min(
        i for i, line in enumerate(lines) if line.startswith("add allowed-address=")
    )


def test_existing_router_fixup_does_not_touch_server_key_and_fresh_config_has_no_remove():
    server = _server()

    assert "private-key" not in build_existing_router_fixup(server, [_client()])
    assert "remove" not in build_server_config(server, [_client()])


def test_client_config_has_mtu_between_interface_and_peer():
    conf = build_client_config(_server(), _client())

    assert "MTU = 1280" in conf.splitlines()
    assert conf.index("[Interface]") < conf.index("MTU = 1280") < conf.index("[Peer]")


def test_client_config_appends_missing_required_network():
    conf = build_client_config(_server(allowed_nets="10.0.0.0/8"), _client(), "192.168.10.0/23")

    assert "AllowedIPs = 172.22.0.1/32,10.0.0.0/8,192.168.10.0/23" in conf.splitlines()


def test_client_config_does_not_append_when_required_network_covered():
    conf = build_client_config(_server(allowed_nets="192.168.10.0/23,0.0.0.0/0"), _client(), "192.168.10.0/23")

    assert "AllowedIPs = 172.22.0.1/32,192.168.10.0/23,0.0.0.0/0" in conf.splitlines()


def test_client_config_without_required_nets_is_unchanged():
    conf = build_client_config(_server(allowed_nets="10.0.0.0/8"), _client(), "")

    assert "AllowedIPs = 172.22.0.1/32,10.0.0.0/8" in conf.splitlines()
