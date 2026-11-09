# Config generation flow

How the app builds RouterOS and client configs, and how phone traffic moves once they're applied.

## Request flow

```mermaid
sequenceDiagram
    participant B as Browser
    participant S as generate-server
    participant C as generate-clients
    participant Z as ZIP download
    participant DB as SQLite

    B->>S: POST /api/generate-server
    S->>S: validate endpoint, port, network, allowed nets, DNS
    alt invalid input
        S-->>B: 422 error partial swapped into page
    else valid
        S->>S: generate server keypair
        S->>DB: save ServerConfig
        S->>S: build_server_config with no peers
        S-->>B: server panel with RouterOS commands
    end
    B->>C: POST /api/generate-clients
    C->>DB: delete old clients
    C->>C: generate client keys and preshared keys
    C->>DB: save ClientConfig rows
    C->>C: build_server_config and build_existing_router_fixup
    C-->>B: client list, updated RouterOS commands, fixup block
    B->>Z: GET /api/download/clients/id
    Z->>DB: load server and clients
    Z-->>B: clients.zip with two rsc files, conf and QR per client
```

## Phone traffic path

```mermaid
flowchart LR
    P[Phone] -->|UDP to listen port| IN[input: Allow Wireguard from All, top rule]
    IN --> WG[wg0 interface, MTU 1280]
    WG --> MSS[mangle forward: MSS clamp, runs before filter]
    MSS --> FW[filter forward: Allow Wireguard Users Forward]
    FW --> D{Destination}
    D -->|LAN 192.168.10.0/23| LAN[LAN hosts, no NAT]
    D -->|anything else| NAT[masquerade out WAN list]
    NAT --> NET[Internet]
    LAN --> RET[forward: established,related out wg0]
    NET --> RET
    RET --> WG
    WG --> P
```
