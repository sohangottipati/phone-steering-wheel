# Phone Steering Wheel for PC

Turn an old phone into a tilt steering wheel for PC racing games, over Wi-Fi.
Tilt to steer, and press the big on-screen pedals and buttons for the rest.
Your PC sees a **virtual Xbox 360 controller** (or keyboard presses).

There's no app to install on the phone. It opens a web page that the PC serves.
It was built for two LG phones stuck on **Android 5.1.1**, too old for modern
apps, but any phone with a browser and a motion sensor works.

![the window app](docs/app.png)

## Download (Windows)

1. Download **[PhoneSteeringWheelSetup.exe](https://github.com/sohangottipati/phone-steering-wheel/releases/latest/download/PhoneSteeringWheelSetup.exe)**
   (also on [sohan.website/wheel/download](https://sohan.website/wheel/download)) and run it.
   It installs for your user only, with no admin rights needed, and adds Phone Steering Wheel to the Start menu.
2. Leave **Install the controller driver** ticked. That's [ViGEmBus](https://github.com/nefarius/ViGEmBus),
   the free driver that makes the virtual Xbox controller. Windows asks for permission once.
3. Phone Steering Wheel opens. When **Windows Firewall** asks, allow it on **Private networks**.
4. On the phone (same Wi-Fi), **scan the QR code** in the window, or type the address shown under it.
5. The first time, the phone shows a certificate warning: tap **Advanced → Proceed**. (See *Why HTTPS?* below.)
6. Hold the phone sideways like a wheel and tap **Start**. Tap **Center** any time to re-zero.

**"Windows protected your PC"?** Click **More info → Run anyway**. The installer isn't code-signed yet.

**Updates are automatic.** Every time it opens, the app checks GitHub for a newer release. If there is one, it
shows what changed and offers **Update now**: it downloads the new installer, checks its SHA-256 against the one
GitHub publishes, installs it quietly and reopens. Your settings stay.

## The window

- **Connect your phone:** the QR code, the address to type, and the steps above.
- **Mode:** one click to switch. The phone reconnects by itself, and the choice is remembered.

  | Phone | Xbox controller | Keyboard | Test |
  |---|---|---|---|
  | Tilt | left stick X | A / D, tapped faster the further you tilt | nothing sent |
  | Gas / Brake | right / left trigger | W / S | nothing sent |
  | A B X Y | A B X Y | Space, E, Q, R | nothing sent |
  | LB RB | LB RB | Z, X | nothing sent |
  | START BACK | Start, Back | Esc, Tab | nothing sent |

  If the controller driver is missing, the Mode card says so and offers **Install driver** or **Use keyboard instead**.
- **Live from your phone:** the wheel turns, the pedals fill and the buttons light up as you use the phone.
  Handy for checking it works before you open a game.
- **Settings:** **Start with Windows** (opens minimized), **Stop / Start**.
- **Activity:** phones connecting and disconnecting, mode changes, updates.

On the phone, **Settings** changes the steering range, dead zone and smoothing, inverts steering, or makes
tilting forward and back move the stick up and down. The phone remembers them.

## How it works

```
 Phone (browser)                          PC (Phone Steering Wheel)
 ┌───────────────────┐   WebSocket   ┌──────────────────────────────┐
 │ HTML/JS page      │ ────────────► │ HTTPS server (self-signed)   │
 │ (served by PC)    │  ~60 msg/sec  │  ├─ validate + clamp input   │
 │ devicemotion +    │   Wi-Fi/LAN   │  ├─ vgamepad → virtual Xbox  │
 │ touch pedals      │               │  ├─ or pynput → A/D/W/S      │
 └───────────────────┘               │  └─ watchdog → neutral       │
                                     └──────────────────────────────┘
```

- **Files:**
  - `Phone Steering Wheel.pyw` is the window app (tkinter, styled like [Phone Deck](https://github.com/sohangottipati/phone-deck)).
  - `tilt_controller.py` is the engine. It serves the phone page (embedded as a string) and the WebSocket `/ws` on one port, 8765. It also runs on its own in a terminal.
  - `updater.py` is the update check.
- **Plain ES5 on the phone** (no `let`, arrow functions or modules), so a 2015-era browser can run it.
- **Why HTTPS?** Browsers only give motion-sensor data to secure pages. The app makes a self-signed certificate
  for your PC's address with `cryptography`, and makes a new one if the address changes.
- **Steering maths:** the phone reads `devicemotion` → `accelerationIncludingGravity`.
  - Steering angle = `atan2(g.x, g.y)` relative to a calibrated rest angle, so it works whichever way the phone is turned sideways.
  - Optional pitch = `atan2(g.z, hypot(g.x, g.y))` drives stick Y.
- **Done on the phone:** dead zone, steering range, smoothing (low-pass filter) and invert, saved in `localStorage`.
- **Protocol:** about every 16 ms the phone sends `{"x", "y", "lt", "rt", "buttons": [...]}`. The PC rejects junk,
  clamps every number, drops NaN/Infinity and only accepts known button names.
- **Safety:**
  - The controller goes back to neutral when the phone disconnects, and also if no message arrives for 0.5 s (e.g. the screen locks).
  - If a second phone connects, it takes over and the first is ignored.

## Troubleshooting

- **The phone can't connect:** same Wi-Fi? Firewall allowed on Private networks? Your Wi-Fi set to *Private* in
  Windows? The window says *Waiting for your phone*? The address must start with `https://`.
- **"No motion data yet" on the phone:** the address must start with `https://` and you need to have accepted the
  certificate. Some browsers also need motion access turned on in site settings.
- **"Controller driver needed":** click **Install driver** in the window. If it still says so, restart your PC.
  Keyboard mode works without the driver.
- **"Port 8765 is already in use":** Phone Steering Wheel is already open, maybe minimized or started with Windows.
- **Steering is backwards or twitchy:** tap **Settings** on the phone: Invert, Steering range, Dead zone, Smoothing.
- **It worked yesterday, not today:** your router may have given the PC a new address. Scan the new QR code.

## Windows SmartScreen and antivirus

The release build is set up to keep false virus alarms (common with Python apps) unlikely:

- PyInstaller's launcher is **compiled fresh** on every build instead of using the shared prebuilt one that
  antivirus engines often flag. The build fails if it matches the stock one.
- The app is a normal **installed folder**, not a self-extracting single `.exe`.
- The `.exe` and the installer have proper **version info** and an icon.
- Every build is **scanned with Microsoft Defender**, then **installed, started and uninstalled** in CI.
- Updates are verified against GitHub's **SHA-256** before they're installed.

If Defender or another antivirus still flags it, please
[submit it to Microsoft as a false positive](https://www.microsoft.com/wdsi/filesubmission) and open an issue here.

Only code signing removes the SmartScreen warning. The workflow signs release builds with
[SignPath](https://signpath.org/) (free for open-source projects) once it's set up. See [CODE_SIGNING.md](CODE_SIGNING.md).

## Run from source (any OS)

```
python -m pip install -r requirements.txt
python "Phone Steering Wheel.pyw"
```

If you prefer a terminal: `python tilt_controller.py` (add `--keys` or `--test`). From source, the update check only
tells you a new version exists. On Mac and Linux, use Keyboard or Test mode: the virtual Xbox controller is Windows-only.

## Building and releasing

- **Release:** on GitHub, **Releases → Draft a new release**, type a new tag like `v1.2.0`, **Publish**. GitHub Actions
  stamps that version into the app, builds, tests, scans (and signs) it, and attaches `PhoneSteeringWheelSetup.exe` to
  the release. Installed apps offer the update the next time they open. There's no version number to edit by hand.
- **Every push** to `main` builds and tests the installer too. Download it from the run's *Artifacts*.
- **Local build** (Windows): double-click `build_exe.bat`. It needs Python, and [Inno Setup 6](https://jrsoftware.org/isdl.php) for the installer.
- `python packaging/make_icon.py` redraws `icon.ico`.

## Don't expose it to the internet

This is meant for your local network only. Anyone who can reach the port can
control your virtual gamepad or press keys on your PC.

## Ideas

- Two-player mode (one virtual pad per phone).
- Analog pedals (how far up the pedal you press = how hard).
- A second phone as a live dashboard (Forza Data Out, BeamNG OutGauge).
