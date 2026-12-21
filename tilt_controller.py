#!/usr/bin/env python3
"""
Phone Steering Wheel: the engine.

Turns an (old) phone's motion sensor into a steering wheel for your PC. The
phone opens a web page this serves; no app to install on the phone.

Most people use the window app ("Phone Steering Wheel.pyw", installed by
PhoneSteeringWheelSetup.exe). This file is the engine it runs, and also works
on its own from a terminal:

    python tilt_controller.py           # virtual Xbox 360 controller (vgamepad + ViGEmBus, Windows)
    python tilt_controller.py --keys    # keyboard mode: A/D steer, W/S gas/brake (pynput)
    python tilt_controller.py --test    # print the phone's input only

The page is served over HTTPS with an auto-generated self-signed certificate,
because browsers only hand out motion-sensor data to secure pages. Accept the
certificate warning on the phone once.
"""

import argparse
import asyncio
import datetime
import importlib.util
import ipaddress
import json
import math
import os
import socket
import ssl
import sys
import threading
import time

VERSION = "1.1.0"  # release builds set this from the release tag (packaging/stamp_version.py)

APP_NAME = "Phone Steering Wheel"
GITHUB_REPO = "sohangottipati/phone-steering-wheel"
FROZEN = getattr(sys, "frozen", False)  # True when running as the packaged app
HERE = os.path.dirname(os.path.abspath(__file__))
# Files bundled with the app (icon); next to this file when run from source.
BUNDLE = getattr(sys, "_MEIPASS", HERE)
DEFAULT_PORT = 8765

# Every value the phone sends is checked against these.
BUTTONS = ("A", "B", "X", "Y", "LB", "RB", "START", "BACK")
WATCHDOG_SECONDS = 0.5  # no message for this long -> controller goes neutral


def data_dir():
    """Where generated files (HTTPS certificate, settings) live: next to the
    script when run from source, %LOCALAPPDATA%\\PhoneSteeringWheel when installed."""
    if not FROZEN:
        return HERE
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    path = os.path.join(base, "PhoneSteeringWheel")
    os.makedirs(path, exist_ok=True)
    return path


def missing_packages(mode):
    """Python packages this mode needs that aren't installed (always none when packaged)."""
    if FROZEN:
        return []
    needed = ["aiohttp", "cryptography"]
    if mode == "gamepad":
        needed.append("vgamepad")
    elif mode == "keys":
        needed.append("pynput")
    return [m for m in needed if importlib.util.find_spec(m) is None]


# ---------------------------------------------------------------------------
# Networking helpers + self-signed certificate
# ---------------------------------------------------------------------------

