"""Tests for settings, game detection and profile files. Uses made-up game files."""
import io
import json
import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from argparse import Namespace
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lib"))

from t100 import ccd, cli, config, steam  # noqa: E402

CCD1_PRESET = """<?xml version="1.0"?>
<Preset name="Thrustmaster T150" scheme="Wheel" targetDevice="Thrustmaster T150 Racing Wheel">
  <Bindings>
    <Binding gameAction="PlayerCarGas"><InputInfoPrimary deviceInputType="Joystick" inputName="axis:rz: *" device="T150" port="{1}" modifier="[None]" /></Binding>
    <Binding gameAction="PlayerCarClutch"><InputInfoPrimary deviceInputType="Joystick" inputName="slider:0: *" device="T150" port="{1}" modifier="[None]" /></Binding>
    <Binding gameAction="PlayerCarToggleHandBrake"><InputInfoPrimary deviceInputType="Joystick" inputName="button:5" device="T150" port="{1}" modifier="[None]" /></Binding>
    <Binding gameAction="PlayerCarPlayHorn"><InputInfoPrimary deviceInputType="Keyboard" inputName="H" device="" port="" modifier="[None]" /></Binding>
  </Bindings>
  <Parameters><Parameter name="PlayerCarSteering:DeadZone" value="0.03" /></Parameters>
</Preset>"""


def _bind(device, key):
    return (f'<StructProperty><StrProperty Name="Device" Value="{device}" />'
            f'<StrProperty Name="Key" Value="{key}" />'
            f'<BoolProperty Name="Invert" Value="{key in ("Accelerator", "Clutch", "Paddle9")}" /></StructProperty>')


CCD2_BINDINGS = ('<?xml version="1.0" encoding="UTF-8"?>\n<BindingDeviceData>' +
                 _bind("THRUSTMASTER_T150", "Accelerator") + _bind("THRUSTMASTER_T150", "Clutch") +
                 _bind("THRUSTMASTER_T150", "Paddle9") +
                 _bind("THRUSTMASTER_T150", "Cross") + _bind("Keyboard", "87") + "</BindingDeviceData>")


class Settings(unittest.TestCase):
    def test_env_file(self):
        parsed = config.parse('# note\nSTEAM_BIN = "steam.real"\n\nCCD1_DIR=/a b/c\nbroken\n')
        self.assertEqual(parsed, {"STEAM_BIN": "steam.real", "CCD1_DIR": "/a b/c"})

    def test_defaults_and_overrides(self):
        self.assertEqual(config.load("/nonexistent", {})["STEAM_BIN"], "steam")
        self.assertEqual(config.load("/nonexistent", {"STEAM_BIN": "x"})["STEAM_BIN"], "x")

    def test_example_lists_every_setting(self):
        with open(os.path.join(config.REPO, ".env.example")) as f:
            self.assertEqual(config.parse(f.read()), config.DEFAULTS)


