"""Find the City Car Driving games."""
import os
import re

GAMES = {
    1: {"name": "City Car Driving", "appid": 493490, "setting": "CCD1_DIR"},
    2: {"name": "City Car Driving 2.0", "appid": 2327720, "setting": "CCD2_DIR"},
}
ROOTS = ("~/.local/share/Steam", "~/.steam/root", "~/.steam/steam",
         "~/.var/app/com.valvesoftware.Steam/.local/share/Steam")


def _value(text, key):
    match = re.search(r'"%s"\s+"((?:[^"\\]|\\.)*)"' % re.escape(key), text)
    return match.group(1).replace("\\\\", "\\") if match else None


def libraries(settings):
    """Return every Steam library folder that is currently mounted."""
    roots = [settings["STEAM_ROOT"]] if settings["STEAM_ROOT"] else ROOTS
    found = []
    for root in map(os.path.expanduser, roots):
        index = os.path.join(root, "steamapps", "libraryfolders.vdf")
        if not os.path.isfile(index):
            continue
        with open(index, encoding="utf-8", errors="replace") as f:
            paths = re.findall(r'"path"\s+"((?:[^"\\]|\\.)*)"', f.read())
        for path in [root] + [p.replace("\\\\", "\\") for p in paths]:
            real = os.path.realpath(path)
            if real not in found and os.path.isdir(os.path.join(real, "steamapps")):
                found.append(real)
    return found


def find_game(number, settings):
    """Return the install folder of game 1 or 2, or None."""
    game = GAMES[number]
    if settings[game["setting"]]:
        path = os.path.expanduser(settings[game["setting"]])
        return path if os.path.isdir(path) else None
    for library in libraries(settings):
        manifest = os.path.join(library, "steamapps", f"appmanifest_{game['appid']}.acf")
        if not os.path.isfile(manifest):
            continue
        with open(manifest, encoding="utf-8", errors="replace") as f:
            folder = _value(f.read(), "installdir")
        path = os.path.join(library, "steamapps", "common", folder or "")
        if folder and os.path.isdir(path):
            return path
    return None


def launch_command(number, settings, wine=False):
    """Return (command, extra environment) that starts a game."""
    game = GAMES[number]
    if not wine:
        return [settings["STEAM_BIN"], "-applaunch", str(game["appid"])], {}
    folder = find_game(number, settings)
    if not folder:
        raise FileNotFoundError(f"{game['name']} not found, set {game['setting']} in .env")
    exe = os.path.join(folder, "bin", "win32", "starter.exe") if number == 1 else \
        os.path.join(folder, "CityCarDriving2.exe")
    extra = {"WINEPREFIX": os.path.expanduser(settings["WINEPREFIX"])} if settings["WINEPREFIX"] else {}
    return [settings["WINE_BIN"], exe], extra
