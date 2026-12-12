"""App Registrar - register a portable Windows app in Settings / Start / Search.

The tool is intentionally self-contained and uses only the Python standard
library at runtime.  It writes per-user (HKCU) registration data, so no
administrator rights are required.

Registration:
  * HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\<id>
  * %APPDATA%\\Microsoft\\Windows\\Start Menu\\Programs\\<name>.lnk

Uninstall:
  * unregisters the app and deletes everything inside the app's own folder.
  * the parent folder is never touched.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

import tkinter as tk
import tkinter.font as tkfont
from tkinter import filedialog, messagebox

try:
    import winreg
except ImportError:  # pragma: no cover - Windows only
    winreg = None

APP_NAME = "AppRegistrar"
APP_TITLE = "应用注册工具"
APP_VERSION = "1.0.0"
UNINSTALL_ROOT = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008

BG = "#0B1220"
CARD = "#121C2F"
FIELD = "#0E1728"
BORDER = "#22304A"
TEXT = "#EEF2FF"
MUTED = "#8B98B8"
SUBTLE = "#64718C"
ACCENT = "#7A6CFF"
ACCENT_HOVER = "#8C80FF"
GREEN = "#42D392"
AMBER = "#F2B84B"
RED = "#FF6B6B"

FONT = "Microsoft YaHei UI"


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def resource_path(relative: str) -> str:
    base = getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)
    return str(Path(base) / relative)


def app_data_dir() -> Path:
    root = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(root) / APP_NAME


def shortcut_dir() -> Path:
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs"


def sanitize_filename(name: str, fallback: str = "App") -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip().rstrip(".")
    return name or fallback


def friendly_path(path: Path, width: int = 64) -> str:
    """Shorten long paths in the notice; full paths appear in confirmations."""
    text = str(path)
    if len(text) <= width:
        return text
    parts = path.parts
    if len(parts) >= 5:
        head = parts[0] + "\\".join(parts[1:3])
        tail = "\\".join(parts[-2:])
        shortened = f"{head}\\…\\{tail}"
        if len(shortened) <= width:
            return shortened
    return text[: width - 1] + "…"


def registration_id(exe: Path) -> str:
    digest = hashlib.sha1(str(exe.resolve()).lower().encode("utf-8")).hexdigest()[:12]
    return f"AppReg_{digest}"


def registration_path(exe: Path) -> str:
    return f"{UNINSTALL_ROOT}\\{registration_id(exe)}"


def icon_spec(path: str | Path) -> str:
    p = Path(path)
    if p.suffix.lower() == ".exe":
        return f'"{p}",0'
    return str(p)


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def protected_folder(folder: Path) -> str | None:
    """Refuse folder-wide deletes in common shared folders."""
    try:
        folder = folder.resolve()
    except OSError:
        return "路径无效"
    home = Path.home().resolve()
    protected = {
        home,
        home / "Desktop",
        home / "Documents",
        home / "Downloads",
        home / "Pictures",
        home / "Music",
        home / "Videos",
        Path(os.environ.get("SystemRoot", r"C:\Windows")),
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")),
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
    }
    if folder.parent == folder:
        return "不能删除磁盘根目录"
    if folder in protected:
        return "请把程序放在独立子文件夹中，而不是桌面、文档或用户根目录"
    if len(folder.parts) <= 2:
        return "目录层级过浅，为安全起见拒绝删除"
    return None


def estimate_size_kb(folder: Path) -> int:
    total = 0
    try:
        for root, _dirs, files in os.walk(folder):
            for name in files:
                try:
                    total += os.path.getsize(os.path.join(root, name))
                except OSError:
                    pass
    except OSError:
        pass
    return max(1, total // 1024)


# --------------------------------------------------------------------------
# registry / shortcut operations
# --------------------------------------------------------------------------

def _query_value(key_path: str, name: str) -> str | None:
    if winreg is None:
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            value, _kind = winreg.QueryValueEx(key, name)
            return str(value)
    except OSError:
        return None


def registration_info(exe: Path) -> dict | None:
    if winreg is None:
        return None
    path = registration_path(exe)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            def get(name):
                try:
                    return winreg.QueryValueEx(key, name)[0]
                except OSError:
                    return None

            return {
                "key": path,
                "id": registration_id(exe),
                "name": get("DisplayName") or exe.stem,
                "icon": get("DisplayIcon") or "",
                "version": get("DisplayVersion") or "",
                "publisher": get("Publisher") or "",
                "folder": get("InstallLocation") or str(exe.parent),
                "shortcut": get("StartMenuShortcut") or "",
                "uninstall": get("UninstallString") or "",
            }
    except OSError:
        return None


def create_shortcut(lnk: Path, exe: Path, folder: Path, display_name: str, icon: Path) -> None:
    lnk.parent.mkdir(parents=True, exist_ok=True)
    script = r"""