def lan_ip():
    """Best guess at this PC's Wi-Fi/LAN address (no packets are sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def ensure_cert(ip):
    """Create (or reuse) a self-signed cert valid for this LAN IP."""
    tag = ip.replace(".", "-")
    cert_path = os.path.join(data_dir(), "tilt_cert_%s.pem" % tag)
    key_path = os.path.join(data_dir(), "tilt_key_%s.pem" % tag)
    if os.path.exists(cert_path) and os.path.exists(key_path):
        return cert_path, key_path

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Phone Steering Wheel (%s)" % ip)])
    now = datetime.datetime.now(datetime.timezone.utc)
    sans = [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    if ip != "127.0.0.1":
        sans.append(x509.IPAddress(ipaddress.ip_address(ip)))
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=3650))
        .add_extension(x509.SubjectAlternativeName(sans), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    with open(key_path, "wb") as f:
        f.write(key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ))
    with open(cert_path, "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
    return cert_path, key_path


# ---------------------------------------------------------------------------
# Input validation
# ---------------------------------------------------------------------------

NEUTRAL = {"x": 0.0, "y": 0.0, "lt": 0.0, "rt": 0.0, "buttons": frozenset()}


def _num(value, lo, hi):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0.0
    if math.isnan(v) or math.isinf(v):
        return 0.0
    return max(lo, min(hi, v))


def parse_state(raw):
    """Turn one WebSocket message into a clean state dict, or None if junk."""
    if len(raw) > 512:
        return None
    try:
        msg = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(msg, dict):
        return None
    btns = msg.get("buttons", [])
    if not isinstance(btns, list):
        btns = []
    return {
        "x": _num(msg.get("x"), -1.0, 1.0),
        "y": _num(msg.get("y"), -1.0, 1.0),
        "lt": _num(msg.get("lt"), 0.0, 1.0),
        "rt": _num(msg.get("rt"), 0.0, 1.0),
        "buttons": frozenset(b for b in btns[:len(BUTTONS)] if b in BUTTONS),
    }


# ---------------------------------------------------------------------------
# Outputs
# ---------------------------------------------------------------------------

class TestOutput:
    name = "test (print only)"

    def apply(self, s):
        bar_len = 21
        pos = int(round((s["x"] + 1) / 2 * (bar_len - 1)))
        bar = "".join("O" if i == pos else ("|" if i == bar_len // 2 else "-") for i in range(bar_len))
        line = "steer [%s] %+.2f  y %+.2f  brake %.2f  gas %.2f  %s" % (
            bar, s["x"], s["y"], s["lt"], s["rt"], " ".join(sorted(s["buttons"])) or "-")
        sys.stdout.write("\r" + line.ljust(100))
        sys.stdout.flush()

    def reset(self):
        self.apply(NEUTRAL)
        sys.stdout.write("\n")

    def start(self):
        pass

    def stop(self):
        pass


class GamepadOutput:
    name = "virtual Xbox 360 controller (vgamepad)"

    def __init__(self):
        import vgamepad as vg
        self.vg = vg
        self.pad = vg.VX360Gamepad()
        B = vg.XUSB_BUTTON
        self.map = {
            "A": B.XUSB_GAMEPAD_A,
            "B": B.XUSB_GAMEPAD_B,
            "X": B.XUSB_GAMEPAD_X,
            "Y": B.XUSB_GAMEPAD_Y,
            "LB": B.XUSB_GAMEPAD_LEFT_SHOULDER,
            "RB": B.XUSB_GAMEPAD_RIGHT_SHOULDER,
            "START": B.XUSB_GAMEPAD_START,
            "BACK": B.XUSB_GAMEPAD_BACK,
        }
        self.held = set()

    def apply(self, s):
        # Phone sends y positive = tilt forward; Xbox stick Y positive = up.
        self.pad.left_joystick_float(x_value_float=s["x"], y_value_float=-s["y"])
        self.pad.left_trigger_float(value_float=s["lt"])
        self.pad.right_trigger_float(value_float=s["rt"])
        for b in s["buttons"] - self.held:
            self.pad.press_button(button=self.map[b])
        for b in self.held - s["buttons"]:
            self.pad.release_button(button=self.map[b])
        self.held = set(s["buttons"])
        self.pad.update()

    def reset(self):
        self.pad.reset()
        self.pad.update()
        self.held = set()

    def start(self):
        pass

    def stop(self):
        self.reset()


class KeysOutput:
    """Keyboard mode. Partial steering is done PWM-style: the steer key is
    held for a fraction of each short cycle equal to how far you're turning."""

    name = "keyboard (A/D steer, W/S gas/brake)"
    PERIOD = 0.06  # seconds per PWM cycle
    PRESS_AT = 0.5  # gas/brake count as pressed above this

    def __init__(self):
        from pynput.keyboard import Controller, Key
        self.kb = Controller()
        self.button_keys = {
            "A": Key.space, "B": "e", "X": "q", "Y": "r",
            "LB": "z", "RB": "x", "START": Key.esc, "BACK": Key.tab,
        }
        self.state = dict(NEUTRAL)
        self.down = set()
        self.task = None

    def _set(self, key, pressed):
        if pressed and key not in self.down:
            self.kb.press(key)
            self.down.add(key)
        elif not pressed and key in self.down:
            self.kb.release(key)
            self.down.discard(key)

    def apply(self, s):
        self.state = s
        self._set("w", s["rt"] > self.PRESS_AT)
        self._set("s", s["lt"] > self.PRESS_AT)
        for name, key in self.button_keys.items():
            self._set(key, name in s["buttons"])

    async def _pwm(self):
        while True:
            x = self.state["x"]
            duty = min(1.0, abs(x))
            key, other = ("d", "a") if x > 0 else ("a", "d")
            self._set(other, False)
            if duty < 0.05:
                self._set(key, False)
                await asyncio.sleep(self.PERIOD)
            elif duty > 0.95:
                self._set(key, True)
                await asyncio.sleep(self.PERIOD)
            else:
                self._set(key, True)
                await asyncio.sleep(self.PERIOD * duty)
                self._set(key, False)
                await asyncio.sleep(self.PERIOD * (1 - duty))

    def start(self):
        self.task = asyncio.get_running_loop().create_task(self._pwm())

    def reset(self):
        self.state = dict(NEUTRAL)
        for key in list(self.down):
            self._set(key, False)

    def stop(self):
        if self.task:
            self.task.cancel()
        self.reset()