class Games(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = os.path.realpath(folder.name)
        self.library = os.path.join(self.base, "Second Disk")
        self.root = os.path.join(self.base, "Steam")
        self.settings = dict(config.DEFAULTS, STEAM_ROOT=self.root)
        self.write(self.root, "steamapps/libraryfolders.vdf",
                   f'"0"\n{{ "path" "{self.root}" }}\n"1"\n{{ "path" "{self.library}" }}\n'
                   '"2"\n{ "path" "/not/mounted" }')
        for appid, name in ((493490, "City Car Driving"), (2327720, "City Car Driving 2.0")):
            self.write(self.library, f"steamapps/appmanifest_{appid}.acf", f'"installdir"\t\t"{name}"')
        self.one = os.path.join(self.library, "steamapps/common/City Car Driving")
        self.two = os.path.join(self.library, "steamapps/common/City Car Driving 2.0")
        self.write(self.one, ccd.CCD1_BASE, CCD1_PRESET)
        self.write(self.one, os.path.join(ccd.CCD1_DIR, "aliases", "other.xml"), "<Alias/>")
        self.write(self.two, ccd.CCD2_BASE, CCD2_BINDINGS)
        self.write(self.two, os.path.join(ccd.CCD2_DIR, "RawInputAlias", "other.xml"), "<x/>")
        self.record = ccd.Record(os.path.join(self.base, "state", "installed.json"))
        self.mapping = ccd.load_mapping()

    @staticmethod
    def write(folder, name, text):
        path = os.path.join(folder, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def test_launch_options(self):
        self.assertEqual(steam.launch_options(2327720, self.settings), [])
        self.write(self.root, "userdata/1/config/localconfig.vdf",
                   '"apps" { "493490" { "LaunchOptions" "other" } "2327720" { "x{" { "a" "}" } '
                   '"LaunchOptions" "\\"/a b/t100\\" bridge -- %command%" } "5" { "LaunchOptions" "no" } }')
        self.write(self.root, "userdata/2/config/localconfig.vdf", '"2327720" { "LastPlayed" "1" }')
        self.assertEqual(steam.launch_options(2327720, self.settings), ['"/a b/t100" bridge -- %command%'])

    def test_wine_uses_the_bridge_only_for_the_second_game(self):
        one, _ = steam.launch_command(1, self.settings, wine=True)
        two, extra = steam.launch_command(2, dict(self.settings, WINEPREFIX="/p"), wine=True)
        self.assertEqual(one[0], "wine")
        self.assertEqual(two[1:4], ["bridge", "--", "wine"])
        self.assertEqual(extra, {"WINEPREFIX": "/p"})

    def snapshot(self):
        result = {}
        for folder in (self.one, self.two):
            for parent, _, names in os.walk(folder):
                for name in names:
                    with open(os.path.join(parent, name), "rb") as f:
                        result[os.path.join(parent, name)] = f.read()
        return result

    def install_all(self):
        for number, _, folder in ccd.games(self.settings):
            list(ccd.install(folder, ccd.build(number, folder, self.mapping), self.record))

    def test_detection(self):
        self.assertEqual(steam.find_game(1, self.settings), self.one)
        self.assertEqual(steam.find_game(2, self.settings), self.two)
        self.settings["CCD1_DIR"] = self.two
        self.assertEqual(steam.find_game(1, self.settings), self.two)

    def test_launch_commands(self):
        self.settings.update(STEAM_BIN="steam.real", WINEPREFIX="/p")
        self.assertEqual(steam.launch_command(2, self.settings), (["steam.real", "-applaunch", "2327720"], {}))
        command, extra = steam.launch_command(1, self.settings, wine=True)
        self.assertEqual((command[0], extra), ("wine", {"WINEPREFIX": "/p"}))

    def test_install_and_remove_leave_the_game_unchanged(self):
        before = self.snapshot()
        self.install_all()
        after = self.snapshot()
        self.assertEqual(len(after), len(before) + 4)
        self.assertEqual({k: after[k] for k in before}, before)
        self.assertEqual(ccd.status(1, self.one, self.mapping), "installed")
        self.install_all()  # running it again is fine
        self.assertEqual({r for _, r in ccd.remove(self.record)}, {"removed"})
        self.assertEqual(self.snapshot(), before)

    def test_install_prints_the_launch_option(self):
        with mock.patch.object(ccd, "Record", lambda: self.record), \
                mock.patch.object(cli, "CAPTURE", "/none"), redirect_stdout(io.StringIO()) as out:
            cli.install_profiles(Namespace(), self.settings)
        self.assertEqual(out.getvalue().count(steam.bridge_option()), 1)

    def test_changed_files_are_kept(self):
        self.install_all()
        path = next(iter(self.record.files))
        with open(path, "a") as f:
            f.write("<!-- mine -->")
        with self.assertRaises(ccd.ProfileError):
            self.install_all()
        results = dict(ccd.remove(self.record))
        self.assertIn("kept", results[path])
        self.assertTrue(os.path.exists(path))

    def test_ccd1_profile(self):
        files = list(ccd.build(1, self.one, self.mapping).values())
        alias, preset = map(ET.fromstring, files)
        self.assertEqual(alias.get("targetProductGuid"), "{B65A044F-0000-0000-0000-504944564944}")
        # Wine renames the third axis from RZ to Z
        self.assertEqual({a.get("name"): a.get("axis") for a in alias.iter("Axis")},
                         {"Steering": "x", "Brake": "y", "Gas": "z"})
        info = {b.get("gameAction"): b[0].attrib for b in preset.iter("Binding")}
        self.assertEqual(info["PlayerCarGas"]["inputName"], "Gas: *")
        self.assertNotIn("port", info["PlayerCarGas"])
        self.assertEqual(info["PlayerCarToggleHandBrake"]["inputName"], "Cross")
        self.assertEqual(info["PlayerCarClutch"]["inputName"], "L3")
        self.assertEqual(info["PlayerCarPlayHorn"]["inputName"], "H")
        self.assertEqual(preset.find(".//Parameter").get("value"), "0.00")
        names = {e.get("name") for e in alias} | set(alias.find("Pov").attrib.values())
        for attributes in info.values():
            if attributes["deviceInputType"] == "Joystick":
                self.assertIn(attributes["inputName"].split(":")[0], names)

    def test_ccd2_profile(self):
        alias, bindings = ccd.build(2, self.two, self.mapping).values()
        self.assertIn(b"\r\n", alias)
        text = alias.decode()
        self.assertIn('Name="DeviceVendorID" Value="1103"', text)
        self.assertIn('Name="DeviceProductID" Value="46682"', text)
        self.assertIn('Name="DeviceProductID" Value="256"', text)  # the bridge
        root = ET.fromstring(alias)
        groups = {g.get("Key"): {int(e.get("Key")): e.find(".//StrProperty").get("Value")
                                 for e in g.find("StructProperty/MapProperty")}
                  for g in next(m for m in root if m.get("Name") == "Aliases")}
        self.assertEqual(groups["0"], {0: "Steering", 1: "Brake", 2: "Accelerator"})
        self.assertEqual((groups["1"][0], groups["1"][5], groups["1"][17]), ("LeftPaddle", "Cross", "D-Pad Up"))
        binds = [tuple(p.get("Value") for p in s) for s in ET.fromstring(bindings)]
        self.assertEqual(binds, [("THRUSTMASTER_T100", "Accelerator", "True"), ("THRUSTMASTER_T100", "L3", "False"),
                                 ("Keyboard", "None", "False"), ("THRUSTMASTER_T100", "Cross", "False"),
                                 ("Keyboard", "87", "False")])

    def test_clutch_without_l3_is_released(self):
        del self.mapping["buttons"]["L3"]
        _, bindings = ccd.build(2, self.two, self.mapping).values()
        clutch = [p.get("Value") for p in ET.fromstring(bindings)[1]]
        self.assertEqual(clutch, ["Keyboard", "None", "False"])

    def test_capture_with_combined_pedals_is_refused(self):
        path = os.path.join(self.base, "wheel.json")
        with open(path, "w") as f:
            json.dump({"pedal_mode": "combined"}, f)
        with self.assertRaises(ccd.ProfileError):
            ccd.load_mapping(path)


if __name__ == "__main__":
    unittest.main()
