# Ascend by Dauer for Home Assistant

Local control of **Ascend by Dauer** permanent architectural lighting (APL11120 Wi-Fi controller) from Home Assistant. No cloud and no extra libraries, and the Ascend app keeps working alongside it.

Not affiliated with or endorsed by Dauer Manufacturing, Zengge or Magic Home.

## What you get

One light entity per controller (each zone has its own controller; add each one separately):

- On/off and brightness
- Any solid color, or white
- **Effects**: the Ascend app's built-in scenes, replayed exactly (see [Scenes](#scenes))
- `ascend_dauer.set_scene` action for your own scenes

The controller pushes state changes, with a 30-second poll as a fallback. If the connection drops, it reconnects straight away.

## Install

1. HACS → Custom repositories → add `https://github.com/nstefanelli/ha-ascend-dauer` (Integration).
2. Install **Ascend by Dauer**, then restart Home Assistant.
3. Settings → Devices & Services → Add Integration → **Ascend by Dauer**. Enter the controller's IP and a name, e.g. "Ascend Front".

### Network requirements

Home Assistant must reach the controller on **UDP 48899** (identification) and **TCP 5577** (control). If your lights are on a separate VLAN or IoT network, allow both from Home Assistant. If UDP 48899 is blocked, setup reports "No Ascend controller answered at that address" even though the IP is right.

Automatic discovery uses a broadcast, so it only finds controllers on the same network segment as Home Assistant. Otherwise, enter the IP by hand.

### IP addresses

Give each controller a fixed IP (DHCP reservation) in your router. If its IP does change:

- **Automatically:** Home Assistant notices the controller at its new address through its DHCP discovery and updates the integration. This needs Home Assistant to see the controller's DHCP traffic or a router integration's device trackers, for example UniFi with that client's tracker enabled.
- **By hand:** the integration's page → **Reconfigure** → new IP. It refuses if a different controller answers at that address.

## Scenes

The effects reproduce the Ascend app's built-in scenes (Festival, Atmosphere, Scenery and Mood categories), captured from the app's own traffic. Scene names are as shown in the app; any trademarks in them belong to their owners. The app's Life scenes and your own DIY scenes aren't included yet.

Custom scene:

```yaml
action: ascend_dauer.set_scene
target:
  entity_id: light.ascend_front
data:
  type: 3          # animation type, as used by the app's scenes
  speed: 80        # 0-100
  brightness: 100  # 0-100
  colors:          # [hue 0-360, saturation 0-100, value 0-100]
    - [0, 100, 100]
    - [120, 100, 100]
    - [240, 100, 100]
```

## Known quirks

- **Brightness isn't reported back.** The controller applies brightness changes but keeps reporting the previous level. The integration remembers the level it sent while the color or scene is unchanged, so the UI stays right. After a Home Assistant restart it shows the controller's reported level until the next change.
- **Scene names can be blank.** The controller reports only a scene's animation type and speed, which many scenes share. A scene picked in Home Assistant keeps its name. A scene started from the app shows a name only if no other scene has the same type and speed. For such an unnamed scene, Home Assistant refuses brightness changes, because it can't tell which scene to resend; pick the scene in Home Assistant first.
- **The Ascend app doesn't refresh** for changes made from Home Assistant. It shows its own last action.

## Protocol

The controller is a Zengge-based "UFO" SPI controller (firmware `AK001-ZJ2141x`, model byte `0xB6`) on TCP 5577. The general Magic Home integration (`flux_led`) doesn't support this firmware.

Commands are wrapped in a v2 envelope: `b0 b1 b2 b3 00 01 02 <seq> <len:2> <inner> <sum & 0xFF>`.

| Inner | Meaning |
|-------|---------|
| `71 23` / `71 24` | power on / off |
| `ea 81 8a 8b` | state query → 27-byte `ea 81 …` reply (also pushed unsolicited) |
| `e1 22 00 00 00 00 14` + 20 × `[H/2, S, V, 00, W]` | solid color (`W = 0`) or white (`V = 0`, `W = level`) |
| `e1 21 00 64 <type> <b5> <b6> <bri> <speed> 00×6 <n>` + n × 5 bytes | scene (`b5 b6` vary per app scene; replayed as captured) |

State bytes: `[4]` model, `[6]` power (`0x23` on), `[7]` mode (`0x25` animated scene, `0x61` solid color or static scene), `[8]` scene type (`0x01` for solid), `[9]` speed, `[11]` H/2, `[12]` S, `[13]` V, `[14]` `0xFF` in color mode / `0x00` in white, `[15]` white level.

## License

MIT
