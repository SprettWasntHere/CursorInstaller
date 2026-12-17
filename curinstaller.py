import ctypes
import io
import os
import re
import shutil
import struct
import tkinter as tk
import winreg
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinterdnd2 import TkinterDnD, DND_FILES

# TODO: Fix weird issue where pixels on .ani files do not display properly. Preview is inaccurate to what you see on the applied cursor.

try:
    from PIL import Image, ImageTk
except ImportError:
    Image = ImageTk = None

CURSORS_REG_PATH = r"Control Panel\Cursors"
SCHEMES_REG_PATH = r"Control Panel\Cursors\Schemes"

CUSTOM_ROOT = os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
    "CustomCursors"
)

SYSTEM_CURSOR_ROOT = os.path.join(
    os.environ.get("WINDIR", r"C:\Windows"),
    "Cursors"
)

SLOT_NAMES = [
    "Arrow", "Help", "AppStarting", "Wait", "Crosshair",
    "IBeam", "NWPen", "No", "SizeNS", "SizeWE",
    "SizeNWSE", "SizeNESW", "SizeAll", "UpArrow", "Hand", "Person", "Location"
]

# Can people please name their fucking cursors normally I beg
SLOT_ALIASES = {
    "Arrow": ["arrow", "normal", "default", "pointer", "select"],
    "Help": ["help", "question"],
    "AppStarting": ["appstarting", "working", "background", "progress", "appstrt"],
    "Wait": ["wait", "busy", "hourglass"],
    "Crosshair": ["crosshair", "cross", "precision", "prec"],
    "IBeam": ["ibeam", "beam", "text", "caret"],
    "NWPen": ["nwpen", "pen", "handwriting", "draw"],
    "No": ["no", "unavailable", "forbidden", "stop", "unava"],
    "SizeNS": ["sizens", "ns", "sn", "vertical", "resize1", "vert"],
    "SizeWE": ["sizewe", "we", "ew", "horizontal", "resize2", "horz"],
    "SizeNWSE": ["sizenwse", "nwse", "diag1", "diagonal resize 1", "diagonal1", "resize3"],
    "SizeNESW": ["sizenesw", "nesw", "diag2", "diagonal resize 2", "diagonal2", "resize4"],
    "SizeAll": ["sizeall", "move"],
    "UpArrow": ["uparrow", "up", "alternate", "alt", "altsel", "altselect"],
    "Hand": ["hand", "link", "finger"],
    "Person": ["person", "per"],
    "Location": ["location", "pin", "loc"]
}

SPI_SETCURSORS = 0x0057
SPIF_UPDATEINIFILE = 0x01
SPIF_SENDCHANGE = 0x02

def expand_cursor_path(path):
    if not path:
        return ""

    return os.path.expandvars(
        os.path.expanduser(path.strip())
    )


def is_inside(path, directory):
    try:
        return (
            os.path.commonpath([
                os.path.abspath(path),
                os.path.abspath(directory)
            ]).lower() == os.path.abspath(directory).lower()
        )
    except (ValueError, OSError):
        return False


def tokenize(filename):
    stem = os.path.splitext(
        os.path.basename(filename)
    )[0].lower()

    return {
        part for part in re.split(r"[^a-z0-9]+", stem)
        if part
    }


def auto_match_folder(folder):
    folder = os.path.abspath(folder)

    if not os.path.isdir(folder):
        raise FileNotFoundError(folder)

    files = [
        os.path.join(folder, f)
        for f in sorted(os.listdir(folder))
        if os.path.isfile(os.path.join(folder, f))
        and f.lower().endswith((".cur", ".ani"))
    ]

    matched = {}
    used = set()

    for slot in SLOT_NAMES:
        for path in files:
            if (
                path not in used
                and tokenize(path) & set(SLOT_ALIASES[slot])
            ):
                matched[slot] = path
                used.add(path)
                break

    for slot in SLOT_NAMES:
        if slot in matched:
            continue

        aliases = [
            a for a in SLOT_ALIASES[slot]
            if len(a) >= 3
        ]

        for path in files:
            stem = os.path.splitext(
                os.path.basename(path)
            )[0].lower()

            if (
                path not in used
                and any(a in stem for a in aliases)
            ):
                matched[slot] = path
                used.add(path)
                break

    return matched

