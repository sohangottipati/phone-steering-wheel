# Phone Steering Wheel for PC

Turn an old phone into a tilt steering wheel for PC racing games, over Wi-Fi.
The phone's motion sensor steers, and big on-screen pedals and buttons do the rest.
Your PC sees a **virtual Xbox 360 controller** (or keyboard presses).

There's no app to install on the phone. It opens a web page that the PC serves.
It was built for two LG phones stuck on **Android 5.1.1**, too old for modern
apps, but any phone with a browser and a motion sensor works.

![phone page](docs/phone-page.png)

## Quick start (Windows)

```
python -m pip install -r requirements.txt
python tilt_controller.py
```

1. Open the printed `https://<your-pc-ip>:8765` link on the phone (same Wi-Fi).
2. Accept the certificate warning once (**Advanced → Proceed**). See *Why HTTPS?* below.
3. Hold the phone sideways like a wheel and tap **Start**. Tap **Center** any time to re-zero.
4. If the phone can't connect, allow Python through Windows Firewall on **Private** networks.

Firefox 143 (the last version for Android 5) is the recommended browser on old
Android phones. The stock browser works too.

### Modes

| command | output | needs |
|---|---|---|
| `python tilt_controller.py` | Virtual Xbox 360 pad: left stick X = steering, LT/RT = brake/gas, A B X Y LB RB START BACK | Windows + [ViGEmBus](https://github.com/nefarius/ViGEmBus) (installed along with `vgamepad`) |
| `python tilt_controller.py --keys` | Keyboard: **A/D** steer (PWM-tapped for partial turns), **W/S** gas/brake; buttons → Space, E, Q, R, Z, X, Esc, Tab | `pynput` (works on Mac/Linux too) |
| `python tilt_controller.py --test` | Just prints the input | nothing extra |

Other options: `--port 8765`, `--host 0.0.0.0`.

## How it works

```
 Phone (browser)                          PC (Python, aiohttp)
 ┌───────────────────┐   WebSocket   ┌──────────────────────────────┐
 │ HTML/JS page      │ ────────────► │ HTTPS server (self-signed)   │
 │ (served by PC)    │  ~60 msg/sec  │  ├─ validate + clamp input   │
 │ devicemotion +    │   Wi-Fi/LAN   │  ├─ vgamepad → virtual Xbox  │
 │ touch pedals      │               │  ├─ or pynput → A/D/W/S      │
 └───────────────────┘               │  └─ watchdog → neutral       │
                                     └──────────────────────────────┘
```

- **One file.** `tilt_controller.py` serves the phone page (embedded as a string) and the WebSocket endpoint `/ws` on the same port.
- **Plain ES5 on the phone** (no `let`, arrow functions or modules), so a 2015-era browser can run it.
- **Why HTTPS?** Browsers only give motion-sensor data to secure pages. On first run the script makes a self-signed certificate for your PC's LAN IP with `cryptography` (`tilt_cert_<ip>.pem` / `tilt_key_<ip>.pem`, gitignored). If your IP changes it makes a new one.
- **Steering maths:** the phone reads `devicemotion` → `accelerationIncludingGravity`.
  - Steering angle = `atan2(g.x, g.y)` relative to a calibrated rest angle, so it works whichever way the phone is turned sideways.
  - Optional pitch = `atan2(g.z, hypot(g.x, g.y))` drives stick Y.
- **Done on the phone:** dead zone, steering range, smoothing (low-pass filter) and invert. Settings are saved in `localStorage`.
- **Protocol:** about every 16 ms the phone sends `{"x", "y", "lt", "rt", "buttons": [...]}`. The server rejects junk, clamps every number, drops NaN/Infinity and only accepts known button names.
- **Safety:**
  - The controller resets to neutral when the phone disconnects, and also if no message arrives for 0.5 s (e.g. the screen locks but the socket lingers).
  - If a second phone connects, it takes over and the first is ignored.

## Troubleshooting

- **"Missing package" even after `pip install`:** you probably have two Pythons (python.org and Microsoft Store), and `pip` installed into the other one. Use `python -m pip install ...`. The script checks its dependencies *before* printing the link and prints the exact command for the Python that's running it.
- **Phone times out:** check the server is still running, that both devices are on the same network, and the firewall rule above.
- **"No motion data yet":** the address must start with `https://`, and some browsers need motion access turned on in site settings.
- **Steering is backwards or too twitchy:** use **Settings** → Invert, Steering range, Dead zone and Smoothing.
- **"Could not create the virtual controller":** `vgamepad` needs Windows and the ViGEmBus driver. Use `--keys` instead.

## Don't expose it to the internet

This is meant for your local network only. Anyone who can reach the port can
control your virtual gamepad or press keys on your PC.

## Ideas

- Two-player mode (one virtual pad per phone).
- Analog pedals (how far up the pedal you press = how hard).
- A second phone as a live dashboard (Forza Data Out, BeamNG OutGauge).
