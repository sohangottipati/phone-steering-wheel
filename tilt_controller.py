#!/usr/bin/env python3
"""
Phone Steering Wheel for PC
===========================

Turns an (old) phone's motion sensor into a steering wheel for your PC.
The phone just opens a web page served by this script; no app to install.

    python tilt_controller.py           # virtual Xbox 360 controller (vgamepad + ViGEmBus, Windows)
    python tilt_controller.py --keys    # keyboard mode: A/D steer, W/S gas/brake (pynput)
    python tilt_controller.py --test    # print the phone's input only

Or download PhoneSteeringWheel.exe from the GitHub Releases page and
double-click it. On launch it checks GitHub for a newer release and can
update itself in place.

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
import subprocess
import sys
import time

__version__ = "1.0.0"  # must match the release tag (vX.Y.Z); CI checks this

GITHUB_REPO = "sohangottipati/phone-steering-wheel"
ZIP_ASSET = "PhoneSteeringWheel-windows.zip"
FROZEN = getattr(sys, "frozen", False)  # True when running as the packaged .exe
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_PORT = 8765


def data_dir():
    """Where generated files (the HTTPS certificate) live. Next to the script
    when run from source; a per-user folder for the packaged app, so it works
    even if the .exe sits somewhere read-only."""
    if not FROZEN:
        return HERE
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    path = os.path.join(base, "PhoneSteeringWheel")
    os.makedirs(path, exist_ok=True)
    return path


def ask(question, default=True):
    """Yes/no prompt. Returns the default when there's no one to ask."""
    if not sys.stdin or not sys.stdin.isatty():
        return default
    try:
        answer = input(question).strip().lower()
    except EOFError:
        return default
    if not answer:
        return default
    return answer.startswith("y")

# Every value the phone sends is checked against these.
BUTTONS = ("A", "B", "X", "Y", "LB", "RB", "START", "BACK")
WATCHDOG_SECONDS = 0.5  # no message for this long -> controller goes neutral


# ---------------------------------------------------------------------------
# Dependency check (runs BEFORE the link is printed, so a missing package
# fails loudly instead of the phone just timing out).
# ---------------------------------------------------------------------------

def check_dependencies(mode):
    if FROZEN:  # everything is bundled into the .exe
        return
    needed = ["aiohttp", "cryptography"]
    if mode == "gamepad":
        needed.append("vgamepad")
    elif mode == "keys":
        needed.append("pynput")
    missing = [m for m in needed if importlib.util.find_spec(m) is None]
    if missing:
        print("Missing Python package(s): " + ", ".join(missing))
        print("Install them into THIS Python with:")
        print("    \"%s\" -m pip install %s" % (sys.executable, " ".join(missing)))
        print("(Using 'python -m pip' avoids installing into a different Python"
              " than the one running this script.)")
        sys.exit(1)


# ---------------------------------------------------------------------------
# Update check. On launch, ask GitHub for the latest release. If it's newer:
#   - packaged app: download the new zip, check its SHA-256, and let the
#     new copy replace this one (see install_update / finish_update).
#   - running from source: say so and point at the release page.
# Any network problem just prints a note; the app still starts.
# ---------------------------------------------------------------------------

