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

SLOT_NAMES = [
    "Arrow", "Help", "AppStarting", "Wait", "Crosshair",
    "IBeam", "NWPen", "No", "SizeNS", "SizeWE",
    "SizeNWSE", "SizeNESW", "SizeAll", "UpArrow", "Hand"
]

SLOT_ALIASES = {
    "Arrow": ["arrow", "normal", "default", "pointer", "select", "normalSelect"],
    "Help": ["help", "question", "helpSelect"],
    "AppStarting": ["appstarting", "working", "background", "progress", "work"],
    "Wait": ["wait", "busy", "hourglass"],
    "Crosshair": ["crosshair", "cross", "precision"],
    "IBeam": ["ibeam", "beam", "text", "caret"],
    "NWPen": ["nwpen", "pen", "handwriting", "draw"],
    "No": ["no", "unavailable", "unavailablisl", "unavailiable", "forbidden", "stop"],
    "SizeNS": ["sizens", "ns", "vert", "vertical"],
    "SizeWE": ["sizewe", "we", "horiz", "horizontal"],
    "SizeNWSE": ["sizenwse", "nwse", "diag1", "dgn1"],
    "SizeNESW": ["sizenesw", "nesw", "diag2", "dgn2"],
    "SizeAll": ["sizeall", "move", "all"],
    "UpArrow": ["uparrow", "up", "alternate", "alt"],
    "Hand": ["hand", "link", "finger"],
}

SPI_SETCURSORS = 0x0057
SPIF_UPDATEINIFILE = 0x01
SPIF_SENDCHANGE = 0x02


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
    stem = os.path.splitext(os.path.basename(filename))[0].lower()
    return {
        part for part in re.split(r"[^a-z0-9]+", stem) if part
    }


def auto_match_folder(folder):
    folder = os.path.abspath(folder)

    if not os.path.isdir(folder):
        raise FileNotFoundError(f"Folder not found: {folder}")

    files = [
        os.path.join(folder, f)
        for f in sorted(os.listdir(folder))
        if os.path.isfile(os.path.join(folder, f))
        and f.lower().endswith((".cur", ".ani"))
    ]

    matched, used = {}, set()

    for slot in SLOT_NAMES:
        for path in files:
            if path not in used and tokenize(path) & set(SLOT_ALIASES[slot]):
                matched[slot] = path
                used.add(path)
                break

    for slot in SLOT_NAMES:
        if slot in matched:
            continue

        aliases = [
            a for a in SLOT_ALIASES[slot] if len(a) >= 3
        ]

        for path in files:
            stem = os.path.splitext(os.path.basename(path))[0].lower()

            if path not in used and any(a in stem for a in aliases):
                matched[slot] = path
                used.add(path)
                break

    return matched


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

                # Ignore schemes outside the folder managed by this app.
                if any(p and is_inside(p, CUSTOM_ROOT) for p in paths):
                    paths += [""] * max(0, len(SLOT_NAMES) - len(paths))

                    schemes[name] = {
                        slot: paths[i] if i < len(paths) else ""
                        for i, slot in enumerate(SLOT_NAMES)
                    }

    except FileNotFoundError:
        pass

    return schemes


def apply_scheme(name, paths):
    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER,
        CURSORS_REG_PATH,
        0,
        winreg.KEY_SET_VALUE
    ) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, name)
        winreg.SetValueEx(key, "Scheme Source", 0, winreg.REG_DWORD, 1)

        for slot in SLOT_NAMES:
            winreg.SetValueEx(
                key,
                slot,
                0,
                winreg.REG_EXPAND_SZ,
                paths.get(slot, "")
            )

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SystemParametersInfoW.argtypes = [
        ctypes.c_uint,
        ctypes.c_uint,
        ctypes.c_void_p,
        ctypes.c_uint
    ]
    user32.SystemParametersInfoW.restype = ctypes.c_bool

    if not user32.SystemParametersInfoW(
        SPI_SETCURSORS,
        0,
        None,
        SPIF_UPDATEINIFILE | SPIF_SENDCHANGE
    ):
        error = ctypes.get_last_error()

        # Some Windows builds return FALSE without setting an error.
        if error:
            raise OSError(
                error,
                f"Windows reported a cursor refresh warning (error {error})."
            )


def _riff_chunks(data, start, end):
    pos = start

    while pos + 8 <= end:
        tag = data[pos:pos + 4]
        size = struct.unpack_from("<I", data, pos + 4)[0]

        a, b = pos + 8, pos + 8 + size

        if b > end:
            break

        yield tag, data[a:b]
        pos = b + (size & 1)


