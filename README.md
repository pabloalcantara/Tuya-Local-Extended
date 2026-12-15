# Tuya Local Extended

A Home Assistant custom integration for **fully local control of Tuya devices
that speak LAN protocol 3.5+** — the versions the well-known `localtuya`
integration cannot reach (it implements up to 3.4).

## Why this exists

Many recent Tuya devices (multi-socket power strips, newer plugs) answer only on
Tuya LAN protocol **3.5**. `localtuya` stops at 3.4, so those devices fail with
`904 Unexpected Payload from Device` (3.1–3.3) or `914 Check device key or
version` (3.4). This integration delegates the wire protocol to
[`tinytuya`](https://github.com/jasonacox/tinytuya), which supports 3.5+, and
provides a guided UI to configure devices.

## Features

- **Configured entirely from the UI** — credentials, device selection and LAN
  IPs are entered in the Home Assistant config flow.
- **Cloud-assisted discovery** — log in with your Tuya IoT Platform credentials,
  and the integration lists every device in your account so you can **pick which
  ones** to control locally.
- **Automatic local key retrieval** — the per-device `local_key` is fetched from
  the cloud during setup; you do not have to hunt for it.
- **Protocol auto-detection** — the protocol version is a property of the
  product (a multi-socket strip is 3.5, a single plug can be 3.4). The
  integration **probes the live device** at setup/add time and stores whichever
  version answers, instead of assuming one.
- **Local polling** — after setup, all reads and writes go over your LAN
  (TCP 6668). No cloud dependency at runtime.
- **Protocol 3.3–3.5** — auto-detected per device.
- **Multi-socket power strips** — exposes each socket relay as its own switch,
  plus voltage / current / power / energy sensors and the power-on-behavior
  select.
- **Add devices any time** — after setup, use **Configure** on the integration
  to add another device from your account (one at a time), edit a device's LAN
  IP / protocol / socket DPs, or change the poll interval and energy meters.

## Installation (HACS)

1. Make sure [HACS](https://hacs.xyz/) is installed.
2. HACS → Integrations → ⋮ → **Custom repositories**.
3. Add `https://github.com/pabloalcantara/Tuya-Local-Extended` with category
   **Integration**.
4. Install **Tuya Local Extended** and restart Home Assistant.

### Manual installation

Copy `custom_components/tuya_local_ext/` into your Home Assistant `config`
directory and restart.

## Configuration

You need Tuya **IoT Platform** credentials (Access ID / Access Secret) and your
account **User ID (UID)**. Create a project at <https://iot.tuya.com>, link your
Smart Life / Tuya app account, and copy the credentials.

1. **Settings → Devices & Services → Add Integration → Tuya Local Extended.**
2. Enter the **region** (data center — e.g. `us` for Western America), the
   **Access ID**, the **Access Secret** and the **User ID**.
3. The integration lists your devices — **select the ones** you want locally.
4. For each selected device, enter its **LAN IP** (give it a static/reserved
   lease). The local key is fetched automatically.
5. Done. Entities are created and polling starts.

### Adding more devices later

You do **not** need to remove and re-add the integration to grow your setup:

1. **Settings → Devices & Services → Tuya Local Extended → Configure.**
2. Pick **Add a device** — the integration re-lists your account's devices and
   shows only the ones not added yet. Choose one, then enter its LAN IP.
3. Repeat for as many devices as you want. **Edit a device** changes an existing
   device's LAN IP, protocol version or socket DPs; **Poll interval and energy
   meters** changes the global poll interval and the energy meter mapping.

The cloud credentials entered at setup are reused, so you are not asked for them
again.

### Finding a device's LAN IP

Assign a static IP (or DHCP reservation) to each device in your router, then use
that address. Devices on a different subnet than Home Assistant must be routable.

## Entities

For a multi-socket power strip:

| Entity | Type | Source |
| --- | --- | --- |
| Socket 1..5 | `switch` | DPs 1–5 |
| Voltage | `sensor` | DP 20 (`V`) |
| Current | `sensor` | DP 18 (`A`) |
| Power | `sensor` | DP 19 (`W`) |
| Total energy | `sensor` | DP 22 (`kWh`) |
| Power-on behavior | `select` | DP 38 |

Single-socket devices expose just Socket 1 plus the sensors.

## Credentials and security

Home Assistant **does not encrypt** config entries — `client_secret` and each
device's `local_key` are stored in plain text in
`.storage/core.config_entries`, as is normal for HA integrations. Treat your HA
`config` directory as sensitive. The cloud credentials are used only to list
devices and fetch local keys; day-to-day control never touches the cloud.

## Troubleshooting

- **`invalid_auth` at setup** — the cloud rejected the signature. Usually a
  wrong Access ID/Secret, or the project is not linked to your app account.
- **`cross_region`** — the region does not match the data center your account is
  bound to. Pick the region you selected when creating the app account.
- **Device shows `unavailable`** — Home Assistant cannot reach the LAN IP. Check
  the IP, the subnet/routing and that TCP 6668 is reachable.
- **`Check device key or version`** — the local key changed (re-pairing the
  device rotates it). Reconfigure or remove and re-add the device.

## License

MIT — see [LICENSE](LICENSE).
