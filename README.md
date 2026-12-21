# Phone Steering Wheel for PC

Turn an old phone into a tilt steering wheel for PC racing games, over Wi-Fi.
The phone's motion sensor steers, and big on-screen pedals and buttons do the rest.
Your PC sees a **virtual Xbox 360 controller** (or keyboard presses).

There's no app to install on the phone. It opens a web page that the PC serves.
It was built for two LG phones stuck on **Android 5.1.1**, too old for modern
apps, but any phone with a browser and a motion sensor works.

![phone page](docs/phone-page.png)

## Download (Windows)

1. Download **`PhoneSteeringWheel-windows.zip`** from the
   [latest release](https://github.com/sohangottipati/phone-steering-wheel/releases/latest).
2. Unzip it anywhere (e.g. `Documents\PhoneSteeringWheel`) and double-click **`PhoneSteeringWheel.exe`**.
3. Pick a mode: **1** virtual Xbox controller, **2** keyboard or **3** test. The first time you
   pick the controller, it offers to install the free ViGEmBus driver it needs.

**No need to re-download for new versions.** Every time it starts, the app checks GitHub
for a newer release. If there is one, it shows what changed and asks *Update now?*. Say
yes and it downloads the new version, checks its SHA-256 against the one GitHub publishes,
replaces itself and restarts. If GitHub can't be reached, it just starts as normal. Skip
the check with `--no-update-check`.

## Run from source (any OS)

```
python -m pip install -r requirements.txt
python tilt_controller.py
```

From source, the update check only tells you a new version exists (`git pull` to get it).

## Using it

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

Other options: `--port 8765`, `--host 0.0.0.0`, `--no-update-check`, `--version`.
The app takes the same options, e.g. a shortcut to `PhoneSteeringWheel.exe --keys`.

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
- **"Couldn't finish the update":** something kept the old files busy (e.g. a second copy
  of the app was open). Your old version still works; download the zip manually.
- **Steering is backwards or too twitchy:** use **Settings** → Invert, Steering range, Dead zone and Smoothing.
- **"Could not create the virtual controller":** `vgamepad` needs Windows and the ViGEmBus driver. Use `--keys` instead.

## Windows SmartScreen and antivirus

Windows may show **"Windows protected your PC"** the first time you run the app. That's
SmartScreen saying the app isn't code-signed yet, not that a virus was found. Click
**More info → Run anyway**.

The release build is set up to keep false virus alarms (common with Python apps
packaged by PyInstaller) unlikely:

- PyInstaller's launcher is **compiled fresh** on every build instead of using the shared
  prebuilt one that antivirus engines often flag.
- The app is a normal **folder** (no self-extracting single `.exe`) and is **not UPX-packed**.
- The `.exe` has proper **version info** (name, publisher, version).
- Every build is **scanned with Microsoft Defender** in CI, and a release is blocked if it's flagged.
- Updates are verified against GitHub's **SHA-256** before they're installed.

If Defender or another antivirus still flags it, please
[submit the file to Microsoft as a false positive](https://www.microsoft.com/wdsi/filesubmission)
(choose *Software developer* / *Incorrectly detected*) and open an issue here.

### Code signing (removes the SmartScreen warning)

Only signing the app removes the warning for good. The workflow has a signing step for
[Microsoft Trusted Signing](https://learn.microsoft.com/azure/trusted-signing/) (about
$10/month) that turns on once these are set in the repo's
**Settings → Secrets and variables → Actions**:

| kind | name |
|---|---|
| variable | `TRUSTED_SIGNING_ACCOUNT`, `TRUSTED_SIGNING_PROFILE`, `TRUSTED_SIGNING_ENDPOINT` (e.g. `https://eus.codesigning.azure.net/`) |
| secret | `AZURE_TENANT_ID`, `AZURE_CLIENT_ID`, `AZURE_CLIENT_SECRET` |

## Releasing a new version

1. Bump `__version__` in `tilt_controller.py` (e.g. `"1.0.1"`).
2. Commit, then tag and push:
   ```
   git tag v1.0.1
   git push origin main v1.0.1
   ```
3. GitHub Actions builds, self-tests, scans, (signs) and publishes the release with
   `PhoneSteeringWheel-windows.zip`. Running apps pick it up the next time they start.

The build refuses a tag that doesn't match `__version__`, so an app can't get stuck
re-installing the same update.

## Don't expose it to the internet

This is meant for your local network only. Anyone who can reach the port can
control your virtual gamepad or press keys on your PC.

## Ideas

- Two-player mode (one virtual pad per phone).
- Analog pedals (how far up the pedal you press = how hard).
- A second phone as a live dashboard (Forza Data Out, BeamNG OutGauge).