def read_cursor_assignments():
    assignments = {}

    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            CURSORS_REG_PATH,
            0,
            winreg.KEY_READ
        ) as key:

            for slot in SLOT_NAMES:
                try:
                    value, _ = winreg.QueryValueEx(key, slot)
                    assignments[slot] = expand_cursor_path(value)
                except OSError:
                    assignments[slot] = ""

    except OSError:
        pass

    return assignments


def read_custom_schemes():
    schemes = {}

    if not os.path.isdir(CUSTOM_ROOT):
        return schemes

    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            SCHEMES_REG_PATH,
            0,
            winreg.KEY_READ
        ) as key:
            index = 0

            while True:
                try:
                    name, value, _ = winreg.EnumValue(key, index)
                    index += 1
                except OSError:
                    break

                if not isinstance(value, str):
                    continue

                paths = value.split(",")

                if not any(
                    p and is_inside(expand_cursor_path(p), CUSTOM_ROOT)
                    for p in paths
                ):
                    continue

                paths += [""] * max(
                    0, len(SLOT_NAMES) - len(paths)
                )

                schemes[name] = {
                    slot: expand_cursor_path(paths[i])
                    for i, slot in enumerate(SLOT_NAMES)
                }

    except OSError:
        pass

    return schemes


def write_cursor_slot(slot, path):
    if slot not in SLOT_NAMES:
        raise ValueError("Invalid cursor slot.")

    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER,
        CURSORS_REG_PATH,
        0,
        winreg.KEY_SET_VALUE
    ) as key:

        winreg.SetValueEx(
            key,
            slot,
            0,
            winreg.REG_EXPAND_SZ,
            path
        )

    refresh_windows_cursors()


def refresh_windows_cursors():
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SystemParametersInfoW.argtypes = [
        ctypes.c_uint,
        ctypes.c_uint,
        ctypes.c_void_p,
        ctypes.c_uint
    ]
    user32.SystemParametersInfoW.restype = ctypes.c_bool

    result = user32.SystemParametersInfoW(
        SPI_SETCURSORS,
        0,
        None,
        SPIF_UPDATEINIFILE | SPIF_SENDCHANGE
    )

    if not result:
        error = ctypes.get_last_error()

        if error:
            raise OSError(error, "Could not refresh Windows cursors.")


def apply_scheme(name, paths):
    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER,
        CURSORS_REG_PATH,
        0,
        winreg.KEY_SET_VALUE
    ) as key:

        winreg.SetValueEx(
            key, "", 0, winreg.REG_SZ, name
        )

        winreg.SetValueEx(
            key, "Scheme Source", 0, winreg.REG_DWORD, 1
        )

        for slot in SLOT_NAMES:
            winreg.SetValueEx(
                key,
                slot,
                0,
                winreg.REG_EXPAND_SZ,
                paths.get(slot, "")
            )

    refresh_windows_cursors()

def scan_system_cursor_files():
    results = []

    if not os.path.isdir(SYSTEM_CURSOR_ROOT):
        return results

    for root, dirs, files in os.walk(SYSTEM_CURSOR_ROOT):

        dirs.sort(key=str.casefold)

        for filename in sorted(files, key=str.casefold):

            if filename.lower().endswith((".cur", ".ani")):
                results.append(
                    os.path.join(root, filename)
                )

    return results

def _riff_chunks(data, start, end):
    pos = start

    while pos + 8 <= end:
        tag = data[pos:pos + 4]
        size = struct.unpack_from("<I", data, pos + 4)[0]

        a = pos + 8
        b = a + size

        if b > end:
            break

        yield tag, data[a:b]
        pos = b + (size & 1)


