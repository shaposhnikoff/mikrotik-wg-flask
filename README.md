# MikroTik WireGuard Config Generator

A Flask + HTMX web app that generates WireGuard server and client configurations for MikroTik RouterOS.

This is a Python rewrite of the [original client-side Vue.js app](https://github.com/shaposhnikoff/mikrotik-wireguard-config-generator), with server-side key generation and persistent config storage.

## Features

- Generates X25519 keypairs and preshared keys server-side (Python `cryptography` lib)
- Produces paste-ready MikroTik RouterOS CLI commands
- Produces standard WireGuard `.conf` files for clients
- QR codes generated server-side, scan directly with the WireGuard mobile app
- Download all client configs as a ZIP
- Persists server and client configs in SQLite
- No JavaScript required (HTMX + Jinja2)

## Screenshot

```
┌─────────────────────────────┬──────────────────────────────┐
│  Server Parameters (form)   │  Client Configs              │
│                             │  ┌──────────────────────┐   │
│  [Generate Server Config]   │  │ ▓▓▓▓ QR ▓▓▓▓  conf  │   │
│                             │  │ Client_2  172.22.0.2 │   │
│  RouterOS Commands          │  └──────────────────────┘   │
│  /interface wireguard ...   │  ┌──────────────────────┐   │
│                             │  │ ▓▓▓▓ QR ▓▓▓▓  conf  │   │
│  [Generate 3 Clients]       │  │ Client_3  172.22.0.3 │   │
│                             │  └──────────────────────┘   │
└─────────────────────────────┴──────────────────────────────┘
```

## Requirements

- Python 3.9+
- [uv](https://github.com/astral-sh/uv) (recommended) or pip

## Setup

```bash
git clone https://github.com/shaposhnikoff/mikrotik-wg-flask
cd mikrotik-wg-flask

uv sync
uv run python run.py
# open http://localhost:5001
```

`requirements.txt` is exported from `uv.lock` for pip users. Treat `uv.lock` as the source of truth.

## Tests

```bash
uv run pytest
```

## Usage

1. Fill in the server parameters (endpoint, port, network, allowed networks, DNS).
2. Click **Generate Server Config**. RouterOS commands appear on the left. Invalid input shows an error instead.
3. Click **Generate Clients**. Client cards with QR codes appear on the right, along with the updated RouterOS commands (now including peers) and a fixup block for routers set up with older output.
4. On a fresh router, paste the full RouterOS commands into the MikroTik terminal.
5. Scan the QR codes with the WireGuard mobile app, or download the ZIP. It holds `server_routeros.rsc`, `server_existing_router_fixup.rsc`, plus a `.conf` and QR PNG per client.

Follow the [MikroTik setup and repair runbook](docs/mikrotik-runbook.md) before pasting either RouterOS block.

### Repairing a router set up with older output

Paste `server_existing_router_fixup.rsc` (or the fixup block in the UI) only if all of this holds:

- The server config you open is the original saved one, so its key pair matches the private key already on the router. The fixup never changes the router's private key. If they differ, phones won't connect.
- Every phone re-imports its config afterwards. The fixup sets interface MTU to 1280 and clients need the matching `MTU = 1280` line.
- You're fine with all peers on that interface being removed and re-added from the current client list. Regenerating clients creates new keys, so old phone configs stop working.
- Old firewall rules from earlier output stay on the router, because the fixup adds rules but never deletes any. They aren't all harmless. An old unscoped `Allow established forward` accept rule (`connection-state=established,related` with no `out-interface`) still matches non-WireGuard traffic and can keep it away from FastTrack. Inspect `/ip firewall filter print` and remove that specific old rule by hand to get FastTrack back. Review any other leftover copies the same way.

## RouterOS notes

- **Rule placement.** Every filter rule uses `place-before=0`, so it lands above the default drop rules. RouterOS rejects `place-before=0` on an empty filter list, so add one rule first if yours is empty. The dynamic FastTrack dummy entry still shows at the top of `print` output. `place-before=0` only moves rules ahead of existing static entries, not ahead of that dummy, so don't rely on any particular order between the two. The return rule (`connection-state=established,related`) is scoped to `out-interface=<wg>`, so FastTrack still handles all other traffic.
- **WAN list.** NAT uses `out-interface-list=WAN`. Your internet uplink must be a member of the `WAN` interface list, as it is in the default config.
- **DNS.** The config runs `/ip dns set allow-remote-requests=yes` so phones can use the router as resolver. Keep WAN TCP and UDP port 53 blocked by the default input drop or equivalent effective custom rules on every WAN path. A disabled default drop alone does not prove the router is an open resolver; verify the full rule order and actual exposure.
- **MTU and MSS.** The WireGuard interface and client configs use MTU 1280, and mangle rules clamp TCP MSS to PMTU in both directions. Mobile networks often carry less than 1420 bytes inside the tunnel, which shows up as stalled HTTPS and apps that hang after the handshake.
- **LAN access.** Phones reach your LAN through **Allowed networks**. The app requires every client to cover the networks in `WG_REQUIRED_ALLOWED_NETS` (default `192.168.10.0/23`). Form input missing them is rejected, and client configs built from older saved servers get them appended. Set `WG_REQUIRED_ALLOWED_NETS=` (empty) to turn this off, or set your own comma-separated list.
- **LAN caveats.** If the phone sits on a Wi-Fi network using the same subnet as your LAN, those addresses route locally and never enter the tunnel. LAN hosts with their own firewall may also drop traffic from the WireGuard subnet, so allow it there too.

Full-tunnel mobile behavior hasn't been confirmed on a real router by this project yet. Test from a phone on mobile data before relying on it.

See [docs/diagrams/config-generation-flow.md](docs/diagrams/config-generation-flow.md) for the request flow and the phone traffic path.

## Project Structure

```
app/
├── __init__.py              # Flask app factory
├── models.py                # ServerConfig, ClientConfig (SQLAlchemy)
├── routes/
│   ├── main.py              # Page routes: /, /configs, /configs/<id>
│   └── api.py               # /api/* endpoints
├── services/
│   ├── keygen.py            # X25519 keypair + preshared key generation
│   ├── config_builder.py    # RouterOS + WireGuard .conf builders
│   └── qr.py                # QR code PNG generation
└── templates/               # Jinja2 + HTMX (Bulma CSS)
config.py
run.py
```

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/` | Main generator page |
| `POST` | `/api/generate-server` | Generate server keypair, save to DB |
| `POST` | `/api/generate-clients` | Generate client configs for a server |
| `GET` | `/api/qr/<client_id>` | Inline QR PNG |
| `GET` | `/api/download/clients/<server_id>` | ZIP of RouterOS `.rsc` files, client `.conf` files and QR PNGs |
| `GET` | `/api/download/qr/<client_id>` | Download single QR PNG |
| `GET` | `/configs` | List saved server configs |
| `GET` | `/configs/<server_id>` | View a saved config |

## License

GPL-2.0
