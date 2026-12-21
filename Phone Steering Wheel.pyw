"""
Phone Steering Wheel: the window app. Double-click this file (or the
installed PhoneSteeringWheel.exe) and it starts the wheel server with no
terminal. It shows a QR code and link for the phone, which mode you're in
(Xbox controller, keyboard or test), and what the phone is doing live.
"""
import math
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
import time
import webbrowser
from tkinter import font as tkfont
from tkinter import messagebox

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tilt_controller as tc  # noqa: E402
import updater  # noqa: E402

APP_NAME = tc.APP_NAME
ICON_FILE = os.path.join(tc.BUNDLE, "icon.ico")
SETTINGS = os.path.join(tc.data_dir(), "settings.txt")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
VIGEM_PAGE = "https://github.com/nefarius/ViGEmBus/releases"

MODES = (
    ("gamepad", "Xbox controller", "Games see a real Xbox 360 controller. Best for racing games."),
    ("keys", "Keyboard", "Tilt taps A / D, the pedals press W / S. For games without controller support."),
    ("test", "Test", "Nothing is sent to games. Watch the preview to check your phone works."),
)

# Same palette as Phone Deck (and sohan.website/deck), so the two apps match.
BG, CARD, FIELD, EDGE, RAISED = "#0b0d10", "#151a21", "#0e1217", "#232b35", "#1f2630"
INK, SUB, MUTED = "#f0f3f5", "#8d99a8", "#5b6675"
ACCENT, ACCENT_HI, GOOD, BAD, WARN = "#3d8bfd", "#5aa2ff", "#30c46c", "#e5484d", "#f5a524"
if sys.platform == "win32":
    FONT, SEMI, MONO = "Segoe UI", "Segoe UI Semibold", "Consolas"
else:  # previews on Linux/macOS
    FONT, SEMI, MONO = "Inter", "Inter Semi Bold", "DejaVu Sans Mono"

# ---------------------------------------------------------------- settings + shortcuts
def load_settings():
    s = {"mode": "gamepad"}
    try:
        with open(SETTINGS) as f:
            for line in f:
                if "=" in line:
                    k, v = line.strip().split("=", 1)
                    s[k] = v
    except OSError:
        pass
    return s


def save_settings(s):
    with open(SETTINGS, "w") as f:
        for k, v in s.items():
            f.write(f"{k}={v}\n")


def launch_target():
    """(program, arguments) that start this app without a console window."""
    if getattr(sys, "frozen", False):
        return sys.executable, ""
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.exists(pyw):
        exe = pyw
    return exe, f'"{os.path.abspath(__file__)}"'


def startup_dir():
    return os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup")


def startup_link():
    return os.path.join(startup_dir(), f"{APP_NAME}.lnk")


def make_shortcut(where, extra_args=""):
    """Create a .lnk with PowerShell. where: 'desktop' or a full .lnk path."""
    target, args = launch_target()
    args = (args + " " + extra_args).strip()

    def q(s):
        return "'" + str(s).replace("'", "''") + "'"

    if where == "desktop":
        path_expr = f"(Join-Path ([Environment]::GetFolderPath('Desktop')) {q(APP_NAME + '.lnk')})"
    else:
        path_expr = q(where)
    icon = ICON_FILE if os.path.exists(ICON_FILE) else target
    ps = (
        f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut({path_expr});"
        f"$s.TargetPath={q(target)};$s.Arguments={q(args)};"
        f"$s.WorkingDirectory={q(os.path.dirname(os.path.abspath(sys.argv[0])))};"
        f"$s.IconLocation={q(icon)};$s.Description={q('Phone Steering Wheel: tilt your phone to steer')};$s.Save()"
    )
    r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                       capture_output=True, text=True, creationflags=NO_WINDOW)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or "PowerShell could not create the shortcut")


def open_path(path):
    if hasattr(os, "startfile"):
        os.startfile(path)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])


def clean_notes(text, limit=700):
    """Release notes (Markdown) as plain text for the update popup."""
    out, blank = [], False
    for line in (text or "").replace("\r", "").split("\n"):
        line = line.replace("**", "").replace("`", "").rstrip()
        if line.lstrip().startswith(("- ", "* ")):
            line = "\u2022  " + line.lstrip()[2:]
        if not line.strip():
            blank = bool(out)
            continue
        if blank:
            out.append("")
        out.append(line.lstrip("# "))
        blank = False
    text = "\n".join(out)
    if len(text) > limit:
        text = text[:limit].rsplit("\n", 1)[0] + "\n..."
    return text




# ---------------------------------------------------------------- drawing helpers
S = 1.0  # screen scale (1.0 at 96 dpi), set in main()


def px(n):
    return int(round(n * S))


def mix(a, b, t):
    """Blend two #rrggbb colors: t=0 gives a, t=1 gives b."""
    a, b = a.lstrip("#"), b.lstrip("#")
    ca = [int(a[i:i + 2], 16) for i in (0, 2, 4)]
    cb = [int(b[i:i + 2], 16) for i in (0, 2, 4)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(ca, cb))


def safe_color(c, default="#444444"):
    c = str(c).strip()
    if len(c) == 4 and c.startswith("#"):
        c = "#" + "".join(ch * 2 for ch in c[1:])
    try:
        int(c[1:], 16)
        return c.lower() if len(c) == 7 and c.startswith("#") else default
    except ValueError:
        return default


def text_on(color):
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    return "#10151b" if (0.299 * r + 0.587 * g + 0.114 * b) > 170 else "#ffffff"


def round_rect(canvas, x1, y1, x2, y2, r, **kw):
    """A rectangle with rounded corners (r up to half the height makes a pill)."""
    r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    steps = max(2, int(r / 2))
    pts = []
    for cx, cy, start in ((x2 - r, y1 + r, -90), (x2 - r, y2 - r, 0), (x1 + r, y2 - r, 90), (x1 + r, y1 + r, 180)):
        for i in range(steps + 1):
            a = math.radians(start + 90 * i / steps)
            pts += [cx + r * math.cos(a), cy + r * math.sin(a)]
    return canvas.create_polygon(pts, **kw)