def _ani_frames(path):
    if Image is None:
        raise RuntimeError(
            "Install Pillow: python -m pip install Pillow"
        )

    with open(path, "rb") as file:
        data = file.read()

    if (
        len(data) < 12
        or data[:4] != b"RIFF"
        or data[8:12] != b"ACON"
    ):
        raise ValueError("Invalid ANI file.")

    riff_end = min(
        len(data),
        8 + struct.unpack_from("<I", data, 4)[0]
    )

    frames = []
    rates = []
    sequence = []
    header = None

    for tag, payload in _riff_chunks(data, 12, riff_end):
        if tag == b"anih" and len(payload) >= 36:
            header = struct.unpack_from("<9I", payload)

        elif tag == b"rate":
            rates = list(
                struct.unpack(
                    "<" + "I" * (len(payload) // 4),
                    payload[:len(payload) // 4 * 4]
                )
            )

        elif tag == b"seq ":
            sequence = list(
                struct.unpack(
                    "<" + "I" * (len(payload) // 4),
                    payload[:len(payload) // 4 * 4]
                )
            )

        elif (
            tag == b"LIST"
            and len(payload) >= 4
            and payload[:4] == b"fram"
        ):
            for subtag, frame_data in _riff_chunks(
                payload, 4, len(payload)
            ):

                if subtag != b"icon":
                    continue

                if (
                    len(frame_data) >= 6
                    and frame_data[:2] == b"\0\0"
                ):
                    ico_data = (
                        frame_data[:2]
                        + b"\x01\0"
                        + frame_data[4:]
                    )
                else:
                    ico_data = frame_data

                with Image.open(io.BytesIO(ico_data)) as im:
                    frames.append(im.convert("RGBA").copy())

    if not frames:
        raise ValueError("No readable ANI frames found.")

    steps = header[2] if header else len(frames)
    default_rate = header[7] if header and header[7] else 6

    if not sequence:
        sequence = list(range(min(steps, len(frames))))

    if not sequence:
        sequence = [0]

    result = []

    for i, frame_index in enumerate(sequence):
        if frame_index >= len(frames):
            continue

        jiffies = (
            rates[i]
            if i < len(rates) and rates[i]
            else default_rate
        )

        duration = max(
            20,
            int(jiffies * 1000 / 60)
        )

        result.append(
            (frames[frame_index].copy(), duration)
        )

    if not result:
        result = [
            (frames[0], max(20, int(default_rate * 1000 / 60)))
        ]

    return result


class CursorManager(TkinterDnD.Tk):

    PREVIEW_W = 250
    PREVIEW_H = 190

    def __init__(self):
        super().__init__()

        self.title("Custom Cursor Pack Manager")
        self.geometry("1000x650")
        self.minsize(820, 540)

        self.schemes = {}
        self.system_files = []
        self.assignments = {}

        self.selected_name = None
        self.selected_paths = None
        self.selected_is_custom = True

        self.selected_system_path = None

        self.slot_var = tk.StringVar(value="Arrow")
        self.zoom_var = tk.DoubleVar(value=3.0)

        self.preview_frames = []
        self.preview_after_id = None
        self.preview_index = 0
        self.preview_photo = None
        self.preview_image = None

        self._build_ui()
        self.refresh_all()

        self.protocol("WM_DELETE_WINDOW", self._close)

    def _build_ui(self):
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        header = ttk.Frame(
            self,
            padding=(12, 12, 12, 6)
        )

        header.grid(
            row=0,
            column=0,
            sticky="ew"
        )

        ttk.Label(
            header,
            text="Custom Cursor Manager",
            font=("Segoe UI", 17, "bold")
        ).pack(anchor="w")

        ttk.Label(
            header,
            text="Manage custom packs and browse actual Windows cursor files."
        ).pack(anchor="w", pady=(3, 0))

        body = ttk.Frame(self, padding=12)

        body.grid(
            row=1,
            column=0,
            sticky="nsew"
        )

        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, weight=2)
        body.rowconfigure(0, weight=1)

        left = ttk.LabelFrame(
            body,
            text="Installed cursors",
            padding=8
        )
        left.grid(
            row=0,
            column=0,
            sticky="nsew",
            padx=(0, 8)
        )

        left.columnconfigure(0, weight=1)
        left.rowconfigure(0, weight=1)

        self.tabs = ttk.Notebook(left)

        self.tabs.grid(
            row=0,
            column=0,
            sticky="nsew"
        )

        custom_tab = ttk.Frame(
            self.tabs,
            padding=5
        )

        self.tabs.add(
            custom_tab,
            text="Custom Packs"
        )

        custom_tab.columnconfigure(0, weight=1)
        custom_tab.rowconfigure(0, weight=1)

        self.pack_list = tk.Listbox(
            custom_tab,
            exportselection=False,
            activestyle="dotbox"
        )

        self.pack_list.grid(
            row=0,
            column=0,
            sticky="nsew"
        )

        self.pack_list.bind(
            "<<ListboxSelect>>",
            self.on_select
        )

        scroll = ttk.Scrollbar(
            custom_tab,
            orient="vertical",
            command=self.pack_list.yview
        )
        scroll.grid(row=0, column=1, sticky="ns")

        self.pack_list.configure(
            yscrollcommand=scroll.set
        )

        system_tab = ttk.Frame(
            self.tabs,
            padding=5
        )

        self.tabs.add(
            system_tab,
            text="Windows System"
        )

        system_tab.columnconfigure(0, weight=1)
        system_tab.rowconfigure(1, weight=1)

        ttk.Label(
            system_tab,
            text="Windows cursor files",
            font=("Segoe UI", 10, "bold")
        ).grid(
            row=0,
            column=0,
            sticky="w",
            pady=(0, 5)
        )

        self.system_list = tk.Listbox(
            system_tab,
            exportselection=False,
            activestyle="dotbox"
        )

        self.system_list.grid(
            row=1,
            column=0,
            sticky="nsew"
        )

        self.system_list.bind(
            "<<ListboxSelect>>",
            self.on_system_file_select
        )

        system_scroll = ttk.Scrollbar(
            system_tab,
            orient="vertical",
            command=self.system_list.yview
        )

        system_scroll.grid(
            row=1,
            column=1,
            sticky="ns"
        )

        self.system_list.configure(
            yscrollcommand=system_scroll.set
        )

        ttk.Label(
            system_tab,
            text="Files are read-only and are never deleted.",
            wraplength=230
        ).grid(
            row=2,
            column=0,
            sticky="w",
            pady=(6, 0)
        )

        right = ttk.LabelFrame(
            body,
            text="Cursor details and preview",
            padding=10
        )

        right.grid(
            row=0,
            column=1,
            sticky="nsew"
        )

        right.columnconfigure(0, weight=1)
        right.rowconfigure(4, weight=1)

        self.name_label = ttk.Label(
            right,
            text="Select a cursor",
            font=("Segoe UI", 12, "bold"),
            wraplength=450
        )
        self.name_label.grid(
            row=0,
            column=0,
            sticky="w",
            pady=(0, 10)
        )

        slotrow = ttk.Frame(right)

        slotrow.grid(
            row=1,
            column=0,
            sticky="ew"
        )

        ttk.Label(
            slotrow,
            text="Cursor slot:"
        ).pack(side="left")

        self.slot_combo = ttk.Combobox(
            slotrow,
            textvariable=self.slot_var,
            values=SLOT_NAMES,
            state="readonly",
            width=18
        )

        self.slot_combo.pack(
            side="left",
            padx=(8, 0)
        )

        self.slot_combo.bind(
            "<<ComboboxSelected>>",
            self.update_preview
        )

        self.file_label = ttk.Label(
            right,
            text="Select a cursor to preview.",
            wraplength=470
        )
        self.file_label.grid(
            row=2,
            column=0,
            sticky="ew",
            pady=(10, 5)
        )

        self.active_label = ttk.Label(
            right,
            text="",
            foreground="gray"
        )

        self.active_label.grid(
            row=3,
            column=0,
            sticky="w",
            pady=(0, 5)
        )

        preview_holder = ttk.Frame(right)
        preview_holder.grid(
            row=4,
            column=0,
            sticky="nsew"
        )

        preview_holder.columnconfigure(0, weight=1)

        self.preview_canvas = tk.Canvas(
            preview_holder,
            width=self.PREVIEW_W,
            height=self.PREVIEW_H,
            background="#202020",
            highlightthickness=1,
            highlightbackground="#666666"
        )

        self.preview_canvas.grid(
            row=0,
            column=0,
            sticky="n"
        )

        zoom_row = ttk.Frame(preview_holder)
        zoom_row.grid(
            row=1,
            column=0,
            sticky="ew",
            pady=(8, 0)
        )

        ttk.Label(
            zoom_row,
            text="Zoom"
        ).pack(side="left")

        self.zoom_scale = tk.Scale(
            zoom_row,
            from_=0.5,
            to=8.0,
            resolution=0.25,
            orient="horizontal",
            showvalue=False,
            length=190,
            variable=self.zoom_var,
            command=self._on_zoom_change,
            highlightthickness=0
        )

        self.zoom_scale.pack(
            side="left",
            padx=6
        )

        self.zoom_label = ttk.Label(
            zoom_row,
            text="300%",
            width=6
        )
        self.zoom_label.pack(side="left")

        self.preview_canvas.create_text(
            self.PREVIEW_W // 2,
            self.PREVIEW_H // 2,
            text="Cursor preview\n\nSelect a cursor",
            fill="white",
            justify="center"
        )

        self.status = ttk.Label(
            self,
            text="Ready",
            anchor="w",
            padding=(12, 5)
        )

        self.status.grid(
            row=2,
            column=0,
            sticky="ew"
        )

        actions = ttk.Frame(
            self,
            padding=(12, 5, 12, 12)
        )

        actions.grid(
            row=3,
            column=0,
            sticky="ew"
        )

        ttk.Button(
            actions,
            text="Install pack...",
            command=self.install_pack
        ).pack(side="left")

        ttk.Button(
            actions,
            text="Refresh",
            command=self.refresh_all
        ).pack(
            side="left",
            padx=6
        )

        ttk.Button(
            actions,
            text="Apply selected",
            command=self.apply_selected
        ).pack(side="right")

        ttk.Button(
            actions,
            text="Delete selected",
            command=self.delete_selected
        ).pack(
            side="right",
            padx=6
        )

        self.drop_target_register(DND_FILES)

        self.dnd_bind(
            "<<Drop>>",
            self._on_folder_drop
        )

    def on_select(self, _event=None):

        selection = self.pack_list.curselection()

        if not selection:
            return

        name = self.pack_list.get(selection[0])

        self.selected_name = name
        self.selected_paths = self.schemes[name]
        self.selected_is_custom = True
        self.selected_system_path = None

        self.name_label.config(text=name)

        self.update_preview()

    def on_system_file_select(self, _event=None):

        selection = self.system_list.curselection()

        if not selection:
            return

        index = selection[0]

        if index >= len(self.system_files):
            return

        path = self.system_files[index]

        self.selected_name = os.path.basename(path)
        self.selected_system_path = path
        self.selected_is_custom = False

        self.name_label.config(
            text=f"Windows System: {os.path.basename(path)}"
        )

        self.file_label.config(text=path)

        self.update_preview()

    def show_active_assignment(self):

        slot = self.slot_var.get()

        self.assignments = read_cursor_assignments()

        path = self.assignments.get(slot, "")

        if path:
            self.active_label.config(
                text=f"Currently assigned: {path}"
            )
        else:
            self.active_label.config(
                text="Currently assigned: Windows default / unspecified"
            )

    def _stop_animation(self):
        if self.preview_after_id is not None:
            self.after_cancel(self.preview_after_id)
            self.preview_after_id = None

        self.preview_frames = []
        self.preview_index = 0

    def _on_zoom_change(self, _value=None):
        zoom = self.zoom_var.get()

        self.zoom_label.config(
            text=f"{round(zoom * 100)}%"
        )

        if self.preview_image is not None:
            self._render_preview_image()

    def _render_preview_image(self):
        if self.preview_image is None or Image is None:
            return

        source = self.preview_image
        zoom = self.zoom_var.get()

        width = max(1, round(source.width * zoom))
        height = max(1, round(source.height * zoom))

        rendered = source.resize(
            (width, height),
            Image.Resampling.NEAREST
        )

        if self.preview_frames:
            bbox = self.preview_frames[0][0].getchannel("A").getbbox()
        else:
            bbox = source.getchannel("A").getbbox()

        if bbox:
            left, top, right, bottom = bbox
            visible_x = ((left + right) / 2) * zoom
            visible_y = ((top + bottom) / 2) * zoom
        else:
            visible_x = width / 2
            visible_y = height / 2

        x = self.PREVIEW_W / 2 - visible_x
        y = self.PREVIEW_H / 2 - visible_y

        self.preview_photo = ImageTk.PhotoImage(rendered)
        self.preview_canvas.delete("all")
        self.preview_canvas.create_image(
            x,
            y,
            image=self.preview_photo,
            anchor="nw"
        )

    def _show_image(self, image):
        self.preview_image = image.convert("RGBA").copy()
        self._render_preview_image()

    def _animate_next(self):
        if not self.preview_frames:
            return

        image, delay = self.preview_frames[self.preview_index]
        self._show_image(image)

        self.preview_index = (
            self.preview_index + 1
        ) % len(self.preview_frames)

        self.preview_after_id = self.after(
            delay,
            self._animate_next
        )

    def _show_message_in_preview(self, text):
        self._stop_animation()
        self.preview_image = None
        self.preview_photo = None

        self.preview_canvas.delete("all")
        self.preview_canvas.create_text(
            self.PREVIEW_W // 2,
            self.PREVIEW_H // 2,
            text=text,
            fill="white",
            width=self.PREVIEW_W - 24,
            justify="center"
        )

    def preview_path(self, path):

        self._stop_animation()

        if not path:
            self._show_message_in_preview(
                "No cursor assigned to this slot."
            )
            return

        path = expand_cursor_path(path)

        if not os.path.isfile(path):
            self._show_message_in_preview(
                "Cursor file is missing."
            )
            return

        if Image is None:
            self._show_message_in_preview(
                "Install Pillow to preview cursor files.\n\n"
                "python -m pip install Pillow"
            )
            return

        try:

            if path.lower().endswith(".ani"):

                self.preview_frames = _ani_frames(path)

                self._animate_next()

            else:

                with Image.open(path) as source:
                    self._show_image(source.convert("RGBA"))

        except Exception as exc:

            self._show_message_in_preview(
                f"Preview unavailable:\n{exc}"
            )

    def update_preview(self, _event=None):

        if self.selected_system_path:

            path = self.selected_system_path

            self.file_label.config(text=path)

            self.show_active_assignment()
            self.preview_path(path)

            return

        if (
            not self.selected_name
            or self.selected_paths is None
        ):
            return

        slot = self.slot_var.get()

        path = self.selected_paths.get(slot, "")

        self.file_label.config(
            text=f"{slot}: {path or 'Windows default'}"
        )

        self.show_active_assignment()
        self.preview_path(path)

    def apply_selected(self):

        if self.tabs.index(self.tabs.select()) == 1:

            path = self.selected_system_path

            if not path:
                messagebox.showwarning(
                    "No cursor selected",
                    "Select a Windows cursor file first.",
                    parent=self
                )
                return

            slot = self.slot_var.get()

            if not messagebox.askyesno(
                "Apply system cursor",
                f"Apply this cursor to the '{slot}' slot?\n\n"
                f"{path}",
                parent=self
            ):
                return

            try:

                write_cursor_slot(slot, path)

                self.selected_system_path = None

                self.refresh_all()

                self.status.config(
                    text=f"Applied system cursor to {slot}."
                )

                messagebox.showinfo(
                    "Cursor applied",
                    f"The Windows '{slot}' cursor was updated.",
                    parent=self
                )

            except Exception as exc:

                messagebox.showerror(
                    "Apply failed",
                    str(exc),
                    parent=self
                )

            return

        name = self.selected_name

        if (
            not name
            or name not in self.schemes
            or not self.selected_is_custom
        ):
            messagebox.showwarning(
                "No pack selected",
                "Select a custom cursor pack first.",
                parent=self
            )
            return

        if not messagebox.askyesno(
            "Apply cursor pack?",
            f"Apply '{name}' as your Windows cursor scheme?",
            parent=self
        ):
            return

        try:

            apply_scheme(
                name,
                self.schemes[name]
            )

            self.status.config(
                text=f"Applied '{name}'."
            )

            messagebox.showinfo(
                "Applied",
                f"'{name}' was set as the active cursor scheme.",
                parent=self
            )

        except Exception as exc:

            messagebox.showerror(
                "Apply failed",
                str(exc),
                parent=self
            )

    def refresh_all(self):

        previous = self.selected_name
        previous_custom = self.selected_is_custom

        self.schemes = read_custom_schemes()
        self.system_files = scan_system_cursor_files()
        self.assignments = read_cursor_assignments()

        self.pack_list.delete(0, tk.END)

        custom_names = sorted(
            self.schemes,
            key=str.casefold
        )

        for name in custom_names:
            self.pack_list.insert(tk.END, name)

        self.system_list.delete(0, tk.END)

        for path in self.system_files:

            relative = os.path.relpath(
                path,
                SYSTEM_CURSOR_ROOT
            )

            self.system_list.insert(
                tk.END,
                relative
            )

        self.selected_name = None
        self.selected_paths = None
        self.selected_system_path = None

        if previous_custom and previous in custom_names:

            index = custom_names.index(previous)

            self.tabs.select(0)
            self.pack_list.selection_set(index)
            self.pack_list.activate(index)

            self.on_select()

        elif not previous_custom and previous:
            matching = [
                i for i, p in enumerate(self.system_files)
                if os.path.basename(p) == previous
            ]

            if matching:
                self.tabs.select(1)

                self.system_list.selection_set(matching[0])
                self.system_list.activate(matching[0])

                self.on_system_file_select()

            elif custom_names:
                self.tabs.select(0)
                self.pack_list.selection_set(0)
                self.on_select()

            else:
                self._show_message_in_preview(
                    "Select a cursor file."
                )

        elif custom_names:

            self.tabs.select(0)
            self.pack_list.selection_set(0)
            self.pack_list.activate(0)

            self.on_select()

        elif self.system_files:

            self.tabs.select(1)
            self.system_list.selection_set(0)
            self.system_list.activate(0)

            self.on_system_file_select()

        else:

            self.name_label.config(
                text="No cursor files found"
            )

            self.file_label.config(
                text="No custom packs or system cursor files found."
            )

            self._show_message_in_preview(
                "No cursor selected."
            )

        self.status.config(
            text=(
                f"{len(custom_names)} custom packs | "
                f"{len(self.system_files)} Windows cursor files found."
            )
        )

    def install_pack(self, folder=None):
        if folder is None:
            folder = filedialog.askdirectory(
                title="Choose a folder containing .cur / .ani files"
            )

        if not folder:
            return

        try:
            slot_map = auto_match_folder(folder)

            if not slot_map:
                raise RuntimeError(
                    "No .cur or .ani files were found."
                )

            default_name = (
                os.path.basename(os.path.normpath(folder))
                or "CustomCursors"
            )

            name = simpledialog.askstring(
                "Install cursor pack",
                "Enter a name for this cursor pack:",
                initialvalue=default_name,
                parent=self
            )

            if name is None:
                return

            name = name.strip()

            if not name:
                raise ValueError(
                    "The pack name cannot be empty."
                )

            if (
                name in self.schemes
                and not messagebox.askyesno(
                    "Replace pack?",
                    f"'{name}' already exists. Replace it?",
                    parent=self
                )
            ):
                return

            safe_name = re.sub(
                r'[<>:"/\\|?*]+',
                "_",
                name
            ).strip(" .")

            if not safe_name:
                raise ValueError("Invalid pack name.")

            install_dir = os.path.join(
                CUSTOM_ROOT,
                safe_name
            )

            os.makedirs(
                install_dir,
                exist_ok=True
            )

            installed = {}

            for slot in SLOT_NAMES:
                source = slot_map.get(slot, "")

                if source:
                    destination = os.path.join(
                        install_dir,
                        os.path.basename(source)
                    )

                    shutil.copy2(
                        source,
                        destination
                    )

                    installed[slot] = destination
                else:
                    installed[slot] = ""

            csv_value = ",".join(
                installed[slot]
                for slot in SLOT_NAMES
            )

            with winreg.CreateKeyEx(
                winreg.HKEY_CURRENT_USER,
                SCHEMES_REG_PATH,
                0,
                winreg.KEY_SET_VALUE
            ) as key:
                winreg.SetValueEx(
                    key,
                    name,
                    0,
                    winreg.REG_SZ,
                    csv_value
                )

            self.selected_is_custom = True

            self.refresh_all()

            self.status.config(
                text=f"Installed '{name}'."
            )

            messagebox.showinfo(
                "Pack installed",
                f"'{name}' was installed.",
                parent=self
            )

        except Exception as exc:
            messagebox.showerror(
                "Install failed",
                str(exc),
                parent=self
            )

    def delete_selected(self):

        if self.tabs.index(self.tabs.select()) == 1:

            messagebox.showinfo(
                "Windows system cursor",
                "Windows system cursor files cannot be deleted.",
                parent=self
            )

            return

        name = self.selected_name

        if (
            not name
            or name not in self.schemes
            or not self.selected_is_custom
        ):
            messagebox.showwarning(
                "No pack selected",
                "Select a custom pack first.",
                parent=self
            )
            return

        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                CURSORS_REG_PATH,
                0,
                winreg.KEY_READ
            ) as key:

                active_name, _ = winreg.QueryValueEx(
                    key,
                    ""
                )

        except OSError:
            active_name = ""

        if active_name == name:
            messagebox.showwarning(
                "Pack is active",
                "Apply a different scheme before deleting this pack.",
                parent=self
            )
            return

        if not messagebox.askyesno(
            "Delete cursor pack?",
            f"Remove '{name}'?\n\n"
            "Managed files are deleted only when no other "
            "custom scheme references them.",
            parent=self
        ):
            return

        try:
            paths = self.schemes[name]

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                SCHEMES_REG_PATH,
                0,
                winreg.KEY_SET_VALUE
            ) as key:
                winreg.DeleteValue(key, name)

            candidate_dirs = {
                os.path.dirname(os.path.abspath(p))
                for p in paths.values()
                if p and is_inside(p, CUSTOM_ROOT)
            }

            remaining = read_custom_schemes()

            for directory in candidate_dirs:
                referenced = any(
                    p and is_inside(p, directory)
                    for scheme in remaining.values()
                    for p in scheme.values()
                )

                if (
                    not referenced
                    and is_inside(directory, CUSTOM_ROOT)
                ):
                    shutil.rmtree(
                        directory,
                        ignore_errors=True
                    )

            self.refresh_all()

            self.status.config(
                text=f"Deleted '{name}'."
            )

        except Exception as exc:
            messagebox.showerror(
                "Delete failed",
                str(exc),
                parent=self
            )

    def _on_folder_drop(self, event):
        folders = self.tk.splitlist(event.data)

        for folder in folders:

            if not os.path.isdir(folder):

                messagebox.showwarning(
                    "Invalid drop",
                    f"Please drop a folder, not a file:\n{folder}",
                    parent=self
                )

                continue

            self.install_pack(folder)

    def _close(self):
        self._stop_animation()
        self.destroy()


if __name__ == "__main__":
    if os.name != "nt":
        raise SystemExit(
            "This application only works on Windows."
        )

    app = CursorManager()
    app.mainloop()