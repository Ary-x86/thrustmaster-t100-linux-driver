"""Add a T100 profile to City Car Driving 1 and 2.0.

The games ship profiles for similar wheels. The T100 profile is generated from
those files on your own disk, so no game content is part of this project.
"""
import copy
import hashlib
import json
import os
import xml.etree.ElementTree as ET

from . import bridge, config, evdev, steam

DEVICE = "Thrustmaster F430 Force Feedback"  # the name Linux and Wine report
PROFILE = "Thrustmaster T100"

# Wine numbers the axes in the order Linux lists them and names them from this
# list, so the brake/gas axis called RZ on Linux arrives in the game as Z.
WINE_AXES = ("x", "y", "z", "rx", "ry", "rz")

CCD1_BINDINGS = {
    "PlayerCarGas": "Gas: *",
    "PlayerCarBrake": "Brake: *",
    "PlayerCarSteeringLeft": "Steering: -",
    "PlayerCarSteeringRight": "Steering: +",
    # There is no clutch pedal, and without a clutch a manual car stays in neutral.
    "PlayerCarClutch": "L3",
    "PlayerCarSetNextShift": "RightPaddle",
    "PlayerCarSetPrevShift": "LeftPaddle",
    "PlayerCarToggleHandBrake": "Cross",
    "PlayerCarToggleSafetyBelt": "Circle",
    "PlayerCarToggleEngine": "Square",
    "PlayerCarSwitchHWDandNearLight": "Triangle",
    "PlayerCarToggleLeftSteerLight": "L2",
    "PlayerCarToggleRightSteerLight": "R2",
    "PlayerCarSetFarLight2": "R3",
    "LookAtLeftGroup0": "D-Pad Left",
    "LookAtRightGroup0": "D-Pad Right",
    "LookAtBackGroup0": "D-Pad Down",
    "SwitchCamerasGroup0": "D-Pad Up",
}

CCD1_DIR = os.path.join("data", "config", "bindings")
CCD1_PRESETS = os.path.join(CCD1_DIR, "presets", "City Car Driving Home Edition")
CCD1_BASE = os.path.join(CCD1_PRESETS, "Thrustmaster.T150.Pro.xml")
CCD2_DIR = os.path.join("CityCarDriving2", "Config", "Input")
CCD2_BASE = os.path.join(CCD2_DIR, "Bindings", "Joystick", "Thrustmaster T150.xml")


class ProfileError(Exception):
    pass


def load_mapping(capture=None):
    """Read the control mapping from a capture, or use the one shipped here."""
    with open(os.path.join(config.REPO, "profiles", "t100.json")) as f:
        mapping = json.load(f)
    if not capture:
        return mapping
    with open(capture) as f:
        recorded = json.load(f)
    if recorded.get("pedal_mode") != "separate":
        raise ProfileError(f"{capture} was not recorded with separate pedals. "
                           "Set the light on the wheel to red and run: t100 capture")
    mapping["axes"].update(Gas=recorded["gas"]["axis"], Brake=recorded["brake"]["axis"])
    mapping["buttons"] = {name: button["button"] for name, button in recorded["buttons"].items()
                          if button and "button" in button}
    return mapping


def wine_axis_index(mapping, control):
    return mapping["axis_order"].index(mapping["axes"][control])


def _to_bytes(root):
    text = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"
    return text.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-8")


def ccd1_alias(mapping):
    guid = "{%04X%04X-0000-0000-0000-504944564944}" % (evdev.PRODUCT, evdev.VENDOR)
    root = ET.Element("Alias", targetDevice1=DEVICE, targetProductGuid=guid)
    for control in ("Steering", "Gas", "Brake"):
        ET.SubElement(root, "Axis", axis=WINE_AXES[wine_axis_index(mapping, control)], name=control)
    for name, number in sorted(mapping["buttons"].items(), key=lambda item: item[1]):
        ET.SubElement(root, "Button", number=str(number), name=name)
    ET.SubElement(root, "Pov", number="0", left="D-Pad Left", right="D-Pad Right",
                  up="D-Pad Up", down="D-Pad Down")
    ET.indent(root, "    ")
    return _to_bytes(root)


def ccd1_preset(base, mapping):
    root = ET.fromstring(base)
    root.set("name", PROFILE)
    root.set("targetDevice", DEVICE)
    for binding in root.iter("Binding"):
        info = binding.find("InputInfoPrimary")
        control = CCD1_BINDINGS.get(binding.get("gameAction"))
        if control in button_names() and control not in mapping["buttons"]:
            control = None
        if control:
            info.attrib = {"deviceInputType": "Joystick", "inputName": control,
                           "device": DEVICE, "modifier": "[None]"}
        elif info is not None and info.get("deviceInputType") == "Joystick":
            info.attrib = {"deviceInputType": "None", "inputName": "", "modifier": "[None]"}
    for parameter in root.iter("Parameter"):
        if parameter.get("name") == "PlayerCarSteering:DeadZone":
            parameter.set("value", "0.00")
    return _to_bytes(root)


def button_names():
    """Names in CCD1_BINDINGS that are buttons rather than axes or the D-pad."""
    return {name for name in CCD1_BINDINGS.values() if ":" not in name and "D-Pad" not in name}


def _property(parent, kind, name=None, value=None, key=None):
    attributes = {}
    if key is not None:
        attributes["Key"] = str(key)
    if name is not None:
        attributes["Name"] = name
    if value is not None:
        attributes["Value"] = str(value)
    return ET.SubElement(parent, kind + "Property", attributes)