# ---------------------------------------------------------------- motion
# Every animation in the window uses these. Durations in ms.
FRAME = 16
DUR_HOVER = 150      # hover color, press shrink
DUR_STATUS = 150     # status badge color
DUR_TOGGLE = 200     # switch knob moving in place
DUR_FLASH = 260      # a deck button fading back after a press
DUR_POPUP_IN = 200   # update popup fading in
DUR_POPUP_OUT = 150  # ...and out: shorter and quieter
PRESS_SCALE = 0.96
EASE = (0.25, 0.1, 0.25, 1)
EASE_OUT = (0.32, 0.72, 0, 1)
EASE_IN = (0.55, 0, 1, 0.45)
EASE_IN_OUT = (0.77, 0, 0.175, 1)
MOTION = True  # set in main(): off when Windows' "Animation effects" setting is off


def bezier(curve, t):
    """CSS cubic-bezier(x1, y1, x2, y2) at time fraction t."""
    x1, y1, x2, y2 = curve
    if t <= 0 or t >= 1:
        return min(1.0, max(0.0, t))

    def axis(a, b, s):
        return 3 * (1 - s) ** 2 * s * a + 3 * (1 - s) * s * s * b + s ** 3

    lo, hi, s = 0.0, 1.0, t
    for _ in range(20):  # bisection: x(s) is monotonic
        if axis(x1, x2, s) < t:
            lo = s
        else:
            hi = s
        s = (lo + hi) / 2
    return axis(y1, y2, s)


def motion_enabled():
    """False when the person turned animations off (Windows: Settings > Accessibility > Animation effects)."""
    if os.environ.get("PSW_REDUCED_MOTION") == "1":
        return False
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        on = ctypes.c_int(1)
        ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0)  # SPI_GETCLIENTAREAANIMATION
        return bool(on.value)
    except Exception:
        return True


class Tween:
    """One animated number. to() can be called mid-animation: it carries on from where it is."""

    def __init__(self, widget, value, on_frame):
        self.widget, self.value, self.on_frame, self.job = widget, float(value), on_frame, None

    def cancel(self):
        if self.job:
            try:
                self.widget.after_cancel(self.job)
            except tk.TclError:
                pass
            self.job = None

    def set(self, value):
        self.cancel()
        self.value = float(value)
        self.on_frame(self.value)

    def to(self, goal, dur, curve, done=None):
        self.cancel()
        start = self.value
        if not MOTION or dur <= 0 or start == goal:
            self.set(goal)
            if done:
                done()
            return
        t0 = time.perf_counter()

        def step():
            f = min(1.0, (time.perf_counter() - t0) * 1000 / dur)
            self.value = start + (goal - start) * bezier(curve, f)
            try:
                self.on_frame(self.value)
            except tk.TclError:  # widget destroyed mid-animation
                self.job = None
                return
            if f < 1:
                self.job = self.widget.after(FRAME, step)
            else:
                self.job = None
                if done:
                    done()
        step()