class SilentOutput:
    """Sends nothing anywhere: the window's test mode, which just shows the input."""
    name = "test (nothing sent to games)"

    def apply(self, s):
        pass

    def reset(self):
        pass

    def start(self):
        pass

    def stop(self):
        pass


# ---------------------------------------------------------------------------
# ViGEmBus driver (needed by the virtual Xbox controller)
# ---------------------------------------------------------------------------

def vgamepad_dir():
    """vgamepad's package folder, found WITHOUT importing it: importing
    vgamepad connects to the ViGEmBus driver and fails if it's missing."""
    if FROZEN and hasattr(sys, "_MEIPASS"):
        path = os.path.join(sys._MEIPASS, "vgamepad")
        return path if os.path.isdir(path) else None
    spec = importlib.util.find_spec("vgamepad")
    if spec and spec.submodule_search_locations:
        return list(spec.submodule_search_locations)[0]
    return None


def vigembus_installer():
    """The ViGEmBus driver installer that ships inside the vgamepad package."""
    base = vgamepad_dir()
    if not base:
        return None
    arch = "x64" if sys.maxsize > 2 ** 32 else "x86"
    msi = os.path.join(base, "win", "vigem", "install", arch, "ViGEmBusSetup_%s.msi" % arch)
    return msi if os.path.exists(msi) else None


def vigembus_installed():
    """True if the ViGEmBus driver service is registered (Windows only)."""
    if sys.platform != "win32":
        return False
    try:
        import winreg
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\ViGEmBus"))
        return True
    except OSError:
        return False


class DriverMissing(Exception):
    """The virtual controller needs the ViGEmBus driver, which isn't installed."""


def make_output(mode):
    """The output for a mode: 'gamepad', 'keys' or 'test' (silent).
    Raises DriverMissing if the controller can't be created for lack of ViGEmBus."""
    if mode == "keys":
        return KeysOutput()
    if mode == "test":
        return SilentOutput()
    try:
        return GamepadOutput()
    except Exception as e:
        if "BUS_NOT_FOUND" in str(e) or (sys.platform == "win32" and not vigembus_installed()):
            raise DriverMissing(str(e))
        raise


# ---------------------------------------------------------------------------
# Server. Runs on its own thread so a window (or a terminal) can drive it.
# ---------------------------------------------------------------------------