def ccd2_alias(mapping):
    # Names follow the T150 file, so its bindings can be reused.
    names = {"Start": "Options", "Select": "Share"}
    buttons = {number - 1: names.get(name, name) for name, number in mapping["buttons"].items()}
    first_hat = mapping["button_count"]
    buttons.update({first_hat + i: "D-Pad " + d for i, d in enumerate(("Up", "Right", "Down", "Left"))})
    axes = {wine_axis_index(mapping, "Steering"): "Steering",
            wine_axis_index(mapping, "Gas"): "Accelerator",
            wine_axis_index(mapping, "Brake"): "Brake"}

    root = ET.Element("InputDeviceAlias")
    devices = _property(root, "Array", "Devices")
    for product in (evdev.PRODUCT, bridge.PRODUCT):
        device = _property(devices, "Struct")
        _property(device, "Int", "DeviceVendorID", evdev.VENDOR)
        _property(device, "Int", "DeviceProductID", product)
    _property(root, "Str", "DeviceName", PROFILE)
    _property(root, "Str", "DeviceType", "Wheel")
    aliases = _property(root, "Map", "Aliases")
    for kind, entries in ((1, buttons), (0, axes)):
        group = _property(_property(aliases, "Int", key=kind), "Struct")
        index = _property(group, "Map", "KeyMetaByIndex")
        for number, name in sorted(entries.items()):
            entry = _property(_property(index, "Int", key=number), "Struct")
            _property(entry, "Str", "AliasName", name)
    ET.indent(root, "\t")
    return _to_bytes(root)


def ccd2_bindings(base, alias):
    known = {p.get("Value") for p in ET.fromstring(alias).iter("StrProperty")
             if p.get("Name") == "AliasName"}
    root = ET.fromstring(base)
    for bind in root.iter("StructProperty"):
        fields = {p.get("Name"): p for p in bind if p.get("Name") in ("Device", "Key", "Invert")}
        if "Key" not in fields or "Device" not in fields or fields["Device"].get("Value") != "THRUSTMASTER_T150":
            continue
        key = fields["Key"].get("Value")
        if key not in known:
            # The T150 has pedals or buttons the T100 lacks. The game's own files
            # never invert an input that is not bound.
            key = "L3" if key == "Clutch" and "L3" in known else None
            if "Invert" in fields:
                fields["Invert"].set("Value", "False")
        fields["Device"].set("Value", "THRUSTMASTER_T100" if key else "Keyboard")
        fields["Key"].set("Value", key or "None")
    return _to_bytes(root)


def _read(folder, name):
    path = os.path.join(folder, name)
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        raise ProfileError(f"{path} is missing. Verify the game files in Steam and try again.") from None


def build(number, folder, mapping):
    """Return {relative path: content} for one game."""
    mapping = copy.deepcopy(mapping)
    if number == 1:
        return {
            os.path.join(CCD1_DIR, "aliases", PROFILE + ".xml"): ccd1_alias(mapping),
            os.path.join(CCD1_PRESETS, "Thrustmaster.T100.xml"): ccd1_preset(_read(folder, CCD1_BASE), mapping),
        }
    alias = ccd2_alias(mapping)
    return {
        os.path.join(CCD2_DIR, "RawInputAlias", PROFILE + ".xml"): alias,
        os.path.join(CCD2_DIR, "Bindings", "Joystick", PROFILE + ".xml"):
            ccd2_bindings(_read(folder, CCD2_BASE), alias),
    }


def _digest(data):
    return hashlib.sha256(data).hexdigest()


class Record:
    """Remembers which files were installed, so only those are ever touched."""

    def __init__(self, path=None):
        state = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
        self.path = path or os.path.join(state, "thrustmaster-t100", "installed.json")
        try:
            with open(self.path) as f:
                self.files = json.load(f)
        except FileNotFoundError:
            self.files = {}

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w") as f:
            json.dump(self.files, f, indent=2)
            f.write("\n")

    def owns(self, path):
        """True if the file is exactly what we wrote."""
        with open(path, "rb") as f:
            return self.files.get(path) == _digest(f.read())


def install(folder, files, record):
    for name, data in files.items():
        path = os.path.join(folder, name)
        if os.path.exists(path) and not record.owns(path):
            with open(path, "rb") as f:
                if f.read() != data:
                    raise ProfileError(f"{path} exists and was changed by you or the game. "
                                       "Move it away first if you want the generated profile.")
    for name, data in files.items():
        path = os.path.join(folder, name)
        with open(path, "wb") as f:
            f.write(data)
        record.files[path] = _digest(data)
        record.save()
        yield path


def remove(record):
    """Delete installed files. Files changed since then are kept."""
    for path in list(record.files):
        if not os.path.exists(path):
            yield path, "already gone"
        elif record.owns(path):
            os.remove(path)
            yield path, "removed"
        else:
            yield path, "kept, it was changed after installation"
            continue
        del record.files[path]
        record.save()


def status(number, folder, mapping):
    """Return 'installed', 'missing' or 'different'."""
    states = set()
    for name, data in build(number, folder, mapping).items():
        path = os.path.join(folder, name)
        if not os.path.exists(path):
            states.add("missing")
            continue
        with open(path, "rb") as f:
            states.add("installed" if f.read() == data else "different")
    return states.pop() if len(states) == 1 else "different"


def games(settings):
    """Yield (number, name, folder or None) for both games."""
    for number, game in steam.GAMES.items():
        yield number, game["name"], steam.find_game(number, settings)