$ErrorActionPreference = 'Stop'
$ws = New-Object -ComObject WScript.Shell
$sc = $ws.CreateShortcut($env:APPREG_LNK)
$sc.TargetPath = $env:APPREG_EXE
$sc.WorkingDirectory = $env:APPREG_WORKDIR
$sc.IconLocation = $env:APPREG_ICON
$sc.Description = $env:APPREG_DESC
$sc.Save()
"""
    env = os.environ.copy()
    env.update(
        {
            "APPREG_LNK": str(lnk),
            "APPREG_EXE": str(exe),
            "APPREG_WORKDIR": str(folder),
            "APPREG_ICON": f"{icon},0",
            "APPREG_DESC": display_name,
        }
    )
    result = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            script,
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        creationflags=CREATE_NO_WINDOW,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise RuntimeError(f"创建开始菜单快捷方式失败：{detail or '未知错误'}")


def uninstaller_base() -> list[str]:
    """Return a command prefix for an uninstaller located outside the app folder."""
    if getattr(sys, "frozen", False):
        target = app_data_dir() / "AppRegistrar.exe"
        source = Path(sys.executable)
        try:
            if source.resolve() != target.resolve():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
        except OSError as exc:
            raise RuntimeError(f"无法准备卸载程序：{exc}") from exc
        return [str(target)]
    python = Path(sys.executable)
    pythonw = python.with_name("pythonw.exe")
    return [str(pythonw if pythonw.exists() else python), str(Path(__file__).resolve())]


def uninstall_args(folder: Path, key: str, shortcut: Path, name: str) -> list[str]:
    return [
        "--uninstall",
        "--folder",
        str(folder),
        "--key",
        key,
        "--shortcut",
        str(shortcut),
        "--name",
        name,
    ]


def register_app(
    exe_path: str | Path,
    display_name: str = "",
    icon_path: str | Path | None = None,
    version: str = "1.0.0",
    publisher: str = "",
) -> dict:
    if winreg is None:
        raise RuntimeError("仅支持 Windows")
    exe = Path(exe_path).expanduser()
    if not exe.is_file() or exe.suffix.lower() != ".exe":
        raise ValueError("请选择一个有效的 .exe 程序")
    exe = exe.resolve()
    folder = exe.parent
    reason = protected_folder(folder)
    if reason:
        raise ValueError(f"无法注册：{reason}")

    name = (display_name or exe.stem).strip() or exe.stem
    icon = Path(icon_path).expanduser() if icon_path else exe
    if not icon.is_file() or icon.suffix.lower() not in (".ico", ".exe"):
        icon = exe

    shortcut = shortcut_dir() / f"{sanitize_filename(name, exe.stem)}.lnk"
    old = registration_info(exe)
    if old and old.get("shortcut") and old["shortcut"] != str(shortcut):
        try:
            Path(old["shortcut"]).unlink(missing_ok=True)
        except OSError:
            pass

    create_shortcut(shortcut, exe, folder, name, icon)

    helper = uninstaller_base()
    key = registration_path(exe)
    args = uninstall_args(folder, key, shortcut, name)
    uninstall_cmd = subprocess.list2cmdline(helper + args)
    quiet_cmd = subprocess.list2cmdline(helper + args + ["--yes", "--quiet"])

    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_WRITE) as reg:
        def set_sz(value_name, value):
            winreg.SetValueEx(reg, value_name, 0, winreg.REG_SZ, str(value))

        set_sz("DisplayName", name)
        set_sz("DisplayIcon", icon_spec(icon))
        set_sz("DisplayVersion", (version or "").strip() or "1.0.0")
        set_sz("Publisher", (publisher or "").strip())
        set_sz("InstallLocation", str(folder))
        set_sz("UninstallString", uninstall_cmd)
        set_sz("QuietUninstallString", quiet_cmd)
        set_sz("InstallDate", date.today().strftime("%Y%m%d"))
        set_sz("StartMenuShortcut", str(shortcut))
        set_sz("AppExePath", str(exe))
        winreg.SetValueEx(reg, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(reg, "NoRepair", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(reg, "EstimatedSize", 0, winreg.REG_DWORD, estimate_size_kb(folder))

    return {
        "key": key,
        "name": name,
        "shortcut": str(shortcut),
        "folder": str(folder),
        "uninstall": uninstall_cmd,
    }


def _remove_registry(key: str) -> None:
    if winreg is None:
        return
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
    except FileNotFoundError:
        pass
    except OSError:
        # Try value-by-value deletion if an unknown subkey exists.
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_ALL_ACCESS) as reg:
                while True:
                    try:
                        winreg.DeleteValue(reg, winreg.EnumValue(reg, 0)[0])
                    except OSError:
                        break
        except OSError:
            pass


def _remove_tree(path: Path, errors: list[str]) -> None:
    try:
        if path.is_symlink() or getattr(path, "is_junction", lambda: False)() or path.is_file():
            path.unlink()
            return
        if path.is_dir():
            with os.scandir(path) as entries:
                for entry in entries:
                    _remove_tree(Path(entry.path), errors)
            path.rmdir()
    except OSError as exc:
        # Retry once after clearing the read-only bit (common for copied files).
        try:
            os.chmod(path, stat.S_IWRITE)
            if path.is_dir():
                with os.scandir(path) as entries:
                    for entry in entries:
                        _remove_tree(Path(entry.path), errors)
                path.rmdir()
            else:
                path.unlink()
            return
        except OSError:
            pass
        errors.append(f"{path}: {exc}")


def purge_folder(folder: str | Path) -> list[str]:
    """Delete the contents of *folder*, then the empty folder itself.

    The parent folder is never enumerated or modified.  A few retries cover
    the short window in which the GUI process is still exiting and holds its
    own exe open.
    """
    target = Path(folder)
    if not target.exists():
        return []
    reason = protected_folder(target)
    if reason:
        return [reason]
    target = target.resolve()
    errors: list[str] = []
    for attempt in range(4):
        errors = []
        try:
            children = list(target.iterdir())
        except OSError as exc:
            if not target.exists():
                return []
            errors.append(f"{target}: {exc}")
            children = []
        for child in children:
            _remove_tree(child, errors)
        try:
            target.rmdir()
        except OSError as exc:
            if target.exists():
                errors.append(f"{target}: {exc}")
        if not target.exists():
            return []
        if attempt < 3:
            time.sleep(0.45)
    return errors


def unregister_app(folder: str | Path, key: str = "", shortcut: str = "", purge: bool = True) -> list[str]:
    errors: list[str] = []
    if key:
        _remove_registry(key)
    if shortcut:
        try:
            Path(shortcut).unlink(missing_ok=True)
        except OSError as exc:
            errors.append(f"{shortcut}: {exc}")
    if purge:
        errors.extend(purge_folder(folder))
    return errors


# --------------------------------------------------------------------------
# GUI
# --------------------------------------------------------------------------

def dark_titlebar(win: tk.Misc) -> None:
    try:
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        value = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(value), 4)
    except Exception:
        pass


def round_window(win: tk.Misc) -> None:
    """Ask Windows 11 DWM for rounded window corners."""
    try:
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        preference = ctypes.c_int(2)  # DWMWCP_ROUND
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 33, ctypes.byref(preference), ctypes.sizeof(preference)
        )
    except Exception:
        pass


def _paint_rrect(canvas: tk.Canvas, x1, y1, x2, y2, radius, fill, tags=None):
    r = min(radius, (x2 - x1) // 2, (y2 - y1) // 2)
    kw = {"fill": fill, "outline": ""}
    if tags:
        kw["tags"] = tags
    canvas.create_rectangle(x1 + r, y1, x2 - r, y2, **kw)
    canvas.create_rectangle(x1, y1 + r, x2, y2 - r, **kw)
    canvas.create_oval(x1, y1, x1 + 2 * r, y1 + 2 * r, **kw)
    canvas.create_oval(x2 - 2 * r, y1, x2, y1 + 2 * r, **kw)
    canvas.create_oval(x1, y2 - 2 * r, x1 + 2 * r, y2, **kw)
    canvas.create_oval(x2 - 2 * r, y2 - 2 * r, x2, y2, **kw)


class RoundedButton(tk.Canvas):
    """Flat canvas button with a genuinely rounded background."""

    def __init__(
        self,
        parent,
        text: str,
        command,
        *,
        fill: str,
        hover: str,
        fg: str,
        font_size: int = 9,
        weight: str = "normal",
        padx: int = 14,
        pady: int = 7,
        radius: int = 10,
    ):
        bg = parent.cget("bg")
        super().__init__(parent, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self._command = command
        self._fill = fill
        self._hover = hover
        self._fg = fg
        self._padx = padx
        self._pady = pady
        self._radius = radius
        self._enabled = True
        self._hovering = False
        self._text = text
        self._font = tkfont.Font(family=FONT, size=font_size, weight=weight)
        self._measure()
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonRelease-1>", self._on_release)
        self._draw()

    def _measure(self):
        width = self._font.measure(self._text) + self._padx * 2
        height = self._font.metrics("linespace") + self._pady * 2
        super().configure(width=width, height=height)

    def _draw(self):
        self.delete("all")
        w = int(self.cget("width"))
        h = int(self.cget("height"))
        fill = self._hover if self._hovering and self._enabled else self._fill
        if not self._enabled:
            fill = "#263249"
        _paint_rrect(self, 0, 0, w, h, self._radius, fill)
        self.create_text(
            w // 2,
            h // 2,
            text=self._text,
            fill=self._fg if self._enabled else SUBTLE,
            font=self._font,
        )

    def _on_enter(self, _event=None):
        self._hovering = True
        if self._enabled:
            self._draw()

    def _on_leave(self, _event=None):
        self._hovering = False
        self._draw()

    def _on_release(self, event):
        if not self._enabled:
            return
        if 0 <= event.x <= int(self.cget("width")) and 0 <= event.y <= int(self.cget("height")):
            self._command()

    def configure(self, **kw):
        text = kw.pop("text", None)
        state = kw.pop("state", None)
        if text is not None:
            self._text = text
            self._measure()
        if state is not None:
            self._enabled = state != "disabled"
        if kw:
            super().configure(**kw)
        self._draw()

    config = configure


class RoundedEntry(tk.Canvas):
    """Entry with a rounded field background and a focus ring."""

    def __init__(self, parent, textvariable, *, height: int = 26):
        bg = parent.cget("bg")
        super().__init__(parent, bg=bg, height=height, highlightthickness=0, bd=0)
        self._field = FIELD
        self._radius = 8
        self._focused = False
        self.entry = tk.Entry(
            self,
            textvariable=textvariable,
            bg=FIELD,
            fg=TEXT,
            insertbackground=TEXT,
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=(FONT, 10),
        )
        self.entry.place(x=10, y=3, relwidth=1, width=-20, height=height - 6)
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Button-1>", lambda _e: self.entry.focus_set())
        self.entry.bind("<FocusIn>", self._focus_in)
        self.entry.bind("<FocusOut>", self._focus_out)
        self._draw()

    def _draw(self):
        self.delete("all")
        w = max(self.winfo_width(), 10)
        h = max(self.winfo_height(), 10)
        border = ACCENT if self._focused else BORDER
        _paint_rrect(self, 0, 0, w, h, self._radius, border)
        _paint_rrect(self, 1, 1, w - 1, h - 1, self._radius - 1, FIELD)

    def _focus_in(self, _event=None):
        self._focused = True
        self._draw()

    def _focus_out(self, _event=None):
        self._focused = False
        self._draw()

    def get(self) -> str:
        return self.entry.get()

    def set(self, value: str) -> None:
        self.entry.delete(0, "end")
        self.entry.insert(0, value)


class RoundedPanel(tk.Canvas):
    """Canvas-backed panel with rounded corners and a normal Frame inside."""

    def __init__(self, parent, *, fill, outline, radius=12, padx=18, pady=16):
        super().__init__(parent, bg=parent.cget("bg"), highlightthickness=0, bd=0, height=2)
        self._fill = fill
        self._outline = outline
        self._radius = radius
        self._padx = padx
        self._pady = pady
        self.inner = tk.Frame(self, bg=fill)
        self._window = self.create_window(padx, pady, anchor="nw", window=self.inner)
        self.inner.bind("<Configure>", self._sync)
        self.bind("<Configure>", self._sync)

    def _sync(self, _event=None):
        width = self.winfo_width()
        if width <= 1:
            return
        self.itemconfigure(self._window, width=max(width - 2 * self._padx, 1))
        height = self.inner.winfo_reqheight() + 2 * self._pady
        if height > 1 and int(self.cget("height")) != height:
            super().configure(height=height)
        self._draw(width, max(height, int(self.cget("height"))))

    def _draw(self, width, height):
        self.delete("bg")
        _paint_rrect(self, 0, 0, width, height, self._radius, self._outline, tags="bg")
        _paint_rrect(
            self, 1, 1, width - 1, height - 1, self._radius - 1, self._fill, tags="bg"
        )
        self.tag_lower("bg")


class RegistrarApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("660x600")
        self.resizable(False, False)
        self.configure(bg=BG)
        try:
            self.iconbitmap(resource_path("assets/appreg.ico"))
        except tk.TclError:
            pass
        self.exe_var = tk.StringVar()
        self.name_var = tk.StringVar()
        self.icon_var = tk.StringVar()
        self.version_var = tk.StringVar(value="1.0.0")
        self.publisher_var = tk.StringVar()
        self.folder_var = tk.StringVar(value="尚未选择程序")
        self.status_var = tk.StringVar(value="请选择一个 exe 程序")
        self._icon_custom = False
        self._build()
        self.update_idletasks()
        dark_titlebar(self)
        round_window(self)
        self.after(120, lambda: (dark_titlebar(self), round_window(self)))
        self._autodetect()

    # -- construction ------------------------------------------------------
    def _build(self):
        header = tk.Frame(self, bg=BG)
        header.pack(fill="x", padx=24, pady=(22, 12))
        try:
            self._logo = tk.PhotoImage(file=resource_path("assets/appreg_64.png"))
            tk.Label(header, image=self._logo, bg=BG).pack(side="left", padx=(0, 14))
        except tk.TclError:
            pass
        titles = tk.Frame(header, bg=BG)
        titles.pack(side="left")
        tk.Label(
            titles, text="应用注册", font=(FONT, 23, "bold"), bg=BG, fg=TEXT
        ).pack(anchor="w")
        tk.Label(
            titles,
            text="把程序注册到 Windows 设置、开始菜单和搜索",
            font=(FONT, 9),
            bg=BG,
            fg=MUTED,
        ).pack(anchor="w", pady=(3, 0))

        self._make_card()
        self._make_notice()
        self._make_status()
        self._make_footer()

    def _label(self, parent, text, **kw):
        return tk.Label(parent, text=text, bg=CARD, fg=MUTED, font=(FONT, 9), **kw)

    def _entry(self, parent, var, **kw):
        return RoundedEntry(parent, var, **kw)

    def _small_button(self, parent, text, command):
        return RoundedButton(
            parent,
            text,
            command,
            fill="#1B2942",
            hover="#243656",
            fg=TEXT,
            font_size=9,
            padx=12,
            pady=5,
            radius=9,
        )

    def _make_card(self):
        card = RoundedPanel(self, fill=CARD, outline=BORDER, radius=12, padx=18, pady=16)
        card.pack(fill="x", padx=24, pady=4)
        body = card.inner
        body.columnconfigure(1, weight=1)

        r = 0
        self._label(body, "程序 EXE").grid(row=r, column=0, sticky="w", pady=6)
        exe_entry = self._entry(body, self.exe_var)
        exe_entry.grid(row=r, column=1, sticky="ew", padx=(12, 8), pady=6, ipady=5)
        self._small_button(body, "浏览…", self.choose_exe).grid(row=r, column=2, pady=6)

        r += 1
        self._label(body, "显示名称（留空用程序名）").grid(row=r, column=0, sticky="w", pady=6)
        self._entry(body, self.name_var).grid(
            row=r, column=1, columnspan=2, sticky="ew", padx=(12, 0), pady=6, ipady=5
        )

        r += 1
        self._label(body, "图标").grid(row=r, column=0, sticky="w", pady=6)
        icon_wrap = tk.Frame(body, bg=CARD)
        icon_wrap.grid(row=r, column=1, columnspan=2, sticky="ew", padx=(12, 0), pady=6)
        icon_wrap.columnconfigure(0, weight=1)
        self._entry(icon_wrap, self.icon_var).grid(row=0, column=0, sticky="ew", ipady=5)
        self._small_button(icon_wrap, "选择…", self.choose_icon).grid(
            row=0, column=1, padx=(8, 6)
        )
        tk.Button(
            icon_wrap,
            text="用程序图标",
            command=self.use_exe_icon,
            bg=CARD,
            fg=ACCENT,
            activebackground=CARD,
            activeforeground=ACCENT_HOVER,
            relief="flat",
            bd=0,
            font=(FONT, 9),
            cursor="hand2",
        ).grid(row=0, column=2)

        r += 1
        meta = tk.Frame(body, bg=CARD)
        meta.grid(row=r, column=0, columnspan=3, sticky="ew", pady=(8, 0))
        meta.columnconfigure(1, weight=1)
        meta.columnconfigure(3, weight=1)
        self._label(meta, "版本").grid(row=0, column=0, sticky="w")
        self._entry(meta, self.version_var).grid(
            row=0, column=1, sticky="ew", padx=(10, 18), ipady=4
        )
        self._label(meta, "发布者（可选）").grid(row=0, column=2, sticky="w")
        self._entry(meta, self.publisher_var).grid(
            row=0, column=3, sticky="ew", padx=(10, 0), ipady=4
        )

    def _make_notice(self):
        notice = RoundedPanel(
            self, fill="#1A170E", outline="#4A3A16", radius=12, padx=14, pady=10
        )
        notice.pack(fill="x", padx=24, pady=(10, 4))
        body = notice.inner
        tk.Label(
            body,
            text="卸载说明",
            bg="#1A170E",
            fg=AMBER,
            font=(FONT, 9, "bold"),
        ).pack(anchor="w")
        tk.Label(
            body,
            textvariable=self.folder_var,
            bg="#1A170E",
            fg="#D8C59A",
            font=(FONT, 9),
            anchor="w",
            justify="left",
            wraplength=580,
        ).pack(anchor="w", pady=(3, 0))
        tk.Label(
            body,
            text="卸载会删除该程序文件夹内的全部文件，但不会删除它的上级文件夹。",
            bg="#1A170E",
            fg="#B8A57C",
            font=(FONT, 9),
            anchor="w",
            justify="left",
            wraplength=580,
        ).pack(anchor="w", pady=(2, 0))

    def _make_status(self):
        status = tk.Frame(self, bg=BG)
        status.pack(fill="x", padx=24, pady=(10, 0))
        self._dot = tk.Canvas(status, width=10, height=10, bg=BG, highlightthickness=0)
        self._dot.pack(side="left", pady=(4, 0))
        self._dot.create_oval(1, 1, 9, 9, fill=SUBTLE, outline="")
        tk.Label(
            status,
            textvariable=self.status_var,
            bg=BG,
            fg=MUTED,
            font=(FONT, 9),
            anchor="w",
            justify="left",
            wraplength=560,
        ).pack(side="left", padx=(8, 0))

    def _make_footer(self):
        footer = tk.Frame(self, bg=BG)
        footer.pack(side="bottom", fill="x", padx=24, pady=18)
        self.register_button = RoundedButton(
            footer,
            "注册到系统",
            self.do_register,
            fill=ACCENT,
            hover=ACCENT_HOVER,
            fg="#FFFFFF",
            font_size=10,
            weight="bold",
            padx=22,
            pady=9,
            radius=11,
        )
        self.register_button.pack(side="right")
        self.uninstall_button = RoundedButton(
            footer,
            "从系统移除",
            self.do_uninstall,
            fill="#2A1A22",
            hover="#3A2230",
            fg="#FF9AA8",
            font_size=9,
            padx=16,
            pady=9,
            radius=11,
        )
        self.uninstall_button.pack(side="right", padx=(0, 10))
        tk.Button(
            footer,
            text="退出",
            command=self.destroy,
            bg=BG,
            fg=SUBTLE,
            activebackground=BG,
            activeforeground=TEXT,
            relief="flat",
            bd=0,
            padx=12,
            pady=9,
            font=(FONT, 9),
            cursor="hand2",
        ).pack(side="left")

    # -- data --------------------------------------------------------------
    def _autodetect(self):
        base = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
        for candidate in (base / "PinTop.exe", base.parent / "PinTop.exe"):
            if candidate.is_file():
                self.set_exe(str(candidate))
                break
        self.refresh_status()

    def set_exe(self, path: str):
        exe = Path(path).expanduser()
        self.exe_var.set(str(exe))
        if not self._icon_custom:
            self.icon_var.set(str(exe))
        self.name_var.set(exe.stem)
        self.folder_var.set(f"程序目录：{friendly_path(exe.parent)}")
        self.refresh_status()

    def choose_exe(self):
        path = filedialog.askopenfilename(
            parent=self,
            title="选择要注册的程序",
            filetypes=[("Windows 应用程序", "*.exe"), ("所有文件", "*.*")],
        )
        if path:
            self.set_exe(path)

    def choose_icon(self):
        path = filedialog.askopenfilename(
            parent=self,
            title="选择图标",
            filetypes=[("图标或程序", "*.ico *.exe"), ("所有文件", "*.*")],
        )
        if path:
            self._icon_custom = True
            self.icon_var.set(path)

    def use_exe_icon(self):
        self._icon_custom = False
        if self.exe_var.get().strip():
            self.icon_var.set(self.exe_var.get().strip())

    def _current_exe(self) -> Path | None:
        raw = self.exe_var.get().strip()
        if not raw:
            return None
        path = Path(raw)
        return path if path.is_file() else None

    def refresh_status(self):
        exe = self._current_exe()
        if exe is None:
            self.status_var.set("请选择一个 exe 程序")
            self._dot.itemconfigure(1, fill=SUBTLE)
            self.register_button.configure(text="注册到系统")
            return
        self.folder_var.set(f"程序目录：{friendly_path(exe.parent)}")
        info = registration_info(exe)
        if info:
            self.status_var.set(f"已注册到系统 · {info['name']} · 开始菜单和搜索中可找到")
            self._dot.itemconfigure(1, fill=GREEN)
            self.register_button.configure(text="更新注册")
        else:
            self.status_var.set("尚未注册 · 填写名称后点击“注册到系统”")
            self._dot.itemconfigure(1, fill=SUBTLE)
            self.register_button.configure(text="注册到系统")

    # -- actions -----------------------------------------------------------
    def do_register(self):
        exe = self._current_exe()
        if exe is None:
            messagebox.showwarning(APP_TITLE, "请先选择一个有效的 exe 程序。", parent=self)
            return
        name = self.name_var.get().strip() or exe.stem
        try:
            info = register_app(
                exe,
                name,
                self.icon_var.get().strip() or None,
                self.version_var.get(),
                self.publisher_var.get(),
            )
        except Exception as exc:
            messagebox.showerror(APP_TITLE, str(exc), parent=self)
            return
        self.refresh_status()
        self.bell()
        messagebox.showinfo(
            APP_TITLE,
            f"已注册：{info['name']}\n\n"
            f"设置 → 应用 → 已安装的应用\n"
            f"开始菜单与 Windows 搜索\n\n"
            f"卸载时会删除：{info['folder']} 内的所有文件",
            parent=self,
        )

    def do_uninstall(self):
        exe = self._current_exe()
        if exe is None:
            messagebox.showwarning(APP_TITLE, "请先选择要卸载的程序。", parent=self)
            return
        folder = exe.parent
        reason = protected_folder(folder)
        if reason:
            messagebox.showerror(APP_TITLE, reason, parent=self)
            return
        info = registration_info(exe)
        if info is None and not messagebox.askyesno(
            "未注册的程序",
            "这个程序还没有注册信息。\n\n"
            "继续将直接删除该文件夹内的全部文件，且无法从系统设置中恢复。\n\n"
            "仍要继续吗？",
            icon="warning",
            parent=self,
        ):
            return
        if not messagebox.askyesno(
            "确认卸载",
            f"即将删除下面文件夹内的所有文件：\n\n{folder}\n\n"
            f"不会删除它的上级文件夹。\n\n确定继续吗？",
            icon="warning",
            parent=self,
        ):
            return
        key = registration_path(exe)
        shortcut = shortcut_dir() / f"{sanitize_filename(self.name_var.get().strip() or exe.stem)}.lnk"
        if info and info.get("shortcut"):
            shortcut = Path(info["shortcut"])
        try:
            helper = uninstaller_base()
            cmd = helper + uninstall_args(folder, key, shortcut, self.name_var.get().strip() or exe.stem) + ["--yes"]
            subprocess.Popen(
                cmd,
                cwd=str(Path.home()),
                creationflags=CREATE_NO_WINDOW | DETACHED_PROCESS,
                close_fds=True,
            )
        except Exception as exc:
            messagebox.showerror(APP_TITLE, f"无法启动卸载程序：\n{exc}", parent=self)
            return
        self.destroy()


# --------------------------------------------------------------------------
# command line / uninstaller
# --------------------------------------------------------------------------

def run_uninstaller(args) -> int:
    # Never keep the target folder as the current directory; a process cannot
    # remove the directory it is sitting in.
    try:
        os.chdir(Path.home())
    except OSError:
        pass
    folder = Path(args.folder).expanduser() if args.folder else None
    if folder is None:
        _message("卸载失败：缺少程序目录。", error=True)
        return 2
    if not args.yes:
        text = (
            f"确定卸载“{args.name or folder.name}”吗？\n\n"
            f"将删除此文件夹内的所有文件：\n{folder}\n\n"
            "不会删除上级文件夹。此操作不可恢复。"
        )
        if ctypes.windll.user32.MessageBoxW(None, text, "卸载确认", 0x04 | 0x30 | 0x10000) != 6:
            return 0
    errors = unregister_app(folder, args.key or "", args.shortcut or "", purge=True)
    if errors:
        _message("卸载完成，但部分内容未能删除：\n\n" + "\n".join(errors[:8]), error=True)
        return 1
    if not args.quiet:
        _message(f"已卸载“{args.name or folder.name}”。\n\n程序文件夹内的文件已删除，上级目录未受影响。")
    return 0


def _message(text: str, error: bool = False) -> None:
    flags = 0x10 if error else 0x40
    ctypes.windll.user32.MessageBoxW(None, text, APP_TITLE, flags | 0x10000)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(add_help=True)
    parser.add_argument("--register", action="store_true")
    parser.add_argument("--uninstall", action="store_true")
    parser.add_argument("--exe", default="")
    parser.add_argument("--name", default="")
    parser.add_argument("--icon", default="")
    parser.add_argument("--version", default="1.0.0")
    parser.add_argument("--publisher", default="")
    parser.add_argument("--folder", default="")
    parser.add_argument("--key", default="")
    parser.add_argument("--shortcut", default="")
    parser.add_argument("--yes", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    if args.uninstall:
        return run_uninstaller(args)

    if args.register:
        try:
            info = register_app(args.exe, args.name, args.icon or None, args.version, args.publisher)
        except Exception as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
    app = RegistrarApp()
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