class WheelServer:
    """The HTTPS + WebSocket server.

    on_event(kind, data) is called from the server thread with:
      ("started", url)  ("clients", int)  ("log", str)  ("stopped", error_or_None)
    The latest input from the phone is always in .latest (read it any time).
    """

    def __init__(self, output, port=DEFAULT_PORT, host="0.0.0.0", on_event=None):
        self.output, self.port, self.host = output, port, host
        self.on_event = on_event or (lambda kind, data: None)
        self.ip = lan_ip()
        self.url = "https://%s:%d" % (self.ip, port)
        self.latest = dict(NEUTRAL)
        self.connected = False
        self.active = None      # the phone currently in control
        self.peers = set()
        self.last_msg = 0.0
        self.neutral = True
        self.loop = None
        self.thread = None
        self._halt = None

    # -- control (any thread)
    def start(self):
        self.thread = threading.Thread(target=self._run, name="phone-steering-wheel", daemon=True)
        self.thread.start()

    def stop(self):
        if self.loop and self._halt:
            try:
                self.loop.call_soon_threadsafe(self._halt.set)
            except RuntimeError:
                pass  # loop already closed
        if self.thread:
            self.thread.join(timeout=5)

    def run_forever(self):
        """Run on the calling thread until stopped (used by the terminal version)."""
        self._run()

    # -- internals (server thread)
    def _emit(self, kind, data=None):
        try:
            self.on_event(kind, data)
        except Exception:
            pass

    def _run(self):
        error = None
        try:
            asyncio.run(self._main())
        except OSError as e:
            if getattr(e, "errno", None) in (98, 10048) or "address already in use" in str(e).lower():
                error = "Port %d is already in use. Is Phone Steering Wheel already open?" % self.port
            else:
                error = "Could not start: %s" % e
        except Exception as e:
            error = "Could not start: %s" % e
        self._emit("stopped", error)

    def go_neutral(self):
        self.latest = dict(NEUTRAL)
        if not self.neutral:
            self.output.reset()
            self.neutral = True

    async def _main(self):
        from aiohttp import web
        self.loop = asyncio.get_running_loop()
        self._halt = asyncio.Event()

        app = web.Application()
        app.router.add_get("/", self._index)
        app.router.add_get("/ws", self._ws)

        cert_path, key_path = ensure_cert(self.ip)
        ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        ctx.load_cert_chain(cert_path, key_path)

        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        try:
            site = web.TCPSite(runner, self.host, self.port, ssl_context=ctx)
            await site.start()
            self.output.start()
            self._emit("started", self.url)
            while not self._halt.is_set():
                try:
                    await asyncio.wait_for(self._halt.wait(), 0.1)
                except asyncio.TimeoutError:
                    pass
                if not self.neutral and time.monotonic() - self.last_msg > WATCHDOG_SECONDS:
                    self.go_neutral()
        finally:
            for ws in list(self.peers):
                await ws.close()
            self.go_neutral()
            self.output.stop()
            await runner.cleanup()

    async def _index(self, request):
        from aiohttp import web
        return web.Response(text=PAGE, content_type="text/html", headers={"Cache-Control": "no-store"})

    async def _ws(self, request):
        from aiohttp import web, WSMsgType
        ws = web.WebSocketResponse(heartbeat=5.0, max_msg_size=1024)
        await ws.prepare(request)
        peer = request.remote
        self.peers.add(ws)
        if self.active is not None and not self.active.closed:
            self._emit("log", "Phone %s took over from the previous phone" % peer)
            self.go_neutral()
        else:
            self._emit("log", "Phone connected (%s)" % peer)
        self.active = ws
        self.connected = True
        self._emit("clients", len(self.peers))
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT or ws is not self.active:
                    continue
                state = parse_state(msg.data)
                if state is None:
                    continue
                self.last_msg = time.monotonic()
                self.neutral = False
                self.latest = state
                self.output.apply(state)
        finally:
            self.peers.discard(ws)
            if ws is self.active:
                self.active = None
                self.connected = False
                self.go_neutral()
                self._emit("log", "Phone disconnected (%s): controller back to neutral" % peer)
            self._emit("clients", len(self.peers))
        return ws


# ---------------------------------------------------------------------------
# Self-test (used by the release build on the packaged app)
# ---------------------------------------------------------------------------

