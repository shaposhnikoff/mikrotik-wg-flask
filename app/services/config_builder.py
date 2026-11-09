"""
Build RouterOS CLI commands and WireGuard .conf text from model objects.
"""

import ipaddress

WG_MTU = 1280


def missing_required_networks(allowed_nets: str, required: str) -> list:
    """
    Return the required networks not covered by any network in allowed_nets.
    """

    def _parse(value: str) -> list:
        return [ipaddress.ip_network(p.strip(), strict=False) for p in (value or "").split(",") if p.strip()]

    allowed = _parse(allowed_nets)
    return [req for req in _parse(required) if not any(n.version == req.version and req.subnet_of(n) for n in allowed)]


def _filter_lines(server) -> list:
    """
    Return the /ip firewall filter add lines, each placed above default drop rules.
    """
    iface = server.interface_name
    return [
        f'add action=accept chain=input comment="Allow Wireguard from All" dst-port={server.port} protocol=udp place-before=0',
        f'add action=accept chain=input comment="Allow DNS from Wireguard Users" dst-port=53 in-interface={iface} protocol=udp place-before=0',
        f'add action=accept chain=input comment="Allow DNS from Wireguard Users TCP" dst-port=53 in-interface={iface} protocol=tcp place-before=0',
        f'add action=accept chain=forward comment="Allow established to Wireguard Users" connection-state=established,related out-interface={iface} place-before=0',
        f'add action=accept chain=forward comment="Allow Wireguard Users Forward" in-interface={iface} place-before=0',
    ]


def _mangle_lines(server) -> list:
    """
    Return the /ip firewall mangle add lines clamping TCP MSS in both directions.
    """
    iface = server.interface_name
    return [
        f'add action=change-mss chain=forward comment="Clamp MSS to WireGuard" new-mss=clamp-to-pmtu out-interface={iface} protocol=tcp tcp-flags=syn',
        f'add action=change-mss chain=forward comment="Clamp MSS from WireGuard" new-mss=clamp-to-pmtu in-interface={iface} protocol=tcp tcp-flags=syn',
    ]


def _peer_line(server, client) -> str:
    """
    Return the /interface wireguard peers add line for one client.
    """
    return (
        f'add allowed-address={server.network}.{client.ip_octet}/32 comment="{client.name}" '
        f'interface={server.interface_name} public-key="{client.public_key}" '
        f'preshared-key="{client.preshared_key}"'
    )


def build_server_config(server, clients) -> str:
    """
    Return paste-ready MikroTik RouterOS CLI commands for the given server + clients.
    """
    lines = []

    lines.append("/interface wireguard")
    lines.append(
        f'add listen-port={server.port} mtu={WG_MTU} name={server.interface_name} private-key="{server.private_key}"'
    )
    lines.append("")
    lines.append("/ip dns")
    lines.append("set allow-remote-requests=yes")
    lines.append("")
    lines.append("/ip firewall filter")
    lines.extend(_filter_lines(server))
    lines.append("")
    lines.append("/ip address")
    lines.append(
        f'add address={server.network}.1/24 comment="Wireguard Interface" interface={server.interface_name} network={server.network}.0'
    )
    lines.append("")
    lines.append("/ip firewall nat")
    lines.append(
        f'add action=masquerade chain=srcnat comment="NAT Wireguard Users to Internet" out-interface-list=WAN src-address={server.network}.0/24'
    )
    lines.append("")
    lines.append("/ip firewall mangle")
    lines.extend(_mangle_lines(server))
    lines.append("")
    lines.append("/interface wireguard peers")
    for client in clients:
        lines.append(_peer_line(server, client))

    return "\n".join(lines)


def build_existing_router_fixup(server, clients) -> str:
    """
    Return RouterOS commands that repair a router configured with older output.

    The block sets MTU and DNS, adds the current firewall/mangle rules, then removes
    every peer of the interface and re-adds the current peers. It never rewrites the
    server private key and does not clean up old firewall rules.
    """
    iface = server.interface_name
    lines = [
        "/interface wireguard",
        f"set [find name={iface}] mtu={WG_MTU}",
        "",
        "/ip dns",
        "set allow-remote-requests=yes",
        "",
        "/ip firewall filter",
        *_filter_lines(server),
        "",
        "/ip firewall mangle",
        *_mangle_lines(server),
        "",
        "/interface wireguard peers",
        f"remove [find interface={iface}]",
    ]
    lines.extend(_peer_line(server, client) for client in clients)
    return "\n".join(lines)


def build_client_config(server, client, required_nets: str = "") -> str:
    """
    Return a standard WireGuard .conf INI string for a single client.

    Required networks missing from the stored allowed_nets are appended.
    """
    allowed_ips = f"{server.network}.1/32"
    if server.allowed_nets:
        allowed_ips += f",{server.allowed_nets}"
    for net in missing_required_networks(server.allowed_nets or "", required_nets):
        allowed_ips += f",{net}"

    lines = [
        "[Interface]",
        f"## {client.name}",
        f"Address = {server.network}.{client.ip_octet}/32",
        f"MTU = {WG_MTU}",
        f"PrivateKey = {client.private_key}",
        f"DNS = {server.dns}",
        "",
        "[Peer]",
        f"PublicKey = {server.public_key}",
        f"PreSharedKey = {client.preshared_key}",
        f"AllowedIPs = {allowed_ips}",
        f"Endpoint = {server.endpoint}:{server.port}",
        "PersistentKeepalive = 10",
    ]
    return "\n".join(lines)