def _ani_frames(path):
    if Image is None:
        raise RuntimeError(
            "Install Pillow first: python -m pip install Pillow"
        )

    with open(path, "rb") as file:
        data = file.read()

    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"ACON":
        raise ValueError(
            "This is not a valid RIFF animated cursor (.ani) file."
        )

    riff_end = min(
        len(data),
        8 + struct.unpack_from("<I", data, 4)[0]
    )

    frames, rates, sequence, header = [], [], [], None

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
                if subtag == b"icon":
                    # Pillow reads the ANI frame as ICO after changing its type field.
                    if len(frame_data) >= 6 and frame_data[:2] == b"\0\0":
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
        raise ValueError(
            "No readable image frames were found inside this ANI file."
        )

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

        duration_ms = max(20, int(jiffies * 1000 / 60))
        result.append((frames[frame_index].copy(), duration_ms))

    if not result:
        result = [
            (frames[0], max(20, int(default_rate * 1000 / 60)))
        ]

    return result


class CursorManager(TkinterDnD.Tk):
    PREVIEW_W, PREVIEW_H = 250, 190

    def __init__(self):
        super().__init__()

        self.title("Custom Cursor Pack Manager")
        self.geometry("900x590")
        self.minsize(760, 500)
        self.resizable(True, True)

        self.schemes = {}
        self.selected_name = None
        self.slot_var = tk.StringVar(value="Arrow")

        self.preview_frames = []
        self.preview_after_id = None
        self.preview_index = 0
        self.preview_photo = None
        self.preview_image = None

        self.zoom_var = tk.DoubleVar(value=3.0)

        self._build_ui()
        self.refresh_schemes()
        self.protocol("WM_DELETE_WINDOW", self._close)

    def _build_ui(self):
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        header = ttk.Frame(self, padding=(12, 12, 12, 6))
        header.grid(row=0, column=0, sticky="ew")

        ttk.Label(
            header,
            text="Custom Cursor Packs",
            font=("Segoe UI", 17, "bold")
        ).pack(anchor="w")

        ttk.Label(
            header,
            text="Install, preview, apply, and remove your own cursor schemes."
        ).pack(anchor="w", pady=(3, 0))

        body = ttk.Frame(self, padding=12)
        body.grid(row=1, column=0, sticky="nsew")

        body.columnconfigure(0, weight=1, uniform="panels")
        body.columnconfigure(1, weight=2, uniform="panels")
        body.rowconfigure(0, weight=1)

        left = ttk.LabelFrame(
            body,
            text="Installed custom packs",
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

        self.pack_list = tk.Listbox(
            left,
            exportselection=False,
            activestyle="dotbox",
            width=24
        )
        self.pack_list.grid(row=0, column=0, sticky="nsew")
        self.pack_list.bind("<<ListboxSelect>>", self.on_select)

        scroll = ttk.Scrollbar(
            left,
            orient="vertical",
            command=self.pack_list.yview
        )
        scroll.grid(row=0, column=1, sticky="ns")

        self.pack_list.configure(yscrollcommand=scroll.set)

        right = ttk.LabelFrame(
            body,
            text="Pack details and preview",
            padding=10
        )
        right.grid(row=0, column=1, sticky="nsew")

        right.columnconfigure(0, weight=1)
        right.rowconfigure(3, weight=1)

        self.name_label = ttk.Label(
            right,
            text="Select a pack",
            font=("Segoe UI", 12, "bold"),
            width=42
        )
        self.name_label.grid(
            row=0,
            column=0,
            sticky="w",
            pady=(0, 10)
        )

        slotrow = ttk.Frame(right)
        slotrow.grid(row=1, column=0, sticky="ew")

        ttk.Label(slotrow, text="Cursor slot:").pack(side="left")

        self.slot_combo = ttk.Combobox(
            slotrow,
            textvariable=self.slot_var,
            values=SLOT_NAMES,
            state="readonly",
            width=18
        )
        self.slot_combo.pack(side="left", padx=(8, 0))
        self.slot_combo.bind(
            "<<ComboboxSelected>>",
            self.update_preview
        )

        self.file_label = ttk.Label(
            right,
            text="Choose a pack to inspect its cursor files.",
            width=58,
            wraplength=430
        )
        self.file_label.grid(
            row=2,
            column=0,
            sticky="ew",
            pady=(10, 6)
        )

        preview_holder = ttk.Frame(right)
        preview_holder.grid(
            row=3,
            column=0,
            sticky="nsew"
        )

        preview_holder.columnconfigure(0, weight=1)
        preview_holder.rowconfigure(0, weight=1)

        self.preview_canvas = tk.Canvas(
            preview_holder,
            width=self.PREVIEW_W,
            height=self.PREVIEW_H,
            background="#202020",
            highlightthickness=1,
            highlightbackground="#666666"
        )
        self.preview_canvas.grid(row=0, column=0, sticky="n")

        zoom_row = ttk.Frame(preview_holder)
        zoom_row.grid(
            row=1,
            column=0,
            sticky="ew",
            pady=(8, 0)
        )

        ttk.Label(zoom_row, text="Zoom").pack(side="left")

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
        self.zoom_scale.pack(side="left", padx=(6, 8))

        self.zoom_label = ttk.Label(
            zoom_row,
            text="300%",
            width=6,
            anchor="e"
        )
        self.zoom_label.pack(side="left")

        self.preview_canvas.create_text(
            self.PREVIEW_W // 2,
            self.PREVIEW_H // 2,
            text="Cursor preview\n\nSelect a slot above",
            fill="white",
            tags="placeholder",
            justify="center"
        )

        self.status = ttk.Label(
            self,
            text="Ready",
            anchor="w",
            padding=(12, 5),
            width=90
        )
        self.status.grid(row=2, column=0, sticky="ew")

        actions = ttk.Frame(
            self,
            padding=(12, 4, 12, 12)
        )
        actions.grid(row=3, column=0, sticky="ew")

        ttk.Button(
            actions,
            text="Install pack…",
            command=self.install_pack
        ).pack(side="left")

        ttk.Button(
            actions,
            text="Refresh",
            command=self.refresh_schemes
        ).pack(side="left", padx=6)

        ttk.Button(
            actions,
            text="Apply selected",
            command=self.apply_selected
        ).pack(side="right")

        ttk.Button(
            actions,
            text="Delete selected",
            command=self.delete_selected
        ).pack(side="right", padx=6)

        self.drop_target_register(DND_FILES)
        self.dnd_bind("<<Drop>>", self._on_folder_drop)

    def _stop_animation(self):
        if self.preview_after_id is not None:
            self.after_cancel(self.preview_after_id)
            self.preview_after_id = None

        self.preview_frames = []
        self.preview_index = 0

    def _on_zoom_change(self, _value=None):
        zoom = self.zoom_var.get()
        self.zoom_label.config(text=f"{round(zoom * 100)}%")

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

        # Keep ANI alignment based on its first frame.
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

    def refresh_schemes(self):
        previous = self.selected_name
        self.schemes = read_custom_schemes()

        names = sorted(
            self.schemes,
            key=str.casefold
        )

        self.pack_list.delete(0, tk.END)

        for name in names:
            self.pack_list.insert(tk.END, name)

        self.selected_name = None

        if names:
            index = names.index(previous) if previous in names else 0

            self.pack_list.selection_set(index)
            self.pack_list.activate(index)
            self.on_select()
        else:
            self.name_label.config(text="No custom packs found")
            self.file_label.config(
                text="Install a pack to get started."
            )
            self._show_message_in_preview("No pack selected")

        self.status.config(
            text=f"Found {len(names)} custom pack(s)."
        )

    def on_select(self, _event=None):
        selection = self.pack_list.curselection()

        if not selection:
            return

        self.selected_name = self.pack_list.get(selection[0])
        self.name_label.config(text=self.selected_name)
        self.update_preview()

    def update_preview(self, _event=None):
        self._stop_animation()

        if (
            not self.selected_name
            or self.selected_name not in self.schemes
        ):
            return

        slot = self.slot_var.get()
        path = self.schemes[self.selected_name].get(slot, "")

        if not path:
            self.file_label.config(
                text=f"{slot}: No file assigned (Windows default)."
            )
            self._show_message_in_preview(
                "No cursor assigned to this slot."
            )
            return

        self.file_label.config(text=f"{slot}: {path}")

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

                self.file_label.config(
                    text=f"{slot} (animated .ani): {path}"
                )

                self._animate_next()
            else:
                with Image.open(path) as source:
                    self._show_image(source.convert("RGBA"))

        except Exception as exc:
            self._show_message_in_preview(
                f"Preview unavailable:\n{exc}"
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
                    f"A custom pack named '{name}' already exists.\n"
                    "Replace its registry entry and files?",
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
                raise ValueError(
                    "That name cannot be used as a folder name."
                )

            install_dir = os.path.join(
                CUSTOM_ROOT,
                safe_name
            )
            os.makedirs(install_dir, exist_ok=True)

            installed = {}

            for slot in SLOT_NAMES:
                source = slot_map.get(slot, "")

                if source:
                    destination = os.path.join(
                        install_dir,
                        os.path.basename(source)
                    )

                    shutil.copy2(source, destination)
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

            self.refresh_schemes()

            self.status.config(
                text=f"Installed '{name}'."
            )

            messagebox.showinfo(
                "Pack installed",
                f"'{name}' was installed.\n",
                parent=self
            )

        except Exception as exc:
            messagebox.showerror(
                "Install failed",
                str(exc),
                parent=self
            )

    def apply_selected(self):
        name = self.selected_name

        if not name or name not in self.schemes:
            messagebox.showwarning(
                "No pack selected",
                "Select a custom pack first.",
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
            apply_scheme(name, self.schemes[name])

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

    def delete_selected(self):
        name = self.selected_name

        if not name or name not in self.schemes:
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
                active_name, _ = winreg.QueryValueEx(key, "")

        except OSError:
            active_name = ""

        if active_name == name:
            messagebox.showwarning(
                "Pack is active",
                "This pack is currently active. "
                "Apply a different scheme before deleting it.",
                parent=self
            )
            return

        if not messagebox.askyesno(
            "Delete cursor pack?",
            f"Remove '{name}'?\n"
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

            # Keep shared files if another installed scheme still uses them.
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

            self.refresh_schemes()
            self.status.config(text=f"Deleted '{name}'.")

        except Exception as exc:
            messagebox.showerror(
                "Delete failed",
                str(exc),
                parent=self
            )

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