def selftest(log=print):
    """Check that everything the app needs is bundled and loads. Raises on failure."""
    import aiohttp.web  # noqa: F401
    import cryptography.x509  # noqa: F401
    import pynput.keyboard  # noqa: F401
    import urllib.request  # noqa: F401
    if sys.platform == "win32":
        base = vgamepad_dir()
        assert base, "vgamepad missing from the bundle"
        arch = "x64" if sys.maxsize > 2 ** 32 else "x86"
        dll = os.path.join(base, "win", "vigem", "client", arch, "ViGEmClient.dll")
        assert os.path.exists(dll), "ViGEmClient.dll missing from the bundle"
        assert vigembus_installer(), "ViGEmBus installer missing from the bundle"
        # Create a real virtual controller. Without the driver, the only
        # acceptable failure is the driver's own "bus not found" error, which
        # still proves vgamepad's code and DLL are bundled and load.
        try:
            pad = GamepadOutput()
        except RuntimeError as e:
            if "BUS_NOT_FOUND" in str(e):
                log("vgamepad loads (ViGEmBus driver not installed here)")
            elif "TARGET_NOT_PLUGGED_IN" in str(e):
                # Cloud build machines have the driver but can't plug in devices.
                log("vgamepad reached the ViGEmBus driver (this machine can't plug in devices)")
            else:
                raise
        else:
            pad.apply({"x": 0.5, "y": 0.0, "lt": 0.0, "rt": 1.0, "buttons": frozenset(["A"])})
            pad.reset()
            log("virtual Xbox controller created and driven OK")
    ensure_cert("127.0.0.1")
    assert parse_state('{"x": 5, "buttons": ["A", "nope"]}')["x"] == 1.0
    log("selftest ok (v%s)" % VERSION)


# ---------------------------------------------------------------------------
# Terminal version
# ---------------------------------------------------------------------------

def main():
    p = argparse.ArgumentParser(description="Use your phone as a tilt steering wheel for your PC.")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--keys", action="store_true", help="keyboard mode (A/D/W/S) instead of a virtual gamepad")
    mode.add_argument("--test", action="store_true", help="just print the phone's input")
    p.add_argument("--port", type=int, default=DEFAULT_PORT, help="port to serve on (default %d)" % DEFAULT_PORT)
    p.add_argument("--host", default="0.0.0.0", help="address to bind (default 0.0.0.0)")
    p.add_argument("--no-update-check", action="store_true", help="don't check GitHub for a newer version")
    p.add_argument("--version", action="version", version="%s v%s" % (APP_NAME, VERSION))
    p.add_argument("--selftest", action="store_true", help=argparse.SUPPRESS)
    args = p.parse_args()

    if args.selftest:
        selftest()
        return

    mode_name = "test" if args.test else "keys" if args.keys else "gamepad"
    missing = missing_packages(mode_name)
    if missing:
        print("Missing Python package(s): " + ", ".join(missing))
        print("Install them into THIS Python with:")
        print("    \"%s\" -m pip install %s" % (sys.executable, " ".join(missing)))
        print("(Using 'python -m pip' avoids installing into a different Python than the one running this.)")
        sys.exit(1)

    print("%s v%s" % (APP_NAME, VERSION))
    if not args.no_update_check:
        import updater
        rel = updater.check()
        if rel:
            print("A new version is available: v%s. Get it with 'git pull' or from %s" % (rel["version"], rel["url"]))

    if mode_name == "test":
        output = TestOutput()
    else:
        try:
            output = make_output(mode_name)
        except DriverMissing:
            print("The virtual Xbox controller needs the free ViGEmBus driver.")
            msi = vigembus_installer()
            if msi:
                print("Install it from: %s" % msi)
            print("Or use --keys for keyboard mode.")
            sys.exit(1)

    def on_event(kind, data):
        if kind == "started":
            print("=" * 60)
            print(" %s  |  output: %s" % (APP_NAME, output.name))
            print("=" * 60)
            print(" On your phone (same Wi-Fi), open:\n")
            print("     %s\n" % data)
            print(" The first time, accept the certificate warning")
            print(" (Advanced -> Proceed). Ctrl+C here to quit.")
            print("=" * 60)
        elif kind == "log":
            print("\n" + data)
        elif kind == "stopped" and data:
            print("\n" + data)

    server = WheelServer(output, port=args.port, host=args.host, on_event=on_event)
    try:
        server.run_forever()
    except KeyboardInterrupt:
        print("\nBye.")


# ---------------------------------------------------------------------------
# Phone page. Plain ES5 only (no let/const, arrow functions, template strings
# or modules) so 2015-era browsers like Android 5's can run it.
# ---------------------------------------------------------------------------

