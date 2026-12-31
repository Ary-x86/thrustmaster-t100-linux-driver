"""Settings from .env, overridden by environment variables."""
import os

REPO = os.path.realpath(os.path.join(os.path.dirname(__file__), "..", ".."))

DEFAULTS = {
    "STEAM_BIN": "steam",
    "STEAM_ROOT": "",
    "CCD1_DIR": "",
    "CCD2_DIR": "",
    "WINE_BIN": "wine",
    "WINEPREFIX": "",
}


def parse(text):
    """Parse KEY=VALUE lines. Quotes around a value are optional."""
    values = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key] = value
    return values


def load(path=None, environ=os.environ):
    settings = dict(DEFAULTS)
    try:
        with open(path or os.path.join(REPO, ".env")) as f:
            settings.update({k: v for k, v in parse(f.read()).items() if k in DEFAULTS})
    except FileNotFoundError:
        pass
    settings.update({k: environ[k] for k in DEFAULTS if environ.get(k)})
    return settings