class Card(tk.Canvas):
    """A rounded panel. Put widgets in .inner. expand=True fills the height it's given."""

    def __init__(self, parent, fill=CARD, outline=EDGE, pad=16, radius=14, expand=False, fit_width=False):
        super().__init__(parent, bg=parent["bg"], highlightthickness=0, bd=0)
        self.fill, self.outline, self.pad, self.radius, self.expand = fill, outline, px(pad), px(radius), expand
        self.fit_width = fit_width
        self.inner = tk.Frame(self, bg=fill)
        self.win = self.create_window(self.pad, self.pad, window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", self._fit)
        self.bind("<Configure>", self._draw)

    def _fit(self, _e=None):
        if not self.expand:
            self.configure(height=self.inner.winfo_reqheight() + 2 * self.pad)
        if self.fit_width:
            self.configure(width=self.inner.winfo_reqwidth() + 2 * self.pad)

    def _draw(self, _e=None):
        w, h = self.winfo_width(), self.winfo_height()
        self.delete("bg")
        round_rect(self, 1, 1, w - 2, h - 2, self.radius, fill=self.fill, outline=self.outline, tags="bg")
        self.tag_lower("bg")
        self.itemconfigure(self.win, width=max(1, w - 2 * self.pad))
        if self.expand:
            self.itemconfigure(self.win, height=max(1, h - 2 * self.pad))

    def set_fill(self, fill):
        self.fill = fill
        self.inner.configure(bg=fill)
        for w in self.inner.winfo_children():
            try:
                w.configure(bg=fill)
            except tk.TclError:
                pass
        self._draw()


class Btn(tk.Canvas):
    """A rounded button. kind: primary, ghost, quiet, tab, tab-on."""
    STYLES = {
        "primary": (ACCENT, ACCENT_HI, "#ffffff"),
        "ghost": (RAISED, "#2a333f", INK),
        "quiet": (None, RAISED, SUB),
        "tab": (None, RAISED, SUB),
        "tab-on": ("#1c3557", "#22406a", "#cfe2ff"),
    }

    def __init__(self, parent, text, cmd, kind="ghost", small=False):
        self.bgc = parent["bg"]
        self.font = tkfont.Font(family=SEMI, size=9 if small else 10)
        self.small, self.cmd, self.text, self.kind = small, cmd, text, kind
        self.enabled = True
        super().__init__(parent, bg=self.bgc, highlightthickness=0, bd=0, cursor="hand2",
                         height=px(32 if small else 36))
        self.hov = Tween(self, 0, lambda v: self.draw())
        self.prs = Tween(self, 0, lambda v: self.draw())
        self.set_text(text)
        self.bind("<Enter>", lambda e: self.enabled and self.hov.to(1, DUR_HOVER, EASE))
        self.bind("<Leave>", lambda e: (self.hov.to(0, DUR_HOVER, EASE), self.prs.to(0, DUR_HOVER, EASE_OUT)))
        self.bind("<ButtonPress-1>", lambda e: self.enabled and self.prs.to(1, DUR_HOVER, EASE_OUT))
        self.bind("<ButtonRelease-1>", self._release)

    def set_text(self, text):
        self.text = text
        self.configure(width=self.font.measure(text) + px(22 if self.small else 30))
        self.draw()

    def set_enabled(self, on):
        self.enabled = on
        self.configure(cursor="hand2" if on else "arrow")
        if not on:
            self.hov.set(0)
            self.prs.set(0)
        self.draw()

    def _release(self, e):
        self.prs.to(0, DUR_HOVER, EASE_OUT)
        inside = 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height()
        if inside and self.enabled and self.cmd:
            self.cmd()

    def draw(self):
        base, hov, fg = self.STYLES[self.kind]
        fill = mix(base or self.bgc, hov, self.hov.value)
        w, h = int(self["width"]), int(self["height"])
        dx = w * (1 - PRESS_SCALE) / 2 * self.prs.value
        dy = h * (1 - PRESS_SCALE) / 2 * self.prs.value
        self.delete("all")
        round_rect(self, dx, dy, w - 1 - dx, h - 1 - dy, px(8 if self.small else 10), fill=fill, outline="")
        self.create_text(w / 2, h / 2, text=self.text, fill=fg if self.enabled else MUTED, font=self.font)


class Toggle(tk.Canvas):
    """An on/off switch bound to a BooleanVar; cmd runs after each flip."""

    def __init__(self, parent, var, cmd):
        self.var, self.cmd = var, cmd
        self.w, self.h = px(40), px(22)
        super().__init__(parent, width=self.w, height=self.h, bg=parent["bg"], highlightthickness=0,
                         bd=0, cursor="hand2")
        self.pos = Tween(self, 1.0 if var.get() else 0.0, lambda v: self.draw())
        self.draw()
        self.bind("<Button-1>", self.flip)

    def flip(self, _e=None):
        # The knob moves on this frame; the work (which can block for a moment, like restarting
        # the server) runs when it lands. Flipping back mid-way cancels the first run.
        self.var.set(not self.var.get())
        self.sync(done=self.cmd)

    def sync(self, done=None):
        self.pos.to(1.0 if self.var.get() else 0.0, DUR_TOGGLE, EASE_IN_OUT, done=done)

    def draw(self):
        self.delete("all")
        w, h, p, v = self.w, self.h, px(3), self.pos.value
        round_rect(self, 0, 0, w - 1, h - 1, h / 2, fill=mix("#2a323d", ACCENT, v), outline="")
        d = h - 2 * p
        x = p + (w - 2 * p - d) * v
        self.create_oval(x, p, x + d, p + d, fill="#ffffff", outline="")


class Pill(tk.Canvas):
    """The status badge: a colored dot and text on a tinted pill. Color changes fade."""

    def __init__(self, parent):
        self.font = tkfont.Font(family=SEMI, size=9)
        super().__init__(parent, bg=parent["bg"], highlightthickness=0, bd=0, height=px(28))
        self.text, self.old, self.new = "", SUB, SUB
        self.fade = Tween(self, 1, lambda v: self.draw())
        self.set("Starting...", SUB)

    def set(self, text, color):
        self.text = text
        self.configure(width=self.font.measure(text) + px(40))
        if color != self.new:
            self.old, self.new = mix(self.old, self.new, self.fade.value), color
            self.fade.value = 0
            self.fade.to(1, DUR_STATUS, EASE)
        else:
            self.draw()

    def draw(self):
        color = mix(self.old, self.new, self.fade.value)
        w, h = int(self["width"]), int(self["height"])
        self.delete("all")
        round_rect(self, 0, 0, w - 1, h - 1, h / 2, fill=mix(color, BG, 0.84), outline=mix(color, BG, 0.65))
        r = px(4)
        self.create_oval(px(14) - r, h / 2 - r, px(14) + r, h / 2 + r, fill=color, outline="")
        self.create_text(px(26), h / 2, text=self.text, fill=mix(color, "#ffffff", 0.35), font=self.font, anchor="w")



def qr_matrix(text):
    """The QR code for text as rows of booleans, or None if qrcode isn't installed."""
    try:
        import qrcode
    except ImportError:
        return None
    qr = qrcode.QRCode(border=0, error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(text)
    qr.make(fit=True)
    return qr.get_matrix()


class QRCode(tk.Canvas):
    """A QR code drawn as squares, white background so phone cameras read it."""

    def __init__(self, parent, size):
        self.size = size
        super().__init__(parent, width=size, height=size, bg=parent["bg"], highlightthickness=0, bd=0)

    def show(self, text):
        self.delete("all")
        m = qr_matrix(text) if text else None
        s = self.size
        round_rect(self, 0, 0, s - 1, s - 1, px(10), fill="#ffffff", outline="")
        if not m:
            self.create_text(s / 2, s / 2, text="QR code\nunavailable", fill=MUTED, font=(FONT, 9), justify="center")
            return
        quiet = px(10)
        cell = (s - 2 * quiet) / len(m)
        for y, row in enumerate(m):
            x = 0
            while x < len(row):  # merge runs of dark cells into one rectangle each
                if row[x]:
                    start = x
                    while x < len(row) and row[x]:
                        x += 1
                    self.create_rectangle(quiet + start * cell, quiet + y * cell, quiet + x * cell,
                                          quiet + (y + 1) * cell, fill="#0b0d10", outline="")
                else:
                    x += 1


class Live(tk.Canvas):
    """What the phone is doing right now: the wheel turning, the pedals and buttons."""
    CHIPS = (("A", GOOD), ("B", BAD), ("X", ACCENT), ("Y", WARN), ("LB", SUB), ("RB", SUB),
             ("BACK", SUB), ("START", SUB))

    def __init__(self, parent):
        super().__init__(parent, bg=parent["bg"], highlightthickness=0, bd=0)
        self.state, self.connected, self.message = dict(tc.NEUTRAL), False, ""
        self.small = tkfont.Font(family=SEMI, size=8)
        self.bind("<Configure>", lambda e: self.draw())

    def show(self, state, connected, message=""):
        if state == self.state and connected == self.connected and message == self.message:
            return
        self.state, self.connected, self.message = state, connected, message
        self.draw()

    def draw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 60 or h < 60:
            return
        s = self.state
        dim = 0.0 if self.connected else 0.55
        chip_h = px(26)
        area = h - chip_h - px(16)
        bar_w = px(26)
        # pedals: brake on the left, gas on the right, like on the phone
        for i, (label, val, color) in enumerate((("BRAKE", s["lt"], BAD), ("GAS", s["rt"], GOOD))):
            x = 0 if i == 0 else w - bar_w
            round_rect(self, x, 0, x + bar_w, area, px(8), fill=FIELD, outline=EDGE)
            fill_h = (area - px(4)) * val
            if fill_h > 1:
                round_rect(self, x + px(2), area - px(2) - fill_h, x + bar_w - px(2), area - px(2), px(6),
                           fill=mix(color, BG, dim), outline="")
            self.create_text(x if i == 0 else x + bar_w, area + px(10), text=label, fill=MUTED, font=self.small,
                             anchor="w" if i == 0 else "e")
        # the wheel
        cx, cy = w / 2, area / 2
        r = max(px(20), min((w - 2 * bar_w) / 2 - px(24), area / 2 - px(8)))
        ring = mix(ACCENT, BG, dim)
        self.create_oval(cx - r, cy - r, cx + r, cy + r, outline=ring, width=px(10))
        turn = s["x"] * 90  # full lock shown as a quarter turn
        for ang in (90, 210, 330):
            a = math.radians(ang + turn)
            self.create_line(cx, cy, cx + (r - px(4)) * math.cos(a), cy + (r - px(4)) * math.sin(a),
                             fill=ring, width=px(8))
        hub = px(14)
        self.create_oval(cx - hub, cy - hub, cx + hub, cy + hub, fill=mix(INK, BG, dim), outline="")
        a = math.radians(-90 + turn)
        mx, my = cx + r * math.cos(a), cy + r * math.sin(a)
        self.create_oval(mx - px(7), my - px(7), mx + px(7), my + px(7), fill=WARN, outline="")
        text = self.message or ("Steering %+d%%" % round(s["x"] * 100) if self.connected else "Waiting for your phone...")
        self.create_text(cx, cy + r + px(14), text=text, fill=INK if self.connected else SUB, font=(FONT, 9))
        # buttons
        n, gap = len(self.CHIPS), px(6)
        cw = min(px(52), (w - gap * (n - 1)) / n)
        x0 = (w - (cw * n + gap * (n - 1))) / 2
        y0 = h - chip_h
        for i, (name, color) in enumerate(self.CHIPS):
            on = name in s["buttons"]
            x = x0 + i * (cw + gap)
            round_rect(self, x, y0, x + cw, y0 + chip_h, px(7), fill=color if on else FIELD,
                       outline=color if on else EDGE)
            self.create_text(x + cw / 2, y0 + chip_h / 2, text=name, fill="#0b0d10" if on else SUB, font=self.small)


def draw_logo(canvas, size):
    round_rect(canvas, 0, 0, size - 1, size - 1, px(12), fill=CARD, outline=EDGE)
    c, r = size / 2, size * 0.3
    canvas.create_oval(c - r, c - r, c + r, c + r, outline=ACCENT, width=px(4))
    for ang in (90, 210, 330):
        a = math.radians(ang)
        canvas.create_line(c, c, c + r * math.cos(a), c + r * math.sin(a), fill=ACCENT, width=px(3))
    canvas.create_oval(c - px(4), c - px(4), c + px(4), c + px(4), fill=INK, outline="")
    canvas.create_rectangle(c - px(2), c - r - px(4), c + px(2), c - r + px(3), fill=WARN, outline="")


# ---------------------------------------------------------------- window
class App:
    def __init__(self, root):
        self.root = root
        self.events = queue.Queue()
        self.server = None
        self.settings = load_settings()
        if self.settings.get("mode") not in [m[0] for m in MODES]:
            self.settings["mode"] = "gamepad"
        self.mode = self.settings["mode"]
        self.active_mode = None      # what the server is really doing (test while the driver is missing)
        self.driver_missing = False  # controller mode chosen but ViGEmBus isn't installed
        self.driver_wait = None      # time we started waiting for the driver install
        self.clients = 0
        self.checking, self.checking_shown = False, None

        root.title(APP_NAME)
        root.configure(bg=BG)
        root.geometry(f"{px(940)}x{px(660)}")
        root.minsize(px(860), px(600))
        if os.path.exists(ICON_FILE):
            try:
                root.iconbitmap(ICON_FILE)
            except tk.TclError:
                pass
        root.protocol("WM_DELETE_WINDOW", self.quit)
        self.build()
        dark_title_bar(root)
        root.after(100, self.poll)
        root.after(33, self.frame)
        root.after(50, self.boot)
        if "--minimized" in sys.argv:
            root.iconify()

    # -- ui helpers
    def label(self, parent, text="", size=10, color=INK, bold=False, font=None, **kw):
        fam = font or (SEMI if bold else FONT)
        return tk.Label(parent, text=text, bg=parent["bg"], fg=color, font=(fam, size), **kw)

    def wrapping(self, parent, text, size=10, color=INK):
        """A label that wraps to whatever width it gets."""
        lbl = self.label(parent, text, size, color, anchor="w", justify="left")
        lbl.bind("<Configure>", lambda e: lbl.configure(wraplength=max(50, e.width - 4)))
        return lbl

    def eyebrow(self, parent, text):
        return self.label(parent, text.upper(), 8, SUB, bold=True)

    def button(self, parent, text, cmd, primary=False, kind=None, small=False):
        return Btn(parent, text, cmd, kind or ("primary" if primary else "ghost"), small)

    def build(self):
        r = self.root
        outer = tk.Frame(r, bg=BG)
        outer.pack(fill="both", expand=True, padx=px(22), pady=(px(18), px(16)))

        # header: logo, name, status, version
        head = tk.Frame(outer, bg=BG)
        head.pack(fill="x", pady=(0, px(16)))
        logo = tk.Canvas(head, width=px(44), height=px(44), bg=BG, highlightthickness=0)
        draw_logo(logo, px(44))
        logo.pack(side="left")
        names = tk.Frame(head, bg=BG)
        names.pack(side="left", padx=(px(12), 0))
        self.label(names, APP_NAME, 17, bold=True).pack(anchor="w")
        self.label(names, "Tilt your phone to steer", 9, SUB).pack(anchor="w")
        right = tk.Frame(head, bg=BG)
        right.pack(side="right")
        self.upd_btn = self.button(right, "Check for updates", lambda: self.check_updates(manual=True),
                                   kind="quiet", small=True)
        self.upd_btn.pack(side="right")
        self.label(right, f"v{tc.VERSION}", 9, MUTED).pack(side="right", padx=(0, px(4)))
        self.pill = Pill(right)
        self.pill.pack(side="right", padx=(0, px(14)))

        self.label(outer, "Phone can't connect? Use the same Wi-Fi, and allow Phone Steering Wheel through Windows "
                          "Firewall on Private networks.", 8, MUTED).pack(side="bottom", anchor="w", pady=(px(12), 0))
        body = tk.Frame(outer, bg=BG)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=11, uniform="col")
        body.columnconfigure(1, weight=9, uniform="col")
        body.rowconfigure(0, weight=1)
        left = tk.Frame(body, bg=BG)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, px(8)))
        rightc = tk.Frame(body, bg=BG)
        rightc.grid(row=0, column=1, sticky="nsew", padx=(px(8), 0))

        # connect card: QR code + steps
        c = Card(left, pad=18)
        c.pack(fill="x")
        ci = c.inner
        self.eyebrow(ci, "Connect your phone").pack(anchor="w", pady=(0, px(10)))
        row = tk.Frame(ci, bg=CARD)
        row.pack(fill="x")
        self.qr = QRCode(row, px(150))
        self.qr.pack(side="left", anchor="n")
        steps = tk.Frame(row, bg=CARD)
        steps.pack(side="left", fill="both", expand=True, padx=(px(16), 0))
        self.step(steps, "1", "Connect the phone to the same Wi-Fi as this PC.")
        s2 = self.step(steps, "2", "Scan the code with the phone's camera, or type this into its browser:")
        self.link = self.label(s2, "...", 12, ACCENT_HI, font=MONO, cursor="hand2", anchor="w")
        self.link.pack(anchor="w", pady=(px(2), 0))
        self.link.bind("<Button-1>", lambda e: self.copy_link())
        self.link_hint = self.label(s2, "Click to copy", 8, MUTED)
        self.link_hint.pack(anchor="w")
        self.step(steps, "3", "First time only: on the warning page tap Advanced, then Proceed.")
        self.step(steps, "4", "Hold the phone sideways like a wheel and tap Start.")

        # live preview
        lc = Card(left, pad=18, expand=True)
        lc.pack(fill="both", expand=True, pady=(px(14), 0))
        li = lc.inner
        lh = tk.Frame(li, bg=CARD)
        lh.pack(fill="x", pady=(0, px(10)))
        self.eyebrow(lh, "Live from your phone").pack(side="left")
        self.live = Live(li)
        self.live.pack(fill="both", expand=True)

        # mode
        mc = Card(rightc, pad=16)
        mc.pack(fill="x")
        mi = mc.inner
        self.eyebrow(mi, "Mode").pack(anchor="w", pady=(0, px(8)))
        self.mode_row = tk.Frame(mi, bg=CARD)
        self.mode_row.pack(fill="x")
        self.mode_desc = self.wrapping(mi, "", 9, SUB)
        self.mode_desc.pack(fill="x", pady=(px(8), 0))
        self.driver_box = Card(mi, fill=mix(WARN, CARD, 0.88), outline=mix(WARN, CARD, 0.6), pad=12, radius=12)
        di = self.driver_box.inner
        self.label(di, "Install the controller driver", 10, INK, bold=True).pack(anchor="w")
        self.driver_text = self.wrapping(di, "The Xbox controller needs ViGEmBus, a free driver. It takes a few "
                                             "seconds and asks for permission once.", 9, INK)
        self.driver_text.pack(fill="x", pady=(px(2), px(8)))
        dr = tk.Frame(di, bg=di["bg"])
        dr.pack(fill="x")
        self.driver_btn = self.button(dr, "Install driver", self.install_driver, primary=True, small=True)
        self.driver_btn.pack(side="left")
        self.button(dr, "Use keyboard instead", lambda: self.set_mode("keys"), small=True).pack(
            side="left", padx=(px(6), 0))
        self.draw_modes()

        # settings
        sc = Card(rightc, pad=16)
        sc.pack(fill="x", pady=(px(12), 0))
        si = sc.inner
        self.eyebrow(si, "Settings").pack(anchor="w", pady=(0, px(4)))
        if sys.platform == "win32":
            self.boot_var = tk.BooleanVar(value=os.path.exists(startup_link()))
            self.setting(si, "Start with Windows", "Opens minimized when you sign in", self.boot_var, self.toggle_boot)
        if sys.platform == "win32" and not getattr(sys, "frozen", False):  # the installer makes these
            self.setting(si, "Desktop shortcut", "Put Phone Steering Wheel on your desktop", None, None,
                         button=("Create", self.desktop_shortcut))
        br = tk.Frame(si, bg=CARD)
        br.pack(fill="x", pady=(px(8), 0))
        self.toggle_btn = self.button(br, "Stop", self.toggle, small=True)
        self.toggle_btn.pack(side="left")
        self.button(br, "How it works", lambda: webbrowser.open("https://sohan.website/wheel/download"),
                    small=True).pack(side="left", padx=(px(6), 0))

        # activity
        ac = Card(rightc, pad=14, expand=True)
        ac.pack(fill="both", expand=True, pady=(px(12), 0))
        ai = ac.inner
        self.eyebrow(ai, "Activity").pack(anchor="w", padx=(px(2), 0))
        self.log = tk.Text(ai, bg=CARD, fg=INK, bd=0, highlightthickness=0, font=(FONT, 9), wrap="word",
                           padx=px(2), pady=px(6), state="disabled", height=4, spacing1=px(2), spacing3=px(2),
                           cursor="arrow")
        self.log.pack(fill="both", expand=True)
        self.log.tag_config("time", foreground=MUTED, font=(MONO, 8))
        self.log.tag_config("ok", foreground=GOOD)
        self.log.tag_config("bad", foreground="#ff8a8d")
        self.log.tag_config("dim", foreground=SUB)

    def step(self, parent, num, text):
        row = tk.Frame(parent, bg=CARD)
        row.pack(fill="x", pady=(0, px(8)))
        badge = tk.Canvas(row, width=px(20), height=px(20), bg=CARD, highlightthickness=0)
        badge.create_oval(0, 0, px(19), px(19), fill=RAISED, outline="")
        badge.create_text(px(10), px(10), text=num, fill=INK, font=(SEMI, 8))
        badge.pack(side="left", anchor="n", pady=(px(1), 0))
        col = tk.Frame(row, bg=CARD)
        col.pack(side="left", fill="x", expand=True, padx=(px(8), 0))
        self.wrapping(col, text, 9, INK).pack(fill="x")
        return col

    def setting(self, parent, title, desc, var, cmd, button=None):
        row = tk.Frame(parent, bg=CARD)
        row.pack(fill="x", pady=px(6))
        text = tk.Frame(row, bg=CARD)
        text.pack(side="left", fill="x", expand=True)
        self.label(text, title, 10, INK, bold=True).pack(anchor="w")
        self.label(text, desc, 9, SUB).pack(anchor="w")
        if button:
            t = self.button(row, button[0], button[1], small=True)
        else:
            t = Toggle(row, var, cmd)
            for w in [row, text, *text.winfo_children()]:  # the whole row is the target, not just the switch
                w.configure(cursor="hand2")
                w.bind("<Button-1>", t.flip)
        t.pack(side="right")
        return t

    def draw_modes(self):
        for w in self.mode_row.winfo_children():
            w.destroy()
        for key, name, desc in MODES:
            Btn(self.mode_row, name, lambda k=key: self.set_mode(k), "tab-on" if key == self.mode else "tab",
                small=True).pack(side="left", padx=(0, px(4)))
            if key == self.mode:
                self.mode_desc.configure(text=desc)
        need_driver = self.mode == "gamepad" and self.driver_missing and self.server is not None
        if need_driver and not self.driver_box.winfo_ismapped():
            self.driver_box.pack(fill="x", pady=(px(10), 0))
        elif not need_driver and self.driver_box.winfo_ismapped():
            self.driver_box.pack_forget()

    # -- logging + status
    def write(self, text, tag=None):
        self.log.configure(state="normal")
        self.log.insert("end", time.strftime("%H:%M  "), "time")
        self.log.insert("end", text + "\n", tag)
        lines = int(self.log.index("end-1c").split(".")[0])
        if lines > 300:
            self.log.delete("1.0", f"{lines - 300}.0")
        self.log.see("end")
        self.log.configure(state="disabled")

    def refresh_status(self):
        if not self.server:
            self.pill.set("Stopped", SUB)
            return
        if self.mode == "gamepad" and self.driver_missing:
            self.pill.set("Controller driver needed", WARN)
            return
        if self.mode != self.active_mode:
            self.pill.set("Controller not working · test mode", BAD)
            return
        if self.clients:
            text, color = "Phone connected", GOOD
        else:
            text, color = "Waiting for your phone", ACCENT
        if self.active_mode == "test":
            text += " \u00b7 test mode"
        self.pill.set(text, color)

    def frame(self):
        """~30 times a second: redraw the live preview from what the phone last sent."""
        srv = self.server
        if srv:
            msg = ""
            if self.mode != self.active_mode and srv.connected:
                msg = "Preview only: nothing is sent to games yet"
            self.live.show(srv.latest, srv.connected, msg)
        else:
            self.live.show(dict(tc.NEUTRAL), False, "Stopped")
        self.root.after(33, self.frame)

    # -- server lifecycle
    def boot(self):
        missing = tc.missing_packages(self.mode)
        if "qrcode" not in sys.modules and not getattr(sys, "frozen", False):
            try:
                import qrcode  # noqa: F401
            except ImportError:
                missing.append("qrcode")
        if missing:
            if messagebox.askyesno(APP_NAME, f"{APP_NAME} needs {', '.join(missing)} (one-time install, "
                                             "needs internet).\n\nInstall now?"):
                self.install(missing)
            else:
                self.pill.set("Missing " + ", ".join(missing), BAD)
            return
        self.start()
        self.check_updates()

    def start(self):
        mode = self.mode
        self.driver_missing = False
        try:
            output = tc.make_output(mode)
        except tc.DriverMissing:
            self.driver_missing = True
            output, mode = tc.SilentOutput(), "test"
            self.write("The Xbox controller needs the ViGEmBus driver. Install it with the button on the right.", "bad")
        except Exception as e:
            output, mode = tc.SilentOutput(), "test"
            self.write(f"Couldn't start {dict((m[0], m[1]) for m in MODES)[self.mode]} mode: {e}", "bad")
        self.active_mode = mode
        self.server = tc.WheelServer(output, on_event=lambda k, d: self.events.put((k, d)))
        self.server.start()
        self.clients = 0
        self.toggle_btn.set_text("Stop")
        url = self.server.url
        self.link.configure(text=url)
        self.qr.show(url)
        self.draw_modes()
        self.refresh_status()

    def stop(self):
        if self.server:
            s, self.server = self.server, None
            s.stop()
        self.clients = 0
        self.toggle_btn.set_text("Start")
        self.draw_modes()
        self.refresh_status()

    def restart(self):
        self.stop()
        self.start()

    def toggle(self):
        if self.server:
            self.stop()
            self.write("Stopped. Games no longer get input from the phone.", "dim")
        else:
            self.start()

    def set_mode(self, mode):
        if mode == self.mode and (self.active_mode == mode or mode != "gamepad"):
            return
        self.mode = mode
        self.settings["mode"] = mode
        save_settings(self.settings)
        name = dict((m[0], m[1]) for m in MODES)[mode]
        self.write(f"Switched to {name} mode. The phone reconnects by itself.", "dim")
        self.restart()

    # -- ViGEmBus driver
    def install_driver(self):
        msi = tc.vigembus_installer()
        if not msi:
            webbrowser.open(VIGEM_PAGE)
            self.write("Opened the ViGEmBus download page. Install it, then come back here.", "dim")
        else:
            try:
                os.startfile(msi)  # the driver's own installer; Windows asks for permission
            except Exception as e:
                self.write(f"Couldn't start the driver installer: {e}", "bad")
                webbrowser.open(VIGEM_PAGE)
                return
            self.write("Installing the driver. Follow the installer, then this switches over by itself.", "dim")
        self.driver_btn.set_text("Waiting for install...")
        self.driver_btn.set_enabled(False)
        self.driver_wait = time.time()
        self.root.after(2000, self.wait_for_driver)

    def wait_for_driver(self):
        if self.mode != "gamepad" or not self.driver_missing:
            self.driver_wait = None
            return
        if tc.vigembus_installed():
            try:
                self.restart()
            except Exception:
                pass
            if self.active_mode == "gamepad":
                self.write("Driver installed. The Xbox controller is ready.", "ok")
                self.driver_wait = None
                return
        if time.time() - self.driver_wait > 600:
            self.driver_wait = None
            self.driver_btn.set_text("Install driver")
            self.driver_btn.set_enabled(True)
            self.write("Still no driver. If you installed it, restart your PC, then open this again.", "bad")
            return
        self.root.after(2000, self.wait_for_driver)

    # -- updates
    def check_updates(self, manual=False):
        if manual:
            if self.checking:
                return
            # "Checking..." only if the answer takes over 300ms, then held at least 500ms
            self.checking, self.checking_shown = True, None
            self.upd_btn.set_enabled(False)
            self.root.after(300, self._show_checking)

        def work():
            updater.cleanup_installers()
            skip = None if manual else self.settings.get("skip_version")
            try:
                rel = updater.check(skip_version=skip, raise_errors=manual)
            except Exception as e:
                self.events.put(("checkfail", str(e)))
                return
            if rel:
                self.events.put(("update", rel))
            elif manual:
                self.events.put(("uptodate", None))
        threading.Thread(target=work, daemon=True).start()

    def _show_checking(self):
        if self.checking:
            self.checking_shown = time.time()
            self.upd_btn.set_text("Checking...")

    def end_check(self, answer=None):
        """Finish a manual check: show the answer on the button itself for 2s."""
        if not self.checking:
            return
        wait = 0 if self.checking_shown is None else max(0, int(500 - (time.time() - self.checking_shown) * 1000))

        def finish():
            self.checking = False
            self.upd_btn.set_enabled(True)
            if answer:
                self.upd_btn.set_text(answer)
                self.root.after(2000, lambda: self.checking or self.upd_btn.set_text("Check for updates"))
            else:
                self.upd_btn.set_text("Check for updates")
        self.root.after(wait, finish)

    def offer_update(self, rel):
        """The update popup: Update now / Later / Skip this version."""
        win = tk.Toplevel(self.root)
        win.title("Update available")
        win.configure(bg=BG)
        win.resizable(False, False)
        if os.path.exists(ICON_FILE):
            try:
                win.iconbitmap(ICON_FILE)
            except tk.TclError:
                pass
        win.attributes("-topmost", True)
        win.attributes("-alpha", 0.0 if MOTION else 1.0)
        body = tk.Frame(win, bg=BG)
        body.pack(fill="both", expand=True, padx=px(22), pady=px(20))
        self.eyebrow(body, "Update available").pack(anchor="w")
        self.label(body, f"{APP_NAME} v{rel['version']} is out", 15, bold=True).pack(anchor="w", pady=(px(2), 0))
        self.label(body, f"You have v{tc.VERSION}. Your settings stay as they are.", 9,
                   SUB).pack(anchor="w", pady=(px(2), px(12)))
        notes = clean_notes(rel["notes"])
        if notes:
            box = Card(body, fill=CARD, pad=14, radius=12, fit_width=True)
            box.pack(fill="x", pady=(0, px(16)))
            self.label(box.inner, notes, 9, INK, wraplength=px(380), justify="left").pack(anchor="w")
        row = tk.Frame(body, bg=BG)
        row.pack(fill="x")

        fade = Tween(win, 0, lambda v: win.attributes("-alpha", v))

        def close():
            for b in buttons:  # inert while it fades out
                b.set_enabled(False)
            win.unbind("<Escape>")
            fade.to(0, DUR_POPUP_OUT, EASE_IN, done=win.destroy)

        def now():
            close()
            self.update_now(rel)

        def later():
            close()

        def skip():
            self.settings["skip_version"] = rel["version"]
            save_settings(self.settings)
            self.write(f"Skipped v{rel['version']}. 'Check for updates' still offers it.", "dim")
            close()

        buttons = [self.button(row, "Update now" if updater.can_self_update() else "Download", now, primary=True),
                   self.button(row, "Later", later),
                   self.button(row, "Skip this version", skip, kind="quiet")]
        buttons[0].pack(side="left")
        buttons[1].pack(side="left", padx=(px(8), 0))
        buttons[2].pack(side="right")
        win.protocol("WM_DELETE_WINDOW", later)
        win.bind("<Escape>", lambda e: later())
        win.bind("<Return>", lambda e: now())
        win.update_idletasks()
        x = self.root.winfo_rootx() + 30 if self.root.state() != "iconic" else 200
        y = self.root.winfo_rooty() + 80 if self.root.state() != "iconic" else 200
        win.geometry(f"+{x}+{y}")
        win.focus_force()
        fade.to(1, DUR_POPUP_IN, EASE_OUT)
        win.after(800, lambda: win.winfo_exists() and win.attributes("-topmost", False))

    def update_now(self, rel):
        if not updater.can_self_update():  # running from source: send them to the download page
            webbrowser.open(rel["url"])
            return
        new = updater.installer_path(rel)
        self.pill.set(f"Downloading v{rel['version']}... 0%", ACCENT)
        self.write(f"Downloading {APP_NAME} v{rel['version']}...", "dim")

        def work():
            try:
                updater.download(rel, new, progress=lambda f: self.events.put(("upd_progress", (rel, f))))
                self.events.put(("upd_ready", (rel, new)))
            except Exception as e:
                try:
                    os.remove(new)
                except OSError:
                    pass
                self.events.put(("upd_failed", (rel, str(e))))
        threading.Thread(target=work, daemon=True).start()

    def finish_update(self, rel, new):
        self.write(f"Installing the update; {APP_NAME} restarts by itself...", "dim")
        self.stop()  # free the port and release the controller for the new version
        try:
            updater.run_installer(new)
        except Exception as e:
            self.write(f"Update failed: {e}", "bad")
            if messagebox.askyesno(APP_NAME, f"Couldn't install the update ({e}).\n\n"
                                             "Open the download page to get it by hand?"):
                webbrowser.open(rel["url"])
            self.start()
            return
        self.root.after(300, self.root.destroy)  # after poll() has finished this round

    def install(self, pkgs):
        """Running from source: pip-install what's missing, then start."""
        self.pill.set("Installing " + ", ".join(pkgs) + "...", ACCENT)
        self.write("Installing " + " ".join(pkgs) + " ...", "dim")

        def work():
            r = subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", *pkgs],
                               capture_output=True, text=True, creationflags=NO_WINDOW)
            self.events.put(("installed", (r.returncode, (r.stdout + r.stderr)[-600:])))
        threading.Thread(target=work, daemon=True).start()

    def poll(self):
        try:
            while True:
                kind, data = self.events.get_nowait()
                if kind == "log":
                    self.write(data, "dim")
                elif kind == "started":
                    names = dict((m[0], m[1]) for m in MODES)
                    self.write(f"Ready in {names[self.active_mode]} mode. Open {data} on your phone.", "ok")
                elif kind == "clients":
                    self.clients = data
                    self.refresh_status()
                elif kind == "stopped" and data:
                    self.server = None
                    self.toggle_btn.set_text("Start")
                    self.pill.set("Stopped", BAD)
                    self.write(data, "bad")
                elif kind == "update":
                    self.end_check()
                    self.offer_update(data)
                elif kind == "uptodate":
                    self.end_check("Up to date \u2713")
                    self.write(f"{APP_NAME} v{tc.VERSION} is the latest version.", "dim")
                elif kind == "checkfail":
                    self.end_check("Couldn't check")
                    self.write(f"Couldn't check for updates: {data}", "bad")
                elif kind == "upd_progress":
                    rel, f = data
                    self.pill.set(f"Downloading v{rel['version']}... {int(f * 100)}%", ACCENT)
                elif kind == "upd_ready":
                    self.finish_update(*data)
                elif kind == "upd_failed":
                    rel, err = data
                    self.refresh_status()
                    self.write(f"Update download failed: {err}", "bad")
                    if messagebox.askyesno(APP_NAME, f"The update didn't download ({err}).\n\n"
                                                     "Open the download page instead?"):
                        webbrowser.open(rel["url"])
                elif kind == "installed":
                    code, out = data
                    if code == 0:
                        self.write("Installed.", "ok")
                        self.start()
                        self.check_updates()
                    else:
                        self.pill.set("Install failed", BAD)
                        self.write(out, "bad")
        except queue.Empty:
            pass
        self.root.after(100, self.poll)

    # -- buttons
    def copy_link(self):
        if not self.server:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(self.server.url)
        self.link_hint.configure(text="Copied \u2713", fg=GOOD)
        self.root.after(1400, lambda: self.link_hint.configure(text="Click to copy", fg=MUTED))

    def toggle_boot(self):
        link = startup_link()
        try:
            if self.boot_var.get():
                make_shortcut(link, "--minimized")
                self.write("Starts with Windows (minimized).", "ok")
            else:
                if os.path.exists(link):
                    os.remove(link)
                self.write("No longer starts with Windows.", "dim")
        except Exception as e:
            self.boot_var.set(os.path.exists(link))
            messagebox.showerror(APP_NAME, f"Couldn't change that: {e}")

    def desktop_shortcut(self):
        try:
            make_shortcut("desktop")
            self.write("Desktop shortcut created.", "ok")
        except Exception as e:
            messagebox.showerror(APP_NAME, f"Couldn't create the shortcut: {e}")

    def quit(self):
        self.stop()
        self.root.destroy()


