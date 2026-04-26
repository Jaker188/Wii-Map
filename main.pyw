import tkinter as tk
from tkinter import filedialog, messagebox
import threading, json, os, sys, time, ctypes, ctypes.wintypes, subprocess
import importlib
import functools
import logging
import logging.handlers

pystray = None
Image = None
ImageDraw = None
TRAY_AVAILABLE = None

# ─── Low-level Windows SendInput for game/emulator compatibility ───
PUL = ctypes.POINTER(ctypes.c_ulong)

class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort),
                 ("dwFlags", ctypes.c_ulong), ("time", ctypes.c_ulong), ("dwExtraInfo", PUL)]

class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", ctypes.c_ulong), ("wParamL", ctypes.c_short), ("wParamH", ctypes.c_ushort)]

class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("mouseData", ctypes.c_ulong),
                 ("dwFlags", ctypes.c_ulong), ("time", ctypes.c_ulong), ("dwExtraInfo", PUL)]

class INPUT_UNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT)]

class INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("ii", INPUT_UNION)]

KEYEVENTF_SCANCODE = 0x0008
KEYEVENTF_KEYUP = 0x0002
ERROR_ALREADY_EXISTS = 183

# Virtual key code lookup
VK_CODES = {
    'a':0x41,'b':0x42,'c':0x43,'d':0x44,'e':0x45,'f':0x46,'g':0x47,'h':0x48,
    'i':0x49,'j':0x4A,'k':0x4B,'l':0x4C,'m':0x4D,'n':0x4E,'o':0x4F,'p':0x50,
    'q':0x51,'r':0x52,'s':0x53,'t':0x54,'u':0x55,'v':0x56,'w':0x57,'x':0x58,
    'y':0x59,'z':0x5A,
    '0':0x30,'1':0x31,'2':0x32,'3':0x33,'4':0x34,'5':0x35,'6':0x36,'7':0x37,'8':0x38,'9':0x39,
    'space':0x20,'enter':0x0D,'tab':0x09,'backspace':0x08,
    'shift':0xA0,'ctrl':0xA2,'alt':0xA4,
    'up':0x26,'down':0x28,'left':0x25,'right':0x27,
    'f1':0x70,'f2':0x71,'f3':0x72,'f4':0x73,'f5':0x74,'f6':0x75,
    'f7':0x76,'f8':0x77,'f9':0x78,'f10':0x79,'f11':0x7A,'f12':0x7B,
    'insert':0x2D,'delete':0x2E,'home':0x24,'end':0x23,
    'pageup':0x21,'pagedown':0x22,
    'numpad0':0x60,'numpad1':0x61,'numpad2':0x62,'numpad3':0x63,'numpad4':0x64,
    'numpad5':0x65,'numpad6':0x66,'numpad7':0x67,'numpad8':0x68,'numpad9':0x69,
}

# Reverse mapping for display
KEY_NAMES = {v: k for k, v in VK_CODES.items()}

def key_name_to_vk(name):
    return VK_CODES.get(name.lower().strip(), 0)

def vk_to_scan(vk):
    return ctypes.windll.user32.MapVirtualKeyW(vk, 0)

def send_key_down(vk):
    sc = vk_to_scan(vk)
    inp = INPUT()
    inp.type = 1  # INPUT_KEYBOARD
    inp.ii.ki.wVk = vk
    inp.ii.ki.wScan = sc
    inp.ii.ki.dwFlags = KEYEVENTF_SCANCODE
    inp.ii.ki.time = 0
    inp.ii.ki.dwExtraInfo = ctypes.pointer(ctypes.c_ulong(0))
    ctypes.windll.user32.SendInput(1, ctypes.pointer(inp), ctypes.sizeof(inp))

def send_key_up(vk):
    sc = vk_to_scan(vk)
    inp = INPUT()
    inp.type = 1
    inp.ii.ki.wVk = vk
    inp.ii.ki.wScan = sc
    inp.ii.ki.dwFlags = KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP
    inp.ii.ki.time = 0
    inp.ii.ki.dwExtraInfo = ctypes.pointer(ctypes.c_ulong(0))
    ctypes.windll.user32.SendInput(1, ctypes.pointer(inp), ctypes.sizeof(inp))

# ─── Wii Remote HID ───
try:
    import hid
    HID_AVAILABLE = True
except ImportError:
    HID_AVAILABLE = False

WII_VENDOR = 0x057E
WII_PRODUCTS = [0x0306, 0x0330]
WII_BUTTONS = {
    'Left':  (0, 0x01), 'Right': (0, 0x02), 'Down':  (0, 0x04), 'Up':    (0, 0x08),
    'Plus':  (0, 0x10), 'Two':   (1, 0x01), 'One':   (1, 0x02), 'B':     (1, 0x04),
    'A':     (1, 0x08), 'Minus': (1, 0x10), 'Home':  (1, 0x80),
}

CONFIG_FILE = os.path.join(os.getenv("APPDATA"), "wii_mapper_config.json")
APP_VERSION = "1.0.1"
PROFILE_FILE_EXTENSION = ".pf"
DEFAULT_CONFIG = {"active_profile": "Default", "profiles": {"Default": {}}}

def _resource_path(name):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)

_appdata = os.getenv("APPDATA")
if _appdata:
    CONFIG_FILE = os.path.join(_appdata, "wii_mapper_config.json")
else:
    CONFIG_FILE = os.path.join(os.path.expanduser("~"), ".wii_mapper_config.json")

