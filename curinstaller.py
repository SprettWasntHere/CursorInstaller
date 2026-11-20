import ctypes
import os
import re
import shutil
import winreg

CURSORS_REG_PATH = r"Control Panel\Cursors"
SCHEMES_REG_PATH = r"Control Panel\Cursors\Schemes"

SLOT_NAMES = [
    "Arrow", "Help", "AppStarting", "Wait", "Crosshair",
    "IBeam", "NWPen", "No", "SizeNS", "SizeWE",
    "SizeNWSE", "SizeNESW", "SizeAll", "UpArrow", "Hand",
]

SLOT_ALIASES = {
    "Arrow": ["arrow", "normal", "default", "pointer", "select"],
    "Help": ["help", "question"],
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

def _tokenize(filename: str) -> set[str]:
    stem = os.path.splitext(os.path.basename(filename))[0].lower()
    return {t for t in re.split(r"[^a-z0-9]+", stem) if t}

def auto_match_folder(folder: str) -> dict[str, str]:
    folder = os.path.abspath(folder)
    if not os.path.isdir(folder):
        raise FileNotFoundError(f"Folder not found: {folder}")

    files = [
        os.path.join(folder, f)
        for f in sorted(os.listdir(folder))
        if os.path.isfile(os.path.join(folder, f))
        and f.lower().endswith((".cur", ".ani"))
    ]

    matched: dict[str, str] = {}
    used_files: set[str] = set()

    for slot in SLOT_NAMES:
        alias_set = set(SLOT_ALIASES[slot])
        for path in files:
            if path in used_files:
                continue
            if _tokenize(path) & alias_set:
                matched[slot] = path
                used_files.add(path)
                break

    for slot in SLOT_NAMES:
        if slot in matched:
            continue
        aliases = [a for a in SLOT_ALIASES[slot] if len(a) >= 3]
        for path in files:
            if path in used_files:
                continue
            stem = os.path.splitext(os.path.basename(path))[0].lower()
            if any(alias in stem for alias in aliases):
                matched[slot] = path
                used_files.add(path)
                break

    return matched


def install_folder_as_scheme(folder: str, scheme_name: str | None = None) -> dict[str, str]:
    folder = os.path.abspath(folder)
    slot_map = auto_match_folder(folder)
    if not slot_map:
        raise RuntimeError(f"No .cur or .ani files matched in '{folder}'.")

    final_name = (scheme_name or os.path.basename(folder.rstrip("\\/")) or "CustomCursors").strip()
    if not final_name:
        raise ValueError("Scheme name cannot be empty.")

    safe_dir_name = re.sub(r'[<>:"/\\|?*]+', "_", final_name)
    install_dir = os.path.join(
        os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
        "CustomCursors",
        safe_dir_name,
    )
    os.makedirs(install_dir, exist_ok=True)

    installed_paths: dict[str, str] = {}
    for slot in SLOT_NAMES:
        src = slot_map.get(slot, "")
        if src and os.path.isfile(src):
            dst = os.path.join(install_dir, os.path.basename(src))
            shutil.copy2(src, dst)
            installed_paths[slot] = dst
        else:
            installed_paths[slot] = ""

    scheme_csv = ",".join(installed_paths[slot] for slot in SLOT_NAMES)
    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER, SCHEMES_REG_PATH, 0, winreg.KEY_SET_VALUE
    ) as schemes_key:
        winreg.SetValueEx(schemes_key, final_name, 0, winreg.REG_SZ, scheme_csv)

    with winreg.CreateKeyEx(
        winreg.HKEY_CURRENT_USER, CURSORS_REG_PATH, 0, winreg.KEY_SET_VALUE
    ) as cursors_key:
        winreg.SetValueEx(cursors_key, "", 0, winreg.REG_SZ, final_name)
        winreg.SetValueEx(cursors_key, "Scheme Source", 0, winreg.REG_DWORD, 1)
        for slot in SLOT_NAMES:
            winreg.SetValueEx(
                cursors_key, slot, 0, winreg.REG_EXPAND_SZ, installed_paths[slot]
            )

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    ok = user32.SystemParametersInfoW(
        SPI_SETCURSORS, 0, 0, SPIF_UPDATEINIFILE | SPIF_SENDCHANGE
    )
    if not ok:
        err_code = ctypes.get_last_error()
        print(
            f"Warning: SystemParametersInfoW returned False (Win32 error {err_code}). "
            "Cursors may still update immediately or after reopening Mouse Properties."
        )

    return installed_paths

if __name__ == "__main__":
    source_folder = input("Folder path with .cur / .ani files: ").strip().strip('"')
    custom_name = input("Scheme name (Enter to use folder name): ").strip() or None

    result = install_folder_as_scheme(source_folder, custom_name)
    for slot in SLOT_NAMES:
        print(f"{slot:14} -> {result[slot] or '(default)'}")