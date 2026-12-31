"""Find the City Car Driving games."""
import glob
import os
import re

from . import config

GAMES = {
    1: {"name": "City Car Driving", "appid": 493490, "setting": "CCD1_DIR"},
    2: {"name": "City Car Driving 2.0", "appid": 2327720, "setting": "CCD2_DIR"},
}
ROOTS = ("~/.local/share/Steam", "~/.steam/root", "~/.steam/steam",
         "~/.var/app/com.valvesoftware.Steam/.local/share/Steam")


def _value(text, key):
    match = re.search(r'"%s"\s+"((?:[^"\\]|\\.)*)"' % re.escape(key), text)
    return match.group(1).replace("\\\\", "\\") if match else None


def steam_roots(settings):
    roots = [settings["STEAM_ROOT"]] if settings["STEAM_ROOT"] else ROOTS
    return list(dict.fromkeys(os.path.realpath(os.path.expanduser(root)) for root in roots))


def libraries(settings):
    """Return every Steam library folder that is currently mounted."""
    found = []
    for root in steam_roots(settings):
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
    command = [settings["WINE_BIN"], exe]
    if number == 2:
        command = [os.path.join(config.REPO, "bin", "t100"), "bridge", "--"] + command
    return command, extra


def bridge_option():
    """The launch option City Car Driving 2.0 needs in Steam."""
    return f'"{os.path.join(config.REPO, "bin", "t100")}" bridge -- %command%'


def launch_options(appid, settings):
    """Return the launch options set in Steam for a game, one per account that has any."""
    found = []
    for path in [path for root in steam_roots(settings) for path in
                 glob.glob(os.path.join(glob.escape(root), "userdata", "*", "config", "localconfig.vdf"))]:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
        for start in re.finditer(r'"%d"\s*\{' % appid, text):
            depth, end = 1, start.end()
            for token in re.finditer(r'"(?:[^"\\]|\\.)*"|[{}]', text[start.end():]):
                depth += {"{": 1, "}": -1}.get(token.group(), 0)
                end = start.end() + token.end()
                if not depth:
                    break
            option = re.search(r'"LaunchOptions"\s+"((?:[^"\\]|\\.)*)"', text[start.end():end])
            if option and option.group(1):
                found.append(re.sub(r"\\(.)", r"\1", option.group(1)))
    return found