def dark_title_bar(root):
    """Windows 10/11: dark title bar to match the window (Windows 11 also takes its color)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        dwm = ctypes.windll.dwmapi
        on = ctypes.c_int(1)
        if dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(on), 4) != 0:  # DWMWA_USE_IMMERSIVE_DARK_MODE
            dwm.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(on), 4)  # older Windows 10 builds
        r, g, b = (int(BG[i:i + 2], 16) for i in (1, 3, 5))
        color = ctypes.c_int(r | (g << 8) | (b << 16))
        dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(color), 4)  # DWMWA_CAPTION_COLOR
    except Exception:
        pass




def run_selftest():
    """--selftest: used by the release build. The window app has no console, so
    the result goes to selftest.log in the data folder and the exit code."""
    path = os.path.join(tc.data_dir(), "selftest.log")
    with open(path, "w", encoding="utf-8") as f:
        def log(text):
            f.write(text + "\n")
            f.flush()
        try:
            import qrcode  # noqa: F401
            assert qr_matrix("https://192.168.1.20:8765"), "qrcode didn't produce a matrix"
            tc.selftest(log)
            assert updater.parse_version(f"v{tc.VERSION}"), "VERSION isn't a valid version"
            log("window app selftest ok")
            return 0
        except BaseException:
            import traceback
            f.write(traceback.format_exc())
            return 1


def main():
    global S, MOTION
    if "--selftest" in sys.argv:
        sys.exit(run_selftest())
    if sys.platform == "win32":
        try:  # crisp text on high-DPI screens
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    root = tk.Tk()
    S = max(1.0, root.winfo_fpixels("1i") / 96)
    MOTION = motion_enabled()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