PAGE = r"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no">
<meta name="mobile-web-app-capable" content="yes">
<title>Steering Wheel</title>
<style>
  * { box-sizing: border-box; -webkit-user-select: none; user-select: none;
      -webkit-tap-highlight-color: rgba(0,0,0,0); }
  html, body { margin: 0; height: 100%; overflow: hidden; background: #111; color: #eee;
      font-family: sans-serif; touch-action: none; }
  #app { position: absolute; top: 0; left: 0; right: 0; bottom: 0; }
  .pedal { position: absolute; top: 0; bottom: 0; width: 26%; display: -webkit-box; display: flex;
      -webkit-box-align: center; align-items: center; -webkit-box-pack: center; justify-content: center;
      font-size: 22px; font-weight: bold; letter-spacing: 2px; }
  #brake { left: 0; background: #3a1414; color: #f88; }
  #gas { right: 0; background: #143a1a; color: #8f8; }
  .pedal.on { filter: brightness(1.8); -webkit-filter: brightness(1.8); }
  #mid { position: absolute; top: 0; bottom: 0; left: 26%; right: 26%; text-align: center; padding: 6px; }
  #status { font-size: 13px; color: #aaa; height: 18px; }
  #status.ok { color: #6f6; }
  #status.bad { color: #f66; }
  #wheel { width: 120px; height: 120px; margin: 4px auto; border: 10px solid #555; border-radius: 50%;
      position: relative; }
  #wheel:after { content: ""; position: absolute; top: -10px; left: 50%; margin-left: -5px; width: 10px;
      height: 24px; background: #fc3; border-radius: 3px; }
  #bar { height: 8px; background: #333; margin: 4px 10%; position: relative; border-radius: 4px; }
  #dot { position: absolute; top: -3px; width: 14px; height: 14px; margin-left: -7px; left: 50%;
      background: #fc3; border-radius: 50%; }
  .row { margin: 6px 0; }
  .btn { display: inline-block; min-width: 44px; padding: 10px 8px; margin: 2px; border-radius: 8px;
      background: #2a2a2a; font-weight: bold; font-size: 15px; }
  .btn.on { background: #888; color: #000; }
  .small { font-size: 12px; padding: 8px 6px; min-width: 0; }
  #A { color: #6d6; } #B { color: #e55; } #X { color: #59f; } #Y { color: #ec3; }
  #overlay, #settings { position: absolute; top: 0; left: 0; right: 0; bottom: 0; background: rgba(0,0,0,0.92);
      padding: 16px; text-align: center; overflow: auto; }
  #settings { display: none; text-align: left; font-size: 15px; }
  #settings label { display: block; margin: 12px 0; }
  #settings input[type=range] { width: 100%; }
  .big { display: inline-block; padding: 16px 28px; font-size: 20px; background: #fc3; color: #000;
      border-radius: 10px; margin-top: 16px; font-weight: bold; }
  #hint { color: #aaa; font-size: 14px; margin-top: 12px; }
</style>
</head>
<body>
<div id="app">
  <div id="brake" class="pedal">BRAKE</div>
  <div id="gas" class="pedal">GAS</div>
  <div id="mid">
    <div id="status">connecting...</div>
    <div id="wheel"></div>
    <div id="bar"><div id="dot"></div></div>
    <div class="row">
      <span class="btn" id="X">X</span><span class="btn" id="Y">Y</span><span class="btn" id="A">A</span><span class="btn" id="B">B</span>
    </div>
    <div class="row">
      <span class="btn small" id="LB">LB</span><span class="btn small" id="RB">RB</span><span class="btn small" id="BACK">BACK</span><span class="btn small" id="START">START</span>
    </div>
    <div class="row">
      <span class="btn small" id="cal">Center</span><span class="btn small" id="gear">Settings</span>
    </div>
  </div>
</div>

<div id="overlay">
  <h2>Phone Steering Wheel</h2>
  <div>Hold the phone sideways like a wheel, then tap Start.</div>
  <div class="big" id="start">Start</div>
  <div id="hint"></div>
</div>

<div id="settings">
  <b>Settings</b> (saved on this phone)
  <label>Steering range: <span id="v_range"></span>&deg; of tilt = full lock
    <input type="range" id="s_range" min="10" max="90" step="1"></label>
  <label>Dead zone: <span id="v_dead"></span>&deg;
    <input type="range" id="s_dead" min="0" max="15" step="0.5"></label>
  <label>Smoothing: <span id="v_smooth"></span>
    <input type="range" id="s_smooth" min="0" max="0.95" step="0.05"></label>
  <label><input type="checkbox" id="s_invert"> Invert steering</label>
  <label><input type="checkbox" id="s_pitch"> Tilt forward/back moves stick Y</label>
  <label>Pitch range: <span id="v_prange"></span>&deg;
    <input type="range" id="s_prange" min="10" max="60" step="1"></label>
  <div class="big" id="close">Done</div>
</div>

<script>
(function () {
  var $ = function (id) { return document.getElementById(id); };

  // ----- settings -----
  var DEFAULTS = { range: 35, dead: 2, smooth: 0.5, invert: false, pitch: false, prange: 25 };
  var cfg = {};
  var saved = {};
  try { saved = JSON.parse(localStorage.getItem("tiltcfg") || "{}") || {}; } catch (e) {}
  for (var k in DEFAULTS) { cfg[k] = saved.hasOwnProperty(k) ? saved[k] : DEFAULTS[k]; }
  function saveCfg() { try { localStorage.setItem("tiltcfg", JSON.stringify(cfg)); } catch (e) {} }

  function bindRange(name) {
    var el = $("s_" + name), lab = $("v_" + name);
    el.value = cfg[name]; lab.innerHTML = cfg[name];
    el.oninput = el.onchange = function () { cfg[name] = parseFloat(el.value); lab.innerHTML = cfg[name]; saveCfg(); };
  }
  function bindCheck(name) {
    var el = $("s_" + name);
    el.checked = !!cfg[name];
    el.onchange = function () { cfg[name] = el.checked; saveCfg(); };
  }
  bindRange("range"); bindRange("dead"); bindRange("smooth"); bindRange("prange");
  bindCheck("invert"); bindCheck("pitch");

  // ----- sensor -> steering -----
  var DEG = 180 / Math.PI;
  var rawAngle = null, rawPitch = 0, restAngle = null, restPitch = 0;
  var steer = 0, pitch = 0, gotMotion = false;

  function wrap(a) { while (a > 180) a -= 360; while (a < -180) a += 360; return a; }
  function clamp(v, lo, hi) { return v < lo ? lo : (v > hi ? hi : v); }
  function shape(deg, dead, range) {
    var m = Math.abs(deg);
    if (m <= dead) return 0;
    var v = (m - dead) / Math.max(1, range - dead);
    return clamp(v, 0, 1) * (deg < 0 ? -1 : 1);
  }

  function onMotion(e) {
    var g = e.accelerationIncludingGravity;
    if (!g || g.x === null || g.y === null) return;
    gotMotion = true;
    var gz = g.z || 0;
    rawAngle = Math.atan2(g.x, g.y) * DEG;          // works whichever way it's turned sideways
    rawPitch = Math.atan2(gz, Math.sqrt(g.x * g.x + g.y * g.y)) * DEG;
    if (restAngle === null) calibrate();

    var target = shape(wrap(rawAngle - restAngle), cfg.dead, cfg.range);
    if (cfg.invert) target = -target;
    var a = 1 - cfg.smooth;                        // low-pass filter
    steer += a * (target - steer);

    var ptarget = cfg.pitch ? shape(rawPitch - restPitch, cfg.dead, cfg.prange) : 0;
    pitch += a * (ptarget - pitch);
  }

  function calibrate() {
    if (rawAngle === null) return;
    restAngle = rawAngle; restPitch = rawPitch; steer = 0; pitch = 0;
  }

  // ----- touch controls (multi-touch) -----
  var held = {};
  function hold(id, cls) {
    var el = $(id), touches = 0;
    function on(e) { e.preventDefault(); touches = e.touches ? countIn(e, el) : 1; set(); }
    function off(e) { e.preventDefault(); touches = e.touches ? countIn(e, el) : 0; set(); }
    function set() { held[id] = touches > 0; el.className = cls + (touches > 0 ? " on" : ""); }
    el.addEventListener("touchstart", on, false);
    el.addEventListener("touchend", off, false);
    el.addEventListener("touchcancel", off, false);
    el.addEventListener("mousedown", on, false);
    el.addEventListener("mouseup", off, false);
    el.addEventListener("mouseleave", off, false);
  }
  function countIn(e, el) {
    var n = 0;
    for (var i = 0; i < e.touches.length; i++) {
      var t = e.touches[i].target;
      while (t && t !== el) t = t.parentNode;
      if (t === el) n++;
    }
    return n;
  }
  var BTNS = ["A", "B", "X", "Y", "LB", "RB", "START", "BACK"];
  hold("brake", "pedal"); hold("gas", "pedal");
  for (var i = 0; i < BTNS.length; i++) {
    hold(BTNS[i], $(BTNS[i]).className);
  }

  function tap(id, fn) {
    var el = $(id);
    el.addEventListener("touchend", function (e) { e.preventDefault(); fn(); }, false);
    el.addEventListener("click", fn, false);
  }
  tap("cal", calibrate);
  tap("gear", function () { $("settings").style.display = "block"; });
  tap("close", function () { $("settings").style.display = "none"; });

  // ----- start (permission + fullscreen) -----
  var started = false;
  function begin() {
    if (started) return;
    function go() {
      started = true;
      window.addEventListener("devicemotion", onMotion, false);
      $("overlay").style.display = "none";
      var d = document.documentElement;
      var fs = d.requestFullscreen || d.webkitRequestFullscreen || d.mozRequestFullScreen;
      try { if (fs) fs.call(d); } catch (e) {}
      try { if (screen.orientation && screen.orientation.lock) screen.orientation.lock("landscape")["catch"](function () {}); } catch (e) {}
      setTimeout(function () {
        if (!gotMotion) {
          $("overlay").style.display = "block";
          $("hint").innerHTML = "No motion data yet. Make sure the address starts with https:// " +
            "and that this browser allows motion sensors.";
          started = false;
        }
      }, 2500);
    }
    if (window.DeviceMotionEvent && typeof DeviceMotionEvent.requestPermission === "function") {
      DeviceMotionEvent.requestPermission().then(function (r) {
        if (r === "granted") go(); else $("hint").innerHTML = "Motion permission was denied.";
      })["catch"](function (e) { $("hint").innerHTML = "Motion permission error: " + e; });
    } else {
      go();
    }
  }
  tap("start", begin);
  if (!window.DeviceMotionEvent) $("hint").innerHTML = "This browser has no motion sensor support.";
  if (location.protocol !== "https:") $("hint").innerHTML = "Open this page with https:// or the sensor won't work.";

  // ----- WebSocket -----
  var ws = null;
  function status(text, cls) { var s = $("status"); s.innerHTML = text; s.className = cls || ""; }
  function connect() {
    status("connecting...", "");
    try { ws = new WebSocket("wss://" + location.host + "/ws"); } catch (e) { setTimeout(connect, 1000); return; }
    ws.onopen = function () { status("connected", "ok"); };
    ws.onclose = function () { status("disconnected - retrying", "bad"); ws = null; setTimeout(connect, 1000); };
    ws.onerror = function () {};
  }
  connect();

  function round(v) { return Math.round(v * 1000) / 1000; }
  setInterval(function () {
    var b = [];
    for (var i = 0; i < BTNS.length; i++) if (held[BTNS[i]]) b.push(BTNS[i]);
    var x = started ? steer : 0, y = started ? pitch : 0;
    if (ws && ws.readyState === 1) {
      ws.send(JSON.stringify({ x: round(x), y: round(y), lt: held.brake ? 1 : 0, rt: held.gas ? 1 : 0, buttons: b }));
    }
    var t = "rotate(" + (x * 90) + "deg)";
    $("wheel").style.transform = t; $("wheel").style.webkitTransform = t;
    $("dot").style.left = (50 + x * 50) + "%";
  }, 16);
})();
</script>
</body>
</html>
"""


if __name__ == "__main__":
    main()