# Configure logging to a rotating file next to the config so we capture diagnostics
try:
    LOG_DIR = os.path.dirname(CONFIG_FILE) or os.path.expanduser("~")
    os.makedirs(LOG_DIR, exist_ok=True)
    LOG_FILE = os.path.join(LOG_DIR, "wii_mapper.log")
    handler = logging.handlers.RotatingFileHandler(LOG_FILE, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    formatter = logging.Formatter("%(asctime)s %(levelname)s:%(name)s: %(message)s")
    handler.setFormatter(formatter)
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    root_logger.addHandler(handler)
except Exception:
    logging.basicConfig(level=logging.INFO)

logger = logging.getLogger("WiiMap")

# Try to load ttkbootstrap for optional modern, rounded widgets; fall back gracefully
USE_TTKBOOTSTRAP = False
ttb = None
try:
    import ttkbootstrap as ttb
    from ttkbootstrap import Style as TBStyle
    try:
        TBStyle()  # initialize theme
    except Exception:
        logger.debug("ttkbootstrap Style() initialization failed", exc_info=True)
    USE_TTKBOOTSTRAP = True
    logger.info("ttkbootstrap available — modern styles enabled")
except Exception:
    logger.debug("ttkbootstrap not available, falling back to tkinter widgets")

def _safe_button(parent, *args, **kwargs):
    """Create a Button using ttkbootstrap if available, otherwise tk.Button.

    This is a conservative wrapper: it attempts to create a ttb.Button but
    falls back to tk.Button on any error to avoid breaking the UI.
    """
    if USE_TTKBOOTSTRAP and ttb is not None:
        try:
            # ttb.Button accepts most tk-like options; use it for modern look
            return ttb.Button(parent, *args, **kwargs)
        except Exception:
            logger.debug("ttkbootstrap Button creation failed, falling back", exc_info=True)
    return tk.Button(parent, *args, **kwargs)

# Prefer the provided Wiimapper icon if present, fall back to existing icons
ICON_PATH = _resource_path("WiimapperIcon.ico")
if not os.path.exists(ICON_PATH):
    ICON_PATH = _resource_path("wii-remote-control.ico")
    if not os.path.exists(ICON_PATH):
        ICON_PATH = _resource_path("wii-remote.ico")

def _default_config_copy():
    return {
        "active_profile": DEFAULT_CONFIG["active_profile"],
        "profiles": {"Default": {}},
        "settings": {
            "minimize_to_tray_on_exit": False,
            "theme_mode": "light",
        },
    }

def _sanitize_config(cfg):
    if not isinstance(cfg, dict):
        return _default_config_copy()

    profiles = cfg.get("profiles")
    if not isinstance(profiles, dict):
        profiles = {}

    sanitized_profiles = {}
    for pname, mapping in profiles.items():
        if not isinstance(pname, str):
            continue
        if not isinstance(mapping, dict):
            continue
        sanitized_profiles[pname] = {
            str(btn): str(key) for btn, key in mapping.items() if isinstance(btn, str) and isinstance(key, str)
        }

    if "Default" not in sanitized_profiles:
        sanitized_profiles["Default"] = {}

    active = cfg.get("active_profile")
    if not isinstance(active, str) or active not in sanitized_profiles:
        active = "Default"

    settings = cfg.get("settings") if isinstance(cfg.get("settings"), dict) else {}
    minimize_to_tray = bool(settings.get("minimize_to_tray_on_exit", False))
    theme_mode = str(settings.get("theme_mode", "light")).lower().strip()
    if theme_mode not in ("light", "dark"):
        theme_mode = "light"

    return {
        "active_profile": active,
        "profiles": sanitized_profiles,
        "settings": {
            "minimize_to_tray_on_exit": minimize_to_tray,
            "theme_mode": theme_mode,
        },
    }

def load_config():
    if not os.path.exists(CONFIG_FILE):
        return _default_config_copy()
    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            return _sanitize_config(json.load(f))
    except Exception:
        logger.exception("Failed to load config, using defaults")
        return _default_config_copy()

def save_config(cfg):
    try:
        folder = os.path.dirname(CONFIG_FILE)
        if folder:
            os.makedirs(folder, exist_ok=True)
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(_sanitize_config(cfg), f, indent=2)
        return True
    except Exception:
        logger.exception("Failed to save config")
        return False

def acquire_single_instance_lock(name="WiiMapSingleInstance"):
    mutex_name = f"Local\\{name}"
    handle = ctypes.windll.kernel32.CreateMutexW(None, False, mutex_name)
    if not handle:
        return None, True

    if ctypes.windll.kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        ctypes.windll.kernel32.CloseHandle(handle)
        return None, False

    return handle, True

def release_single_instance_lock(handle):
    if handle:
        ctypes.windll.kernel32.CloseHandle(handle)

def ensure_tray_support():
    global pystray, Image, ImageDraw, TRAY_AVAILABLE
    if TRAY_AVAILABLE is not None:
        return TRAY_AVAILABLE
    try:
        pystray = importlib.import_module("pystray")
        pil_image = importlib.import_module("PIL.Image")
        pil_draw = importlib.import_module("PIL.ImageDraw")
        Image = pil_image
        ImageDraw = pil_draw
        TRAY_AVAILABLE = True
    except Exception:
        logger.debug("pystray or Pillow not available for tray support", exc_info=True)
        TRAY_AVAILABLE = False
    return TRAY_AVAILABLE


# Simple tooltip helper (tiny, dependency-free)
class Tooltip:
    def __init__(self, widget, text, delay=500):
        self.widget = widget
        self.text = text
        self.delay = delay
        self._id = None
        self._tw = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")

    def _schedule(self, _ev=None):
        self._cancel()
        self._id = self.widget.after(self.delay, self._show)

    def _cancel(self):
        if self._id:
            try:
                self.widget.after_cancel(self._id)
            except Exception:
                logger.debug("Tooltip after_cancel failed", exc_info=True)
            self._id = None

    def _show(self):
        if self._tw or not self.widget.winfo_ismapped():
            return
        x = self.widget.winfo_rootx() + 20
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        self._tw = tw = tk.Toplevel(self.widget)
        tw.wm_overrideredirect(True)
        tw.wm_geometry(f"+{x}+{y}")
        lbl = tk.Label(tw, text=self.text, bg="#262626", fg="#fff", padx=6, pady=3, font=("Segoe UI", 8))
        lbl.pack()

    def _hide(self, _ev=None):
        self._cancel()
        if self._tw:
            try:
                self._tw.destroy()
            except Exception:
                logger.debug("Tooltip destroy failed", exc_info=True)
            self._tw = None

# ─── Colors ───
BG       = "#DCE1E8"
PANEL    = "#C9D1DB"
ACCENT   = "#5B6C7D"
ACCENT2  = "#9AA7B4"
SUCCESS  = "#4ade80"
TEXT     = "#F4F7FB"
MUTED    = "#4A5563"
REMOTE   = "#ECEFF3"
REMOTE2  = "#C6CCD4"
BTN_DARK = "#2F3A46"
DANGER   = "#f87171"

THEMES = {
    "light": {
        "bg": BG,
        "panel": PANEL,
        "accent": ACCENT,
        "accent2": ACCENT2,
        "success": SUCCESS,
        "text": TEXT,
        "muted": MUTED,
        "remote": REMOTE,
        "remote2": REMOTE2,
        "btn_dark": "#FFFFFF",
        "danger": DANGER,
        "title_text": BTN_DARK,
        "button_fg": "#2F3A46",
        "toggle_fill": "#F8FAFC",
        "toggle_outline": "#90A0B0",
        "remote_inner": "#F6F8FA",
        "remote_shadow": "#A9B1BA",
        "dpad": "#C9D3DE",
        "dpad_outline": "#7A8796",
        "button_outer": "#B8C5D4",
        "button_inner": "#D4DDE7",
        "button_text": "#3F4C5A",
        "home_button": "#95A4B4",
        "speaker": "#B7BEC8",
        "assign_text": ACCENT,
    },
    "dark": {
        "bg": "#20262E",
        "panel": "#2A333D",
        "accent": "#708398",
        "accent2": "#5D6C7D",
        "success": "#59d98d",
        "text": "#E9EDF2",
        "muted": "#B7C0CA",
        "remote": "#404C58",
        "remote2": "#6F8094",
        "btn_dark": "#3A4654",
        "danger": "#ff8c8c",
        "title_text": "#F4F7FB",
        "button_fg": "#E9EDF2",
        "toggle_fill": "#303A45",
        "toggle_outline": "#8DA1B6",
        "remote_inner": "#495462",
        "remote_shadow": "#14191F",
        "dpad": "#5A6878",
        "dpad_outline": "#91A0B2",
        "button_outer": "#75879B",
        "button_inner": "#899AAE",
        "button_text": "#1C232B",
        "home_button": "#607388",
        "speaker": "#8C9EB1",
        "assign_text": "#A8BED4",
    },
}

class WiiRemoteApp:
    def __init__(self, root):
        self.root = root
        self.startup_ok = False
        self.instance_mutex = None

        self.instance_mutex, is_primary = acquire_single_instance_lock()
        if not is_primary:
            messagebox.showwarning(
                "Already Running",
                "WiiMap is already running. Please close the existing instance first.",
                parent=self.root,
            )
            self.root.after(0, self.root.destroy)
            return

        self.root.title(f"WiiMap {APP_VERSION}")
        try:
            self.root.iconbitmap(ICON_PATH)
        except Exception:
            logger.debug("Failed to set window icon", exc_info=True)
        try:
            # Report Tkinter exceptions to our logger
            self.root.report_callback_exception = self._report_callback_exception
        except Exception:
            logger.debug("Could not set Tkinter exception handler", exc_info=True)
        self.root.configure(bg=BG)
        self.root.geometry("520x820")
        self.root.minsize(520, 760)
        self.root.resizable(True, True)

        self.config = load_config()
        self.profile = self.config["active_profile"]
        self.bindings = dict(self.config["profiles"].get(self.profile, {}))
        self.assigning = None
        self.device = None
        self.running = True
        self.pressed = set()
        self.held_vks = set()
        self.tray_icon = None
        self.tray_thread = None

        settings_cfg = self.config.get("settings", {})
        self.minimize_to_tray_var = tk.BooleanVar(value=bool(settings_cfg.get("minimize_to_tray_on_exit", False)))
        self.theme_mode_var = tk.StringVar(value=settings_cfg.get("theme_mode", "light"))
        self.dark_mode_var = tk.BooleanVar(value=self.theme_mode_var.get() == "dark")

        self._build_ui()
        self._apply_theme(redraw_remote=True)
        self._ensure_tray_icon(show_errors=False)
        self._try_connect()
        self._start_listener()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.startup_ok = True

    # ── UI ──
    def _build_ui(self):
        menu_row = tk.Frame(self.root, bg=BG, pady=4, padx=10)
        menu_row.pack(fill="x")
        self.menu_row = menu_row

        self.file_btn = tk.Menubutton(menu_row, text="File", relief="flat", bd=0, padx=8, pady=3,
                  font=("Segoe UI", 8, "bold"), cursor="hand2", underline=0)
        self.file_btn.pack(side="left", padx=(0, 6))
        file_menu = tk.Menu(self.file_btn, tearoff=False)
        file_menu.add_command(label="Save Profile As...", command=self._export_profile_file, accelerator="Ctrl+S")
        file_menu.add_command(label="Import Profile...", command=self._import_profile_file, accelerator="Ctrl+I")
        file_menu.add_command(label="Open Log...", command=lambda: self._open_log_file(), accelerator="Ctrl+L")
        file_menu.add_separator()
        file_menu.add_command(label="Exit", command=self._on_close)
        self.file_btn.config(menu=file_menu)
        self.file_btn.menu = file_menu
        # Keyboard accelerators
        try:
            self.root.bind_all("<Control-s>", lambda e: self._export_profile_file())
            self.root.bind_all("<Control-i>", lambda e: self._import_profile_file())
            self.root.bind_all("<Control-n>", lambda e: self._new_profile())
            self.root.bind_all("<Control-l>", lambda e: self._open_log_file())
        except Exception:
            logger.debug("Failed to bind keyboard accelerators", exc_info=True)

        self.settings_btn = tk.Menubutton(menu_row, text="Settings", relief="flat", bd=0, padx=8, pady=3,
                          font=("Segoe UI", 8, "bold"), cursor="hand2", underline=0)
        self.settings_btn.pack(side="left")
        settings_menu = tk.Menu(self.settings_btn, tearoff=False)
        settings_menu.add_checkbutton(
            label="Minimize To Tray On Exit",
            variable=self.minimize_to_tray_var,
            command=self._toggle_minimize_to_tray,
        )
        settings_menu.add_checkbutton(
            label="Dark Mode",
            variable=self.dark_mode_var,
            command=self._on_dark_mode_check,
        )
        self.settings_btn.config(menu=settings_menu)
        self.settings_btn.menu = settings_menu

        # Top bar
        top = tk.Frame(self.root, bg=PANEL, pady=10, padx=16)
        top.pack(fill="x")
        self.top_frame = top
        try:
            self.logo_img = tk.PhotoImage(file=ICON_PATH)
        except Exception:
            logger.debug("Failed to load logo image", exc_info=True)
            self.logo_img = None
        if self.logo_img:
            self.logo_lbl = tk.Label(top, image=self.logo_img, bg=PANEL)
            self.logo_lbl.pack(side="left", padx=(0,8))
        else:
            self.logo_lbl = None
        # Theme toggle button (move to left of Wii Map text)
        # slightly smaller and more rounded to match request
        self.theme_btn = tk.Canvas(top, width=48, height=48, bg=PANEL, highlightthickness=0, bd=0, cursor="hand2")
        # Remove any rectangle or filled shape behind the icon in the theme button
        self.theme_btn.delete("all")
        # Redraw the theme icon only, without a background box
        # (No _draw_theme_icon method exists; icon drawing is handled elsewhere)
        self.theme_btn.pack(side="left", padx=(0, 6))
        self._raise_theme_button()
        try:
            Tooltip(self.theme_btn, "Toggle dark/light theme")
        except Exception:
            logger.debug("Failed to attach tooltip to theme button", exc_info=True)
        self.title_lbl = tk.Label(top, text="Wii Map", bg=PANEL, fg=BTN_DARK,
                      font=("Segoe UI", 15, "bold"))
        self.title_lbl.pack(side="left")
        self.status_dot = tk.Canvas(top, width=14, height=14, bg=PANEL, highlightthickness=0)
        self.status_dot.pack(side="right", padx=(0,4))
        self.status_lbl = tk.Label(top, text="Status: Unconnected", bg=PANEL, fg=TEXT,
                                    font=("Segoe UI", 10, "bold"))
        self.status_lbl.pack(side="right")
        self.battery_canvas = tk.Canvas(top, width=24, height=14, bg=PANEL, highlightthickness=0)
        self.battery_canvas.pack(side="right", padx=(8,0))
        self.battery_canvas.bind("<Enter>", self._on_battery_hover_enter)
        self.battery_canvas.bind("<Motion>", self._on_battery_hover_move)
        self.battery_canvas.bind("<Leave>", self._on_battery_hover_leave)
        self.device_btn = _safe_button(top, text="Devices & Printers", command=self._open_devices_and_printers,
                                        bg=BTN_DARK, fg=TEXT, relief="flat", bd=0,
                                        font=("Segoe UI", 9, "bold"), padx=10, pady=6,
                                        activebackground=ACCENT, activeforeground="white", cursor="hand2")
        # mark this button to use a rounded background image (created in _style_main_button)
        self.device_btn._rounded = True
        self.device_btn._rounded_size = (150, 40)
        self.device_btn._rounded_radius = 10
        self.device_btn.pack_forget()
        try:
            Tooltip(self.device_btn, "Open Devices & Printers")
        except Exception:
            logger.debug("Failed to attach tooltip to device button", exc_info=True)
        self._draw_dot(self._theme("danger"))

        status_row = tk.Frame(self.root, bg=PANEL, pady=6, padx=16)
        status_row.pack(fill="x")
        self.status_row = status_row
        self.player_btn = _safe_button(status_row, text="Player switch", command=self._switch_player,
            bg=BTN_DARK, fg=TEXT, relief="flat", bd=0,
            font=("Segoe UI", 9, "bold"), padx=12, pady=6,
            activebackground=ACCENT, activeforeground="white", cursor="hand2")
        # mark this button to use a rounded background image
        self.player_btn._rounded = True
        self.player_btn._rounded_size = (120, 40)
        self.player_btn._rounded_radius = 12
        self.player_btn.pack(side="right")
        self.player_btn.pack_forget()
        try:
            Tooltip(self.player_btn, "Switch active player")
        except Exception:
            logger.debug("Failed to attach tooltip to player button", exc_info=True)
        self.current_player = 0
        self.battery_level = None
        self.battery_tooltip = None
        self.battery_tooltip_label = None

        # Profile bar
        pbar = tk.Frame(self.root, bg=PANEL, pady=8, padx=16)
        pbar.pack(fill="x")
        self.profile_bar = pbar
        self.profile_lbl = tk.Label(pbar, text="Profile:", bg=PANEL, fg=BTN_DARK, font=("Segoe UI", 9))
        self.profile_lbl.pack(side="left")
        self.profile_var = tk.StringVar(value=self.profile)
        profiles = list(self.config["profiles"].keys())
        self.profile_menu = tk.OptionMenu(pbar, self.profile_var, *profiles, command=self._switch_profile)
        self.profile_menu.config(bg=BTN_DARK, fg=TEXT, font=("Segoe UI", 9, "bold"), relief="flat",
                                  borderwidth=0, highlightthickness=0, activebackground=ACCENT,
                                  activeforeground="white", cursor="hand2")
        self.profile_menu.pack(side="left", padx=6)
        self.profile_menu["menu"].config(bg=BTN_DARK, fg=TEXT, activebackground=ACCENT,
                                         activeforeground="white", borderwidth=0)

        btn_style = dict(bg=BTN_DARK, fg=TEXT, relief="flat", bd=0,
                         font=("Segoe UI", 9, "bold"), padx=12, pady=6,
                         activebackground=ACCENT, activeforeground="white", cursor="hand2")
        self.profile_buttons = []
        for txt, cmd in [("New", self._new_profile), ("Delete", self._del_profile)]:
            b = _safe_button(pbar, text=txt, command=cmd, **btn_style)
            # rounded button image marker
            b._rounded = True
            b._rounded_size = (72, 36)
            b._rounded_radius = 10
            # reduce horizontal left padding for Delete to bring it closer to New
            # remove New's right padding so Delete moves left
            padx_tuple = (0, 4) if txt == "Delete" else (4, 0)
            b.pack(side="left", padx=padx_tuple)
            try:
                Tooltip(b, f"{txt} profile")
            except Exception:
                logger.debug("Failed to attach tooltip to profile button", exc_info=True)
            self.profile_buttons.append(b)
        # (removed _draw_rounded_button)

        # Canvas
        canvas_frame = tk.Frame(self.root, bg=PANEL, padx=14, pady=14)
        canvas_frame.pack(pady=8, padx=12, fill="both", expand=True)
        self.canvas_frame = canvas_frame
        self.canvas = tk.Canvas(canvas_frame, width=500, height=660, bg=BG, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self._on_canvas_resize)
        self.current_canvas_size = (500, 660)
        self._draw_remote(500, 660)

        # Footer
        self.footer_lbl = tk.Label(self.root, text="Click a button to bind · Press ESC to unbind · Uses SendInput for game compatibility",
                                   bg=PANEL, fg=MUTED, font=("Segoe UI", 8))
        self.footer_lbl.pack(pady=(4,12), padx=12, fill="x")

        # (moved theme_btn to top bar above)
        self.root.bind("<Button-1>", self._on_root_mouse_click, add="+")
        # Bind Alt-based menu mnemonics
        try:
            self._bind_menu_mnemonics()
        except Exception:
            logger.debug("Failed to initialize menu mnemonics", exc_info=True)

    def _draw_dot(self, color):
        self.status_dot.delete("all")
        self.status_dot.create_oval(2, 2, 12, 12, fill=color, outline=color)

    def _report_callback_exception(self, exc, val, tb):
        try:
            logger.exception("Unhandled exception in Tkinter callback", exc_info=(exc, val, tb))
        except Exception:
            # As a last resort, print to stderr
            import traceback
            traceback.print_exception(exc, val, tb)

    def _theme(self, key):
        mode = self.theme_mode_var.get() if hasattr(self, "theme_mode_var") else "light"
        return THEMES.get(mode, THEMES["light"])[key]

    def _style_main_button(self, button):
        # If the button requests a rounded background, try to create rounded images (normal + pressed) using Pillow.
        if getattr(button, "_rounded", False):
            size = getattr(button, "_rounded_size", (80, 36))
            radius = getattr(button, "_rounded_radius", min(size[1] // 2, 12))
            try:
                normal_img, pressed_img = self._create_rounded_button_images(size[0], size[1], radius, self._theme("btn_dark"), self._theme("panel"))
                if normal_img and pressed_img:
                    # Keep references to avoid GC
                    button._rounded_image = normal_img
                    button._rounded_image_pressed = pressed_img
                    button.config(image=normal_img, compound="center", bd=0, highlightthickness=0, relief="flat",
                                  fg=self._theme("button_fg"), bg=self._theme("panel"),
                                  activebackground=self._theme("panel"), activeforeground="white")

                    # Bind press/release to swap images for a rounded-only click animation (only bind once)
                    if not getattr(button, "_rounded_bound", False):
                        def _on_press(ev, btn=button):
                            try:
                                btn.config(image=btn._rounded_image_pressed)
                            except Exception:
                                logger.debug("Failed to apply pressed image", exc_info=True)

                        def _on_release(ev, btn=button):
                            try:
                                btn.config(image=btn._rounded_image)
                            except Exception:
                                logger.debug("Failed to restore normal image", exc_info=True)

                        button.bind("<ButtonPress-1>", _on_press, add="+")
                        button.bind("<ButtonRelease-1>", _on_release, add="+")
                        button.bind("<Leave>", _on_release, add="+")
                        button._rounded_bound = True
                    return
            except Exception:
                # Fall back to normal styling if Pillow not available or something fails
                logger.debug("Rounded button image creation failed", exc_info=True)

        # Default (fallback) styling
        button.config(
            bg=self._theme("btn_dark"),
            fg=self._theme("button_fg"),
            activebackground=self._theme("accent"),
            activeforeground="white",
            bd=0,
            relief="flat",
        )

    def _set_menu_style(self, menu):
        menu.config(
            bg=self._theme("btn_dark"),
            fg=self._theme("button_fg"),
            activebackground=self._theme("accent"),
            activeforeground="white",
            borderwidth=0,
        )

    def _create_rounded_button_images(self, width, height, radius, fill_hex, bg_hex):
        # Generate two images (normal, pressed) for a rounded-rectangle button with transparent corners.
        try:
            pil_image = importlib.import_module("PIL.Image")
            pil_draw = importlib.import_module("PIL.ImageDraw")
            pil_imagetk = importlib.import_module("PIL.ImageTk")
        except Exception:
            return None, None

        def _hex_to_rgb(h):
            h = h.lstrip("#")
            return tuple(int(h[i:i+2], 16) for i in (0, 2, 4))

        def _darken(rgb, amount=0.12):
            return tuple(max(0, int(c * (1 - amount))) for c in rgb)

        fill_rgb = _hex_to_rgb(fill_hex)
        pressed_rgb = _darken(fill_rgb, 0.12)

        # Create images with alpha so corners are transparent
        img = pil_image.new("RGBA", (width, height), (0, 0, 0, 0))
        draw = pil_draw.Draw(img)
        draw.rounded_rectangle((0, 0, width - 1, height - 1), radius=radius, fill=tuple(list(fill_rgb) + [255]))

        img_pressed = pil_image.new("RGBA", (width, height), (0, 0, 0, 0))
        draw_p = pil_draw.Draw(img_pressed)
        draw_p.rounded_rectangle((0, 0, width - 1, height - 1), radius=radius, fill=tuple(list(pressed_rgb) + [255]))

        return pil_imagetk.PhotoImage(img), pil_imagetk.PhotoImage(img_pressed)

    def _draw_theme_toggle(self):
        c = self.theme_btn
        # keep the canvas background matching the top panel so no dark square appears
        c.config(bg=self._theme("panel"))
        c.delete("all")
        c.create_rectangle(0, 0, 48, 48, fill="", outline="", tags="theme_hitbox")
        # slightly smaller bounds and larger radius for rounder corners
        x1, y1, x2, y2, r = 4, 4, 44, 44, 14
        points = [
            x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
            x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
            x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
        ]
        c.create_polygon(
            points,
            smooth=True,
            fill="",
            outline=self._theme("toggle_outline"),
            width=2,
            tags="theme_toggle",
        )
        c.create_text(
            24,
            24,
            text="\u263E" if self.theme_mode_var.get() == "dark" else "\u2600",
            fill=self._theme("button_fg"),
            font=("Segoe UI Symbol", 18, "bold"),
            tags="theme_toggle",
        )
        c.tag_raise("theme_toggle")
        c.tag_raise("theme_hitbox")
        self._raise_theme_button()

    def _raise_theme_button(self):
        try:
            self.root.tk.call("raise", self.theme_btn._w)
        except Exception:
            logger.debug("Could not raise theme button widget", exc_info=True)

    def _on_theme_button_click(self, _event=None):
        self._toggle_theme_mode()

    def _on_root_mouse_click(self, event):
        try:
            bx = self.theme_btn.winfo_rootx()
            by = self.theme_btn.winfo_rooty()
            bw = self.theme_btn.winfo_width()
            bh = self.theme_btn.winfo_height()
            if bw <= 1 or bh <= 1:
                return
            if bx <= event.x_root <= bx + bw and by <= event.y_root <= by + bh:
                self._toggle_theme_mode()
        except Exception:
            logger.debug("Error processing root mouse click", exc_info=True)

    def _apply_theme(self, redraw_remote=False):
        self.root.configure(bg=self._theme("bg"))

        self.menu_row.config(bg=self._theme("bg"))
        self.file_btn.config(bg=self._theme("btn_dark"), fg=self._theme("button_fg"), activebackground=self._theme("accent"), activeforeground="white")
        self.settings_btn.config(bg=self._theme("btn_dark"), fg=self._theme("button_fg"), activebackground=self._theme("accent"), activeforeground="white")
        self._set_menu_style(self.file_btn.menu)
        self._set_menu_style(self.settings_btn.menu)

        self.top_frame.config(bg=self._theme("panel"))
        if self.logo_lbl:
            self.logo_lbl.config(bg=self._theme("panel"))
        self.title_lbl.config(bg=self._theme("panel"), fg=self._theme("title_text"))
        self.status_dot.config(bg=self._theme("panel"))
        self.status_lbl.config(bg=self._theme("panel"), fg=self._theme("text"))
        self.battery_canvas.config(bg=self._theme("panel"))

        self.status_row.config(bg=self._theme("panel"))
        self.profile_bar.config(bg=self._theme("panel"))
        self.profile_lbl.config(bg=self._theme("panel"), fg=self._theme("title_text"))

        self.canvas_frame.config(bg=self._theme("panel"))
        self.canvas.config(bg=self._theme("bg"))
        self.footer_lbl.config(bg=self._theme("panel"), fg=self._theme("muted"))

        self._style_main_button(self.device_btn)
        self._style_main_button(self.player_btn)
        for btn in self.profile_buttons:
            self._style_main_button(btn)

        self.profile_menu.config(
            bg=self._theme("btn_dark"),
            fg=self._theme("button_fg"),
            activebackground=self._theme("accent"),
            activeforeground="white",
        )
        self.profile_menu["menu"].config(
            bg=self._theme("btn_dark"),
            fg=self._theme("button_fg"),
            activebackground=self._theme("accent"),
            activeforeground="white",
            borderwidth=0,
        )
        self._draw_theme_toggle()
        if self.battery_tooltip_label:
            self.battery_tooltip_label.config(bg=self._theme("btn_dark"), fg=self._theme("button_fg"))
            self._update_battery_tooltip_text()

        self._draw_battery_icon()
        if redraw_remote:
            self._draw_remote(*self.current_canvas_size)

    # Keyboard mnemonic helpers: Alt+F and Alt+S open menus
    def _bind_menu_mnemonics(self):
        try:
            self.root.bind_all("<Alt-f>", lambda e: self.file_btn.menu.post(self.file_btn.winfo_rootx(), self.file_btn.winfo_rooty() + self.file_btn.winfo_height()))
            self.root.bind_all("<Alt-s>", lambda e: self.settings_btn.menu.post(self.settings_btn.winfo_rootx(), self.settings_btn.winfo_rooty() + self.settings_btn.winfo_height()))
        except Exception:
            logger.debug("Failed to bind Alt-based mnemonics for menus", exc_info=True)

    def _open_log_file(self):
        try:
            if os.path.exists(LOG_FILE):
                if sys.platform.startswith("win"):
                    os.startfile(LOG_FILE)
                elif sys.platform == "darwin":
                    subprocess.Popen(["open", LOG_FILE])
                else:
                    subprocess.Popen(["xdg-open", LOG_FILE])
            else:
                messagebox.showinfo("Log not found", "Log file not found.", parent=self.root)
        except Exception:
            logger.exception("Failed to open log file")

    def _set_theme_mode(self, mode):
        mode = (mode or "light").lower().strip()
        if mode not in ("light", "dark"):
            mode = "light"
        self.dark_mode_var.set(mode == "dark")
        if self.theme_mode_var.get() == mode:
            self._refresh_tray()
            return
        self.theme_mode_var.set(mode)
        self.dark_mode_var.set(mode == "dark")
        self.config.setdefault("settings", {})["theme_mode"] = mode
        self._apply_theme(redraw_remote=True)
        self._refresh_tray()
        self._save()

    def _on_dark_mode_check(self):
        self._set_theme_mode("dark" if self.dark_mode_var.get() else "light")

    def _toggle_theme_mode(self):
        self._set_theme_mode("dark" if self.theme_mode_var.get() == "light" else "light")

    def _toggle_minimize_to_tray(self):
        self.config.setdefault("settings", {})["minimize_to_tray_on_exit"] = bool(self.minimize_to_tray_var.get())
        self._save()

    def _create_tray_image(self):
        if ensure_tray_support():
            try:
                if os.path.exists(ICON_PATH):
                    return Image.open(ICON_PATH)
            except Exception:
                logger.debug("Failed to load tray icon image", exc_info=True)

            is_dark = self.theme_mode_var.get() == "dark"
            bg = (42, 51, 61, 255) if is_dark else (47, 58, 70, 255)
            panel = (96, 115, 136, 255) if is_dark else (91, 108, 125, 255)
            text = (233, 237, 242, 255) if is_dark else (244, 247, 251, 255)
            img = Image.new("RGBA", (64, 64), bg)
            draw = ImageDraw.Draw(img)
            draw.rounded_rectangle((8, 8, 56, 56), radius=12, fill=panel)
            draw.text((20, 20), "W", fill=text)
            return img
        return None

    def _battery_percent_text(self):
        if self.battery_level is None:
            return "--%"
        return f"{self.battery_level}%"

    def _tray_title(self):
        profile_name = self.profile
        return f"WiiMap | Profile: {profile_name} | Battery: {self._battery_percent_text()}"

    def _build_tray_menu(self):
        profile_items = []
        for pname in self.config["profiles"].keys():
            label = f"* {pname}" if pname == self.profile else pname
            profile_items.append(
                pystray.MenuItem(
                    label,
                    functools.partial(self._tray_select_profile, pname),
                )
            )

        theme_label = "Switch To Light Mode" if self.theme_mode_var.get() == "dark" else "Switch To Dark Mode"

        return pystray.Menu(
            pystray.MenuItem("Open WiiMap", self._tray_open, default=True),
            pystray.MenuItem("Minimize To Tray On Exit", self._tray_toggle_minimize, checked=self._tray_minimize_checked),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(theme_label, self._tray_toggle_theme),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Profiles", pystray.Menu(*profile_items)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Exit", self._tray_exit),
        )

    def _tray_open(self, icon=None, item=None):
        self._run_on_ui_thread(self._restore_from_tray)

    def _tray_exit(self, icon=None, item=None):
        self._run_on_ui_thread(self._shutdown_app, True, icon, True)

    def _tray_toggle_theme(self, icon=None, item=None):
        self._run_on_ui_thread(self._toggle_theme_from_tray)

    def _toggle_theme_from_tray(self):
        self._toggle_theme_mode()
        self._refresh_tray()

    def _tray_minimize_checked(self, item):
        return bool(self.minimize_to_tray_var.get())

    def _tray_toggle_minimize(self, icon=None, item=None):
        self._run_on_ui_thread(self._toggle_minimize_from_tray)

    def _toggle_minimize_from_tray(self):
        self.minimize_to_tray_var.set(not bool(self.minimize_to_tray_var.get()))
        self._toggle_minimize_to_tray()
        self._refresh_tray()

    def _tray_select_profile(self, profile_name, icon=None, item=None):
        self._run_on_ui_thread(self._switch_profile_from_tray, profile_name)

    def _switch_profile_from_tray(self, profile_name):
        self.profile_var.set(profile_name)
        self._switch_profile(profile_name)

    def _refresh_tray(self):
        if self.tray_icon:
            try:
                self.tray_icon.icon = self._create_tray_image()
                self.tray_icon.title = self._tray_title()
                self.tray_icon.menu = self._build_tray_menu()
                self.tray_icon.update_menu()
            except Exception:
                logger.exception("Failed to refresh tray icon")

    def _ensure_tray_icon(self, show_errors=True):
        if not ensure_tray_support():
            if show_errors:
                messagebox.showwarning(
                    "Tray Unavailable",
                    "Minimize to tray requires pystray and Pillow. Minimizing to taskbar instead.",
                    parent=self.root,
                )
            return False

        if self.tray_icon:
            self._refresh_tray()
            return True

        icon_image = self._create_tray_image()
        if not icon_image:
            return False

        try:
            self.tray_icon = pystray.Icon("WiiMap", icon_image, self._tray_title(), self._build_tray_menu())
            try:
                # Preferred startup path on Windows for non-blocking tray lifecycle.
                self.tray_icon.run_detached()
            except Exception:
                self.tray_thread = threading.Thread(target=self.tray_icon.run, daemon=True)
                self.tray_thread.start()
            return True
        except Exception as exc:
            self.tray_icon = None
            if show_errors:
                messagebox.showwarning(
                    "Tray Error",
                    f"Could not start system tray icon. Minimizing to taskbar instead.\n\n{exc}",
                    parent=self.root,
                )
            return False

    def _show_in_tray(self):
        if self._ensure_tray_icon(show_errors=True):
            self.root.withdraw()
            return True
        self.root.iconify()
        return False

    def _restore_from_tray(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def _shutdown_app(self, stop_tray=True, tray_icon_obj=None, force_terminate=False):
        if stop_tray:
            icon_candidates = []
            if tray_icon_obj is not None:
                icon_candidates.append(tray_icon_obj)
            if self.tray_icon is not None and self.tray_icon not in icon_candidates:
                icon_candidates.append(self.tray_icon)

            for icon_ref in icon_candidates:
                try:
                    icon_ref.visible = False
                except Exception:
                    logger.debug("Failed to hide tray icon", exc_info=True)
                try:
                    icon_ref.stop()
                except Exception:
                    logger.debug("Failed to stop tray icon", exc_info=True)
            self.tray_icon = None

        self.running = False
        if self.device:
            self._release_all_held_keys()
            try:
                self.device.close()
            except Exception:
                logger.debug("Failed to close HID device", exc_info=True)

        release_single_instance_lock(self.instance_mutex)
        self.instance_mutex = None
        try:
            self.root.quit()
        except Exception:
            logger.debug("Failed to quit root window", exc_info=True)
        try:
            self.root.destroy()
        except Exception:
            logger.debug("Failed to destroy root window", exc_info=True)

        if force_terminate:
            def _kill_process():
                os._exit(0)

            t = threading.Timer(1.0, _kill_process)
            t.daemon = True
            t.start()

    def _open_devices_and_printers(self):
        shell_guid = "shell:::{A8A91A66-3A7D-4424-8D24-04E180695C7A}"
        try:
            subprocess.Popen(["explorer.exe", shell_guid], shell=False)
            return
        except Exception:
            logger.debug("Failed to open Devices & Printers via explorer", exc_info=True)
        try:
            os.startfile(shell_guid)
            return
        except Exception:
            logger.debug("Failed to open Devices & Printers via os.startfile", exc_info=True)
        try:
            subprocess.Popen(["control.exe", "/name", "Microsoft.DevicesAndPrinters"], shell=False)
            return
        except Exception:
            logger.debug("Failed to open Devices & Printers via control.exe name", exc_info=True)
        try:
            subprocess.Popen("control.exe printers", shell=True)
            return
        except Exception:
            logger.debug("Failed to open Devices & Printers via control.exe printers", exc_info=True)

    def _set_connection_status(self, connected, text=None):
        if connected:
            if text:
                status_text = text
            elif 1 <= self.current_player <= 4:
                status_text = f"Status: Connected - Player {self.current_player}"
            else:
                status_text = "Status: Connected"
            self.status_lbl.config(text=status_text)
            self._draw_dot(self._theme("success"))
            self._draw_battery_icon()
            self.device_btn.pack_forget()
            self.player_btn.pack(side="right")
        else:
            self.status_lbl.config(text=text or "Status: Unconnected")
            self._draw_dot(self._theme("danger"))
            self.current_player = 0
            self.battery_level = None
            self._draw_battery_icon()
            self.device_btn.pack(side="right", padx=(8,0))
            self.player_btn.pack_forget()
        self._refresh_tray()

    def _run_on_ui_thread(self, callback, *args, **kwargs):
        if threading.current_thread() is threading.main_thread():
            callback(*args, **kwargs)
        else:
            self.root.after(0, lambda: callback(*args, **kwargs))

    def _release_all_held_keys(self):
        for vk in list(self.held_vks):
            send_key_up(vk)
            self.held_vks.discard(vk)

    def _rr(self, x1, y1, x2, y2, r, **kw):
        """Rounded rectangle on canvas."""
        c = self.canvas
        pts = [x1+r,y1, x2-r,y1, x2,y1, x2,y1+r, x2,y2-r, x2,y2, x2-r,y2,
               x1+r,y2, x1,y2, x1,y2-r, x1,y1+r, x1,y1]
        return c.create_polygon(pts, smooth=True, **kw)

    def _on_canvas_resize(self, event):
        new_size = (event.width, event.height)
        if new_size != self.current_canvas_size:
            self.current_canvas_size = new_size
            self._draw_remote(event.width, event.height)

    def _switch_player(self):
        if not self.device:
            self._try_connect()
        if not self.device:
            return

        self.current_player = (self.current_player % 4) + 1
        led_values = {1: 0x10, 2: 0x20, 3: 0x40, 4: 0x80}
        led_code = led_values[self.current_player]
        
        try:
            report = [0x11, led_code | 0x01]
            self.device.write(report)
        except IOError:
            try:
                report = [0x00, 0x11, led_code | 0x01]
                self.device.write(report)
            except Exception:
                logger.debug("Failed to send fallback player LED report", exc_info=True)
        
        time.sleep(0.2)
        
        try:
            report = [0x11, led_code]
            self.device.write(report)
        except IOError:
            try:
                report = [0x00, 0x11, led_code]
                self.device.write(report)
            except Exception:
                logger.debug("Failed to send fallback player LED report", exc_info=True)

        self.status_lbl.config(text=f"Status: Connected - Player {self.current_player}")

    def _draw_battery_icon(self):
        self.battery_canvas.delete("all")
        level = self.battery_level

        if level is None:
            color = self._theme("muted")
            level = 0
        elif level > 75:
            color = "#4ade80"
        elif level > 25:
            color = "#facc15"
        else:
            color = "#f87171"

        w, h = 24, 14
        self.battery_canvas.create_rectangle(1, 1, w-4, h-1, fill="", outline=self._theme("muted"), width=1)
        fill_width = max(2, int(((w - 6) * max(0, min(level, 100))) / 100)) if level > 0 else 0
        if fill_width > 0:
            self.battery_canvas.create_rectangle(2, 2, 2 + fill_width, h-2, fill=color, outline=color)
        self.battery_canvas.create_rectangle(w-3, 4, w-1, h-4, fill=self._theme("muted"), outline=self._theme("muted"))
        self._update_battery_tooltip_text()

    def _battery_tooltip_text(self):
        return f"Battery: {self._battery_percent_text()}"

    def _update_battery_tooltip_text(self):
        if self.battery_tooltip_label:
            self.battery_tooltip_label.config(text=self._battery_tooltip_text())

    def _show_battery_tooltip(self, x_root, y_root):
        if self.battery_tooltip and self.battery_tooltip.winfo_exists():
            self._update_battery_tooltip_text()
            self.battery_tooltip.geometry(f"+{x_root+12}+{y_root+12}")
            return

        self.battery_tooltip = tk.Toplevel(self.root)
        try:
            self.battery_tooltip.iconbitmap(ICON_PATH)
        except Exception:
            logger.debug("Failed to set battery tooltip icon", exc_info=True)
        self.battery_tooltip.wm_overrideredirect(True)
        self.battery_tooltip.attributes("-topmost", True)
        self.battery_tooltip.geometry(f"+{x_root+12}+{y_root+12}")
        self.battery_tooltip_label = tk.Label(
            self.battery_tooltip,
            text=self._battery_tooltip_text(),
            bg=self._theme("btn_dark"),
            fg=self._theme("button_fg"),
            relief="solid",
            bd=1,
            padx=6,
            pady=3,
            font=("Segoe UI", 8),
        )
        self.battery_tooltip_label.pack()

    def _hide_battery_tooltip(self):
        if self.battery_tooltip and self.battery_tooltip.winfo_exists():
            self.battery_tooltip.destroy()
        self.battery_tooltip = None
        self.battery_tooltip_label = None

    def _on_battery_hover_enter(self, event):
        self._show_battery_tooltip(event.x_root, event.y_root)

    def _on_battery_hover_move(self, event):
        self._show_battery_tooltip(event.x_root, event.y_root)

    def _on_battery_hover_leave(self, _event=None):
        self._hide_battery_tooltip()

    def _update_battery_level(self):
        if not self.device:
            return
        try:
            try:
                self.device.write([0x15, 0x00])
            except IOError:
                self.device.write([0x00, 0x15, 0x00])

            report = None
            for _ in range(8):
                packet = self.device.read(32)
                if packet and len(packet) >= 7 and packet[0] == 0x20:
                    report = packet
                    break
                time.sleep(0.003)

            if not report:
                return

            battery_raw = report[6]
            # Wii Remote battery byte maps approximately 0x00..0xD0 for usable range.
            percent = int(round((battery_raw / 208.0) * 100))
            self.battery_level = max(0, min(100, percent))
            self._run_on_ui_thread(self._draw_battery_icon)
            self._run_on_ui_thread(self._refresh_tray)
        except Exception:
            logger.exception("Failed to update battery level")

    def _draw_remote(self, width=None, height=None):
        width = width or self.canvas.winfo_width()
        height = height or self.canvas.winfo_height()
        if width <= 0 or height <= 0:
            return

        self.canvas.delete("all")
        self.btn_zones = {}
        self.button_items = {}  # Track button canvas items for animation

        scale = min(width / 500.0, height / 660.0)
        dx = (width - 500.0 * scale) / 2.0
        dy = (height - 660.0 * scale) / 2.0

        def sx(x):
            return int(x * scale + dx)
        def sy(y):
            return int(y * scale + dy)
        def sr(value):
            return max(2, int(value * scale))
        def sf(size, bold=True):
            return ("Segoe UI", max(8, int(size * scale)), "bold" if bold else "normal")

        c = self.canvas
        cx, W = 250, 160

        # Shadow + body
        self._rr(sx(cx-W//2+4), sy(34), sx(cx+W//2+4), sy(624), sr(38), fill=self._theme("remote_shadow"), outline="")
        self._rr(sx(cx-W//2), sy(30), sx(cx+W//2), sy(620), sr(38), fill=self._theme("remote"), outline=self._theme("remote2"), width=2)
        self._rr(sx(cx-W//2+6), sy(36), sx(cx+W//2-6), sy(614), sr(34), fill=self._theme("remote_inner"), outline="")

        # Power button (top left)
        pow_x = cx - W//2 + 28
        pow_y = 55
        c.create_oval(sx(pow_x-8), sy(pow_y-8), sx(pow_x+8), sy(pow_y+8), fill="#D98A8A", outline="#A86161", width=2)

        # D-pad (restore the earlier cross style)
        dcy = 160
        pad_col = self._theme("dpad")
        outline_col = self._theme("dpad_outline")
        radius = sr(14)
        self._rr(sx(cx-18), sy(dcy-70), sx(cx+18), sy(dcy+70), radius, fill=pad_col, outline=outline_col, width=1)
        self._rr(sx(cx-70), sy(dcy-18), sx(cx+70), sy(dcy+18), radius, fill=pad_col, outline=outline_col, width=1)
        for name, zone in [('Up', (cx-32, dcy-70, cx+32, dcy-20)),
                           ('Down', (cx-32, dcy+20, cx+32, dcy+70)),
                           ('Left', (cx-80, dcy-32, cx-20, dcy+32)),
                           ('Right', (cx+20, dcy-32, cx+80, dcy+32))]:
            tag = f"btn_{name}"
            c.create_rectangle(sx(zone[0]), sy(zone[1]), sx(zone[2]), sy(zone[3]), fill="", outline="", tags=tag)
            arr = {'Up':'▲','Down':'▼','Left':'◀','Right':'▶'}[name]
            arr_text = c.create_text((sx(zone[0])+sx(zone[2]))//2, (sy(zone[1])+sy(zone[3]))//2,
                          text=arr, fill=self._theme("button_text"), font=sf(10), anchor="center", tags=tag)
            self.btn_zones[name] = tag
            self.button_items[name] = [arr_text]  # Track for animation
            c.tag_bind(tag, "<Button-1>", lambda e, n=name: self._start_assign(n))

        # A button
        ay = 280
        a_outer = c.create_oval(sx(cx-26), sy(ay-26), sx(cx+26), sy(ay+26), fill=self._theme("button_outer"), outline=self._theme("dpad_outline"), width=2)
        a_inner = c.create_oval(sx(cx-22), sy(ay-22), sx(cx+22), sy(ay+22), fill=self._theme("button_inner"), outline="")
        tag = "btn_A"
        a_text = c.create_text(sx(cx), sy(ay), text="A", fill=self._theme("button_text"), font=sf(15), anchor="center", tags=tag)
        c.create_oval(sx(cx-26), sy(ay-26), sx(cx+26), sy(ay+26), fill="", outline="", tags=tag)
        self.btn_zones['A'] = tag
        self.button_items['A'] = [a_outer, a_inner, a_text]  # Track for animation
        c.tag_bind(tag, "<Button-1>", lambda e: self._start_assign('A'))

        # B button
        by = 340
        b_outer = self._rr(sx(cx-18), sy(by-18), sx(cx+18), sy(by+18), sr(18), fill=self._theme("button_outer"), outline=self._theme("dpad_outline"), width=2)
        b_inner = self._rr(sx(cx-14), sy(by-14), sx(cx+14), sy(by+14), sr(14), fill=self._theme("button_inner"), outline="")
        tag = "btn_B"
        b_text = c.create_text(sx(cx), sy(by), text="B", fill=self._theme("button_text"), font=sf(11), anchor="center", tags=tag)
        self._rr(sx(cx-18), sy(by-18), sx(cx+18), sy(by+18), sr(18), fill="", outline="", tags=tag)
        self.btn_zones['B'] = tag
        self.button_items['B'] = [b_outer, b_inner, b_text]  # Track for animation
        c.tag_bind(tag, "<Button-1>", lambda e: self._start_assign('B'))

        # Minus / Home / Plus row
        row_y = 400
        pm_symbol_size = 11 + (1 if scale > 1.10 else 0) + (1 if scale > 1.40 else 0)
        home_symbol_size = 11 + (3 if scale > 1.15 else 0) + (1 if scale > 1.45 else 0)
        pm_font = ("Segoe UI Symbol", max(9, int(pm_symbol_size * scale)), "normal")
        for name, ox, sz, label in [('Minus', -52, 19, '−'), ('Home', 0, 21, '⌂'), ('Plus', 52, 19, '+')]:
            px = cx + ox
            col = self._theme("home_button") if name == "Home" else self._theme("button_outer")
            btn_outer = c.create_oval(sx(px-sz), sy(row_y-sz), sx(px+sz), sy(row_y+sz), fill=col, outline=self._theme("dpad_outline"), width=1)
            tag = f"btn_{name}"
            if name == "Home":
                home_font = ("Segoe UI Symbol", max(9, int(home_symbol_size * scale)), "normal")
                btn_text = c.create_text(sx(px), sy(row_y - 1), text=label, fill="white", font=home_font, anchor="center", tags=tag)
            else:
                btn_text = c.create_text(sx(px), sy(row_y), text=label, fill="white", font=pm_font, anchor="center", tags=tag)
            c.create_oval(sx(px-sz), sy(row_y-sz), sx(px+sz), sy(row_y+sz), fill="", outline="", tags=tag)
            self.btn_zones[name] = tag
            self.button_items[name] = [btn_outer, btn_text]  # Track for animation
            c.tag_bind(tag, "<Button-1>", lambda e, n=name: self._start_assign(n))

        # 1 and 2 buttons
        for name, by in [('One', 470), ('Two', 520)]:
            btn_outer = c.create_oval(sx(cx-22), sy(by-22), sx(cx+22), sy(by+22), fill=self._theme("button_inner"), outline=self._theme("dpad_outline"), width=1)
            tag = f"btn_{name}"
            lbl = "1" if name == "One" else "2"
            btn_text = c.create_text(sx(cx), sy(by), text=lbl, fill=self._theme("button_text"), font=sf(12), anchor="center", tags=tag)
            c.create_oval(sx(cx-22), sy(by-22), sx(cx+22), sy(by+22), fill="", outline="", tags=tag)
            self.btn_zones[name] = tag
            self.button_items[name] = [btn_outer, btn_text]  # Track for animation
            c.tag_bind(tag, "<Button-1>", lambda e, n=name: self._start_assign(n))

        # Speaker grille
        for i in range(5):
            gy = 570 + i * 8
            c.create_line(sx(cx-20), sy(gy), sx(cx+20), sy(gy), fill=self._theme("speaker"), width=max(1, sr(1)))

        # Draw binding labels
        self.bind_labels = {}

        # Show clickable cursor when hovering any bindable button region.
        for tag in self.btn_zones.values():
            c.tag_bind(tag, "<Enter>", self._on_bind_hover_enter)
            c.tag_bind(tag, "<Leave>", self._on_bind_hover_leave)

        label_positions = {
            'Up': (cx+100, 110), 'Down': (cx+100, 210), 'Left': (cx-120, 160), 'Right': (cx+120, 160),
            'A': (cx+110, 280), 'B': (cx+100, 340),
            'Minus': (cx-100, 400), 'Home': (cx, 430), 'Plus': (cx+100, 400),
            'One': (cx+90, 470), 'Two': (cx+90, 520),
        }
        for name, (lx, ly) in label_positions.items():
            bound = self.bindings.get(name, "")
            txt = bound.upper() if bound else "---"
            col = self._theme("title_text") if bound else self._theme("muted")
            tid = c.create_text(sx(lx), sy(ly), text=txt, fill=col, font=sf(8), tags=name)
            self.bind_labels[name] = tid

        # Assignment prompt
        self.assign_text = c.create_text(sx(cx), sy(650), text="", fill=self._theme("assign_text"), font=sf(10))

    def _update_label(self, name):
        bound = self.bindings.get(name, "")
        txt = bound.upper() if bound else "---"
        col = self._theme("title_text") if bound else self._theme("muted")
        self.canvas.itemconfig(self.bind_labels[name], text=txt, fill=col)

    def _on_bind_hover_enter(self, _event=None):
        self.canvas.config(cursor="hand2")

    def _on_bind_hover_leave(self, _event=None):
        self.canvas.config(cursor="")

    # ── Assignment ──
    def _start_assign(self, name):
        self.assigning = name
        self.canvas.itemconfig(self.assign_text, text=f"Press a key for [{name}] · ESC to unbind")
        self.root.bind("<Key>", self._on_key)

    def _on_key(self, event):
        if not self.assigning:
            return
        name = self.assigning

        if event.keysym == "Escape":
            self.assigning = None
            self.root.unbind("<Key>")
            self.bindings.pop(name, None)
        else:
            # Normalize the key name
            key = event.keysym.lower()
            # Map common keysym names
            sym_map = {'return': 'enter', 'shift_l': 'shift', 'shift_r': 'shift',
                       'control_l': 'ctrl', 'control_r': 'ctrl', 'alt_l': 'alt', 'alt_r': 'alt',
                       'prior': 'pageup', 'next': 'pagedown'}
            key = sym_map.get(key, key)
            if key_name_to_vk(key) == 0:
                self.canvas.itemconfig(self.assign_text, text=f"Unknown key: {key}")
                return
            self.bindings[name] = key
            self.assigning = None
            self.root.unbind("<Key>")

        self._update_label(name)
        self._save()
        self.canvas.itemconfig(self.assign_text, text=f"{'Unbound' if name not in self.bindings else 'Bound'} [{name}]")

    # ── Profiles ──
    def _switch_profile(self, pname):
        self.profile = pname
        self.config["active_profile"] = pname
        self.bindings = dict(self.config["profiles"].get(pname, {}))
        for n in self.btn_zones:
            self._update_label(n)
        self._refresh_tray()
        self._save()

    def _new_profile(self):
        w = tk.Toplevel(self.root, bg=self._theme("panel"))
        try:
            w.iconbitmap(ICON_PATH)
        except Exception:
            logger.debug("Failed to set icon for New Profile dialog", exc_info=True)
        w.title("New Profile")
        w.geometry("260x120")
        w.transient(self.root)
        w.grab_set()
        tk.Label(w, text="Profile Name:", bg=self._theme("panel"), fg=self._theme("text"), font=("Segoe UI", 10)).pack(pady=8)
        e = tk.Entry(w, bg=self._theme("btn_dark"), fg=self._theme("text"), insertbackground=self._theme("text"), font=("Segoe UI", 10), relief="flat")
        e.pack(padx=16, fill="x")
        e.focus_set()
        def create():
            n = e.get().strip()
            if not n:
                messagebox.showwarning("Invalid name", "Profile name cannot be empty.", parent=w)
                return
            if n in self.config["profiles"]:
                messagebox.showwarning("Duplicate profile", "A profile with that name already exists.", parent=w)
                return
            self.config["profiles"][n] = {}
            self._save()
            self._refresh_profiles()
            self.profile_var.set(n)
            self._switch_profile(n)
            w.destroy()
        w.bind("<Return>", lambda e: create())
        w.bind("<Escape>", lambda e: w.destroy())
        tk.Button(w, text="Create", command=create, bg=self._theme("accent"), fg="white", relief="flat",
                  font=("Segoe UI", 9, "bold")).pack(pady=8)

    def _del_profile(self):
        if self.profile == "Default":
            if not self.bindings:
                return
            if not messagebox.askyesno("Clear Default Profile",
                                       "Clear all bindings in the Default profile?",
                                       parent=self.root):
                return
            self.bindings.clear()
            self.config["profiles"]["Default"] = {}
            for n in self.btn_zones:
                self._update_label(n)
            self._save()
            return

        if not messagebox.askyesno("Delete Profile",
                                   f"Delete profile '{self.profile}'?",
                                   parent=self.root):
            return

        del self.config["profiles"][self.profile]
        self._refresh_profiles()

        target = "Default" if "Default" in self.config["profiles"] else next(iter(self.config["profiles"]), "Default")
        if target not in self.config["profiles"]:
            self.config["profiles"][target] = {}
        self.profile_var.set(target)
        self._switch_profile(target)

    def _unique_profile_name(self, base_name):
        base_name = base_name.strip() or "Imported Profile"
        if base_name not in self.config["profiles"]:
            return base_name
        idx = 2
        while f"{base_name} ({idx})" in self.config["profiles"]:
            idx += 1
        return f"{base_name} ({idx})"

    def _export_profile_file(self):
        default_name = f"{self.profile}{PROFILE_FILE_EXTENSION}"
        path = filedialog.asksaveasfilename(
            parent=self.root,
            title="Save Profile As",
            defaultextension=PROFILE_FILE_EXTENSION,
            initialfile=default_name,
            filetypes=[("Profile Files", f"*{PROFILE_FILE_EXTENSION}"), ("All Files", "*.*")],
        )
        if not path:
            return

        payload = {
            "format": "WiiMapProfile",
            "version": 1,
            "profile_name": self.profile,
            "bindings": dict(self.bindings),
        }
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
            messagebox.showinfo("Profile Saved", f"Saved profile '{self.profile}' to:\n{path}", parent=self.root)
        except Exception as exc:
            messagebox.showerror("Save Failed", f"Could not save profile file.\n\n{exc}", parent=self.root)

    def _import_profile_file(self):
        path = filedialog.askopenfilename(
            parent=self.root,
            title="Import Profile",
            filetypes=[("Profile Files", f"*{PROFILE_FILE_EXTENSION}"), ("All Files", "*.*")],
        )
        if not path:
            return

        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except Exception as exc:
            messagebox.showerror("Import Failed", f"Could not read profile file.\n\n{exc}", parent=self.root)
            return

        if isinstance(data, dict) and isinstance(data.get("bindings"), dict):
            imported_bindings = data.get("bindings", {})
            base_name = str(data.get("profile_name") or "").strip() or os.path.splitext(os.path.basename(path))[0]
        elif isinstance(data, dict):
            imported_bindings = data
            base_name = os.path.splitext(os.path.basename(path))[0]
        else:
            messagebox.showerror("Import Failed", "Invalid profile format.", parent=self.root)
            return

        sanitized = {}
        for btn, key in imported_bindings.items():
            if not isinstance(btn, str) or not isinstance(key, str):
                continue
            if btn not in WII_BUTTONS:
                continue
            normalized = key.lower().strip()
            if key_name_to_vk(normalized):
                sanitized[btn] = normalized

        if not sanitized:
            messagebox.showerror("Import Failed", "No valid button bindings were found in this file.", parent=self.root)
            return

        target_name = base_name.strip() or "Imported Profile"
        if target_name in self.config["profiles"]:
            overwrite = messagebox.askyesno(
                "Profile Exists",
                f"Profile '{target_name}' already exists. Overwrite it?",
                parent=self.root,
            )
            if not overwrite:
                target_name = self._unique_profile_name(target_name)

        self.config["profiles"][target_name] = sanitized
        self._refresh_profiles()
        self.profile_var.set(target_name)
        self._switch_profile(target_name)
        self.canvas.itemconfig(self.assign_text, text=f"Imported profile [{target_name}]")
        messagebox.showinfo("Profile Imported", f"Imported {len(sanitized)} binding(s) into '{target_name}'.", parent=self.root)

    def _refresh_profiles(self):
        menu = self.profile_menu["menu"]
        menu.delete(0, "end")
        for p in self.config["profiles"]:
            menu.add_command(label=p, command=lambda v=p: (self.profile_var.set(v), self._switch_profile(v)))
        self._refresh_tray()

    def _save(self):
        self.config["profiles"][self.profile] = dict(self.bindings)
        if not save_config(self.config):
            messagebox.showerror("Save Failed", "Could not save config to disk.", parent=self.root)

    # ── Wii Remote ──
    def _try_connect(self):
        if not HID_AVAILABLE:
            self.device = None
            self._run_on_ui_thread(self._set_connection_status, False, "Status: HID library not installed")
            return

        # Try to open any Wii remote HID device by vendor/product or name
        try:
            # If the device is already open and alive, keep it
            if self.device:
                try:
                    self.device.read(1)
                    self._run_on_ui_thread(self._set_connection_status, True)
                    return
                except Exception:
                    try:
                        self.device.close()
                    except Exception:
                        logger.debug("Failed to close stale device", exc_info=True)
                    self.device = None

            for dev_info in hid.enumerate():
                vid = dev_info.get('vendor_id') or dev_info.get('vendorId')
                pid = dev_info.get('product_id') or dev_info.get('productId')
                name = dev_info.get('product_string') or dev_info.get('productString') or ''
                if vid == WII_VENDOR and pid in WII_PRODUCTS:
                    path = dev_info.get('path') or dev_info.get('device_path')
                    if path:
                        d = hid.device()
                        d.open_path(path)
                    else:
                        d = hid.device()
                        d.open(vid, pid)
                    d.set_nonblocking(True)
                    self.device = d
                    self._run_on_ui_thread(self._set_connection_status, True)
                    return
                if name and 'Nintendo RVL-CNT-01' in name:
                    path = dev_info.get('path') or dev_info.get('device_path')
                    try:
                        d = hid.device()
                        if path:
                            d.open_path(path)
                        else:
                            d.open(vid, pid)
                        d.set_nonblocking(True)
                        self.device = d
                        self._run_on_ui_thread(self._set_connection_status, True)
                        return
                    except Exception:
                        continue
        except Exception:
            logger.exception("Error while enumerating HID devices")

        self.device = None
        self._run_on_ui_thread(self._set_connection_status, False)

    def _start_listener(self):
        t = threading.Thread(target=self._listen_loop, daemon=True)
        t.start()

    def _listen_loop(self):
        battery_counter = 0
        while self.running:
            if not self.device:
                self._try_connect()
                time.sleep(1)
                continue
            try:
                battery_counter += 1
                if battery_counter >= 100:
                    self._update_battery_level()
                    battery_counter = 0
                
                data = self.device.read(64)
                if data and len(data) >= 4 and data[0] == 0x30:
                    btns = [data[1], data[2]]
                    current = set()
                    for name, (idx, mask) in WII_BUTTONS.items():
                        if btns[idx] & mask:
                            current.add(name)

                    # Newly pressed
                    for name in current - self.pressed:
                        key = self.bindings.get(name, "")
                        if key:
                            vk = key_name_to_vk(key)
                            if vk:
                                send_key_down(vk)
                                self.held_vks.add(vk)
                        self.root.after(0, lambda n=name: self._flash(n))

                    # Released
                    for name in self.pressed - current:
                        key = self.bindings.get(name, "")
                        if key:
                            vk = key_name_to_vk(key)
                            if vk and vk in self.held_vks:
                                send_key_up(vk)
                                self.held_vks.discard(vk)
                        self.root.after(0, lambda n=name: self._animate_button_press(n, False))

                    self.pressed = current
            except Exception:
                self._release_all_held_keys()
                self.pressed = set()
                self.device = None
                self.root.after(0, lambda: self._set_connection_status(False))
            time.sleep(0.008)

    def _flash(self, name):
        """Animate button press and keep it depressed while held."""
        self._animate_button_press(name, True)

    def _set_button_pressed_visual(self, name, pressed):
        if name in self.button_items:
            for item_id in self.button_items[name]:
                try:
                    if not hasattr(self, 'orig_colors'):
                        self.orig_colors = {}
                    if item_id not in self.orig_colors:
                        item_type = self.canvas.type(item_id)
                        if item_type == 'text':
                            self.orig_colors[item_id] = (self.canvas.itemcget(item_id, 'fill'), None)
                        else:
                            self.orig_colors[item_id] = (
                                self.canvas.itemcget(item_id, 'fill'),
                                self.canvas.itemcget(item_id, 'outline'),
                            )

                    item_type = self.canvas.type(item_id)
                    if pressed:
                        if not hasattr(self, '_press_scaled'):
                            self._press_scaled = {}
                        if not self._press_scaled.get(item_id, False):
                            bbox = self.canvas.bbox(item_id)
                            if bbox:
                                cx = (bbox[0] + bbox[2]) / 2
                                cy = (bbox[1] + bbox[3]) / 2
                                self.canvas.scale(item_id, cx, cy, 0.94, 0.94)
                                self._press_scaled[item_id] = True
                        if item_type == 'text' and len(self.button_items[name]) > 1:
                            pass
                        elif item_type == 'text':
                            self.canvas.itemconfig(item_id, fill='#6f6f6f')
                        else:
                            self.canvas.itemconfig(item_id, fill='#8a8a8a', outline='#666666')
                    else:
                        if hasattr(self, '_press_scaled') and self._press_scaled.get(item_id, False):
                            bbox = self.canvas.bbox(item_id)
                            if bbox:
                                cx = (bbox[0] + bbox[2]) / 2
                                cy = (bbox[1] + bbox[3]) / 2
                                self.canvas.scale(item_id, cx, cy, 1/0.94, 1/0.94)
                            self._press_scaled[item_id] = False
                        fill, outline = self.orig_colors[item_id]
                        if item_type == 'text':
                            self.canvas.itemconfig(item_id, fill=fill)
                        else:
                            self.canvas.itemconfig(item_id, fill=fill, outline=outline)
                except Exception:
                    logger.debug("Error while updating button visuals", exc_info=True)

    def _animate_button_press(self, name, pressed):
        """Keep a button visually depressed while the Wii input stays active."""
        self._set_button_pressed_visual(name, pressed)

    def _on_close(self):
        try:
            minimize_to_tray = bool(self.minimize_to_tray_var.get())
            self.config.setdefault("settings", {})["minimize_to_tray_on_exit"] = minimize_to_tray
            if minimize_to_tray:
                self._show_in_tray()
                return
            self._shutdown_app()
        except Exception:
            self._shutdown_app()

if __name__ == "__main__":
    # Synced from working EXE on 2026-04-26 to restore fixed behavior
    root = tk.Tk()
    app = WiiRemoteApp(root)
    if app.startup_ok:
        root.mainloop()