def parse_version(text):
    """'v1.2.3' -> (1, 2, 3). Anything after the digits of a part is ignored."""
    parts = []
    for piece in str(text).strip().lstrip("vV").split(".")[:3]:
        digits = ""
        for ch in piece:
            if not ch.isdigit():
                break
            digits += ch
        parts.append(int(digits or 0))
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def fetch_latest_release(timeout=4):
    import urllib.request
    req = urllib.request.Request(
        "https://api.github.com/repos/%s/releases/latest" % GITHUB_REPO,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "PhoneSteeringWheel/%s" % __version__,
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def download_asset(asset, dest):
    """Download a release asset to dest, verifying size and SHA-256 (GitHub
    publishes a digest for every release asset)."""
    import hashlib
    import urllib.request
    url = asset["browser_download_url"]
    expected_size = asset.get("size")
    digest = asset.get("digest") or ""
    expected_sha = digest.split(":", 1)[1].lower() if digest.startswith("sha256:") else None

    req = urllib.request.Request(url, headers={"User-Agent": "PhoneSteeringWheel/%s" % __version__})
    sha = hashlib.sha256()
    done = 0
    with urllib.request.urlopen(req, timeout=30) as resp, open(dest, "wb") as out:
        while True:
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            out.write(chunk)
            sha.update(chunk)
            done += len(chunk)
            if expected_size:
                sys.stdout.write("\r  downloading... %d%%" % (done * 100 // expected_size))
                sys.stdout.flush()
    sys.stdout.write("\n")
    if expected_size and done != expected_size:
        raise IOError("download incomplete (%d of %d bytes)" % (done, expected_size))
    if expected_sha and sha.hexdigest() != expected_sha:
        raise IOError("download is corrupted (SHA-256 mismatch)")


APP_EXE = "PhoneSteeringWheel.exe"


def app_dir():
    return os.path.dirname(os.path.abspath(sys.executable))


def update_dir():
    return os.path.join(data_dir(), "update")


def launch(exe, args):
    env = dict(os.environ)
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"  # don't inherit this process's bundle state
    subprocess.Popen([exe] + args, env=env, cwd=os.path.dirname(exe))


def install_update(asset):
    """Download the new version's zip, unpack it to a staging folder and start
    it there with --finish-update. Windows locks a running app's files, so the
    NEW copy waits for this one to exit, then copies itself over the install."""
    import shutil
    import zipfile
    staging = update_dir()
    shutil.rmtree(staging, ignore_errors=True)
    os.makedirs(staging)
    zip_path = os.path.join(staging, "update.zip")
    download_asset(asset, zip_path)
    unpacked = os.path.join(staging, "app")
    with zipfile.ZipFile(zip_path) as z:
        for name in z.namelist():  # refuse anything that would escape the folder
            target = os.path.abspath(os.path.join(unpacked, name))
            if not target.startswith(os.path.abspath(unpacked) + os.sep):
                raise IOError("bad path in update: %s" % name)
        z.extractall(unpacked)
    new_exe = None
    for root, _dirs, files in os.walk(unpacked):
        if APP_EXE in files:
            new_exe = os.path.join(root, APP_EXE)
            break
    if new_exe is None:
        raise IOError("%s not found in the update" % APP_EXE)
    with open(new_exe, "rb") as f:
        if f.read(2) != b"MZ":
            raise IOError("update does not contain a Windows program")
    print("Installing the update...")
    launch(new_exe, ["--finish-update", app_dir(), "--"] + sys.argv[1:])
    sys.exit(0)


def finish_update(target_dir, passthrough):
    """Runs from the staging folder: copy this new version over the old
    install (retrying until the old copy has exited), then start it."""
    import shutil
    source = app_dir()
    deadline = time.time() + 60
    while True:
        try:
            shutil.copytree(source, target_dir, dirs_exist_ok=True)
            break
        except (OSError, shutil.Error) as e:
            if time.time() > deadline:
                print("Couldn't finish the update: %s" % e)
                print("Your old version is still in %s." % target_dir)
                print("You can also download the new version manually from")
                print("https://github.com/%s/releases/latest" % GITHUB_REPO)
                pause_before_exit()
                sys.exit(1)
            time.sleep(0.5)
    args = [a for a in passthrough if a != "--just-updated"]
    launch(os.path.join(target_dir, APP_EXE), args + ["--just-updated"])
    sys.exit(0)


def remove_staging_folder():
    """After an update, the old staging copy is no longer needed."""
    if FROZEN and os.path.isdir(update_dir()):
        here = os.path.abspath(app_dir())
        if not here.startswith(os.path.abspath(update_dir())):
            import shutil
            shutil.rmtree(update_dir(), ignore_errors=True)


def check_for_update():
    print("Checking for updates...", end=" ")
    sys.stdout.flush()
    try:
        release = fetch_latest_release()
    except Exception as e:
        if getattr(e, "code", None) == 404:
            print("no published release found. Starting anyway.")
        else:
            reason = getattr(e, "code", None) or getattr(e, "reason", None) or e
            print("couldn't reach GitHub (%s). Starting anyway." % reason)
        return
    latest = release.get("tag_name", "")
    if parse_version(latest) <= parse_version(__version__):
        print("you have the latest version (v%s)." % __version__)
        return

    page = release.get("html_url") or "https://github.com/%s/releases/latest" % GITHUB_REPO
    print("\n\n  A new version is available: %s (you have v%s)" % (latest, __version__))
    notes = (release.get("body") or "").strip().splitlines()
    for line in notes[:8]:
        print("    " + line)
    print()
    if not FROZEN:
        print("  Get it with 'git pull' or from: %s\n" % page)
        return
    asset = None
    for a in release.get("assets", []):
        if a.get("name") == ZIP_ASSET:
            asset = a
    if asset is None:
        print("  Download it from: %s\n" % page)
        return
    if not ask("  Update now? [Y/n] "):
        print()
        return
    try:
        install_update(asset)
    except Exception as e:
        print("  Update failed (%s). Starting the current version.\n" % e)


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


# ---------------------------------------------------------------------------
# Server
# ---------------------------------------------------------------------------

class Server:
    def __init__(self, output):
        self.output = output
        self.active = None      # the phone currently in control
        self.last_msg = 0.0
        self.neutral = True

    def go_neutral(self):
        if not self.neutral:
            self.output.reset()
            self.neutral = True

    async def index(self, request):
        from aiohttp import web
        return web.Response(text=PAGE, content_type="text/html",
                            headers={"Cache-Control": "no-store"})

    async def ws(self, request):
        from aiohttp import web, WSMsgType
        ws = web.WebSocketResponse(heartbeat=5.0, max_msg_size=1024)
        await ws.prepare(request)
        peer = request.remote
        if self.active is not None and not self.active.closed:
            print("\n[%s] took over from the previous phone" % peer)
            self.go_neutral()
        else:
            print("\n[%s] phone connected" % peer)
        self.active = ws
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT or ws is not self.active:
                    continue
                state = parse_state(msg.data)
                if state is None:
                    continue
                self.last_msg = time.monotonic()
                self.neutral = False
                self.output.apply(state)
        finally:
            if ws is self.active:
                self.active = None
                self.go_neutral()
                print("\n[%s] phone disconnected -> controller reset to neutral" % peer)
        return ws

    async def watchdog(self):
        while True:
            await asyncio.sleep(0.1)
            if not self.neutral and time.monotonic() - self.last_msg > WATCHDOG_SECONDS:
                self.go_neutral()


async def run(args, output):
    from aiohttp import web

    server = Server(output)
    app = web.Application()
    app.router.add_get("/", server.index)
    app.router.add_get("/ws", server.ws)

    ip = lan_ip()
    cert_path, key_path = ensure_cert(ip)
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.load_cert_chain(cert_path, key_path)

    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, args.host, args.port, ssl_context=ctx)
    await site.start()

    output.start()
    watchdog = asyncio.get_running_loop().create_task(server.watchdog())

    print("=" * 60)
    print(" Phone Steering Wheel  |  output: %s" % output.name)
    print("=" * 60)
    print(" On your phone (same Wi-Fi), open:")
    print()
    print("     https://%s:%d" % (ip, args.port))
    print()
    print(" The first time, accept the certificate warning")
    print(" (Advanced -> Proceed). Ctrl+C here to quit.")
    print("=" * 60)
    try:
        await asyncio.Event().wait()
    finally:
        watchdog.cancel()
        output.stop()
        await runner.cleanup()


def pause_before_exit():
    """A double-clicked app's window would vanish before you can read it."""
    if FROZEN and sys.stdin and sys.stdin.isatty():
        try:
            input("\nPress Enter to close.")
        except EOFError:
            pass


def choose_mode():
    print()
    print("How should the phone control this PC?")
    print("  1) Virtual Xbox controller  (best for racing games)")
    print("  2) Keyboard                 (A/D steer, W/S gas/brake)")
    print("  3) Test                     (just show the phone's input)")
    if not sys.stdin or not sys.stdin.isatty():
        return "gamepad"
    while True:
        try:
            choice = input("Choose 1-3 [1]: ").strip() or "1"
        except EOFError:
            return "gamepad"
        if choice in ("1", "2", "3"):
            return {"1": "gamepad", "2": "keys", "3": "test"}[choice]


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


def make_gamepad():
    """Create the virtual pad. If the ViGEmBus driver is missing, offer to
    install it, then fall back to keyboard mode if that's not possible."""
    try:
        return GamepadOutput()
    except Exception as e:
        print("\nCould not create the virtual Xbox controller: %s" % e)
    if sys.platform != "win32":
        print("The virtual controller only works on Windows.")
    else:
        msi = vigembus_installer()
        print("It needs the free ViGEmBus driver (https://github.com/nefarius/ViGEmBus).")
        if msi and ask("Install the driver now? [Y/n] "):
            subprocess.call(["msiexec", "/i", msi])
            try:
                return GamepadOutput()
            except Exception as e:
                print("Still couldn't create it (%s). You may need to restart your PC." % e)
    if ask("Use keyboard mode instead? [Y/n] "):
        return KeysOutput()
    pause_before_exit()
    sys.exit(1)


def selftest():
    """Used by the release build to prove the packaged app is complete."""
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
                print("vgamepad loads (ViGEmBus driver not installed here)")
            elif "TARGET_NOT_PLUGGED_IN" in str(e):
                # Cloud build machines have the driver but can't plug in devices.
                print("vgamepad reached the ViGEmBus driver (this machine can't plug in devices)")
            else:
                raise
        else:
            pad.apply({"x": 0.5, "y": 0.0, "lt": 0.0, "rt": 1.0, "buttons": frozenset(["A"])})
            pad.reset()
            print("virtual Xbox controller created and driven OK")
    ensure_cert("127.0.0.1")
    assert parse_version("v1.10.0") > parse_version("1.9.9")
    print("selftest ok (v%s)" % __version__)


def main():
    p = argparse.ArgumentParser(description="Use your phone as a tilt steering wheel for your PC.")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--gamepad", action="store_true", help="virtual Xbox 360 controller (the default)")
    mode.add_argument("--keys", action="store_true", help="keyboard mode (A/D/W/S) instead of a virtual gamepad")
    mode.add_argument("--test", action="store_true", help="just print the phone's input")
    p.add_argument("--port", type=int, default=DEFAULT_PORT, help="port to serve on (default %d)" % DEFAULT_PORT)
    p.add_argument("--host", default="0.0.0.0", help="address to bind (default 0.0.0.0)")
    p.add_argument("--no-update-check", action="store_true", help="don't check GitHub for a newer version")
    p.add_argument("--version", action="version", version="Phone Steering Wheel v%s" % __version__)
    p.add_argument("--selftest", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--just-updated", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--finish-update", metavar="DIR", help=argparse.SUPPRESS)
    p.add_argument("rest", nargs=argparse.REMAINDER, help=argparse.SUPPRESS)
    args = p.parse_args()

    if args.finish_update:
        rest = args.rest[1:] if args.rest[:1] == ["--"] else args.rest
        finish_update(args.finish_update, rest)
    if args.selftest:
        selftest()
        return

    print("Phone Steering Wheel v%s" % __version__)
    remove_staging_folder()
    if args.just_updated:
        print("Updated to v%s." % __version__)
    elif not args.no_update_check:
        check_for_update()

    if args.test:
        mode_name = "test"
    elif args.keys:
        mode_name = "keys"
    elif args.gamepad or not FROZEN:
        mode_name = "gamepad"
    else:
        mode_name = choose_mode()  # double-clicked app: ask
    check_dependencies(mode_name)

    if mode_name == "gamepad":
        if FROZEN:
            output = make_gamepad()
        else:
            try:
                output = GamepadOutput()
            except Exception as e:  # ViGEmBus driver missing, not Windows, ...
                print("Could not create the virtual controller: %s" % e)
                print("vgamepad needs Windows and the ViGEmBus driver (installed with vgamepad).")
                print("Try --keys for keyboard mode, or --test to just see the input.")
                sys.exit(1)
    elif mode_name == "keys":
        output = KeysOutput()
    else:
        output = TestOutput()

    try:
        asyncio.run(run(args, output))
    except KeyboardInterrupt:
        print("\nBye.")
    except OSError as e:
        print("\nCould not start the server: %s" % e)
        print("Is something else already using port %d? Try --port." % args.port)
        pause_before_exit()
        sys.exit(1)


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
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        import traceback
        traceback.print_exc()
        pause_before_exit()
        sys.exit(1)
