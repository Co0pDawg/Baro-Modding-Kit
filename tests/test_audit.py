"""Tests for audit.py: one small synthetic game and mod tree per check, plus the CLI.

Run: python -m pytest -q tests/test_audit.py
The optional smoke test audits a real mod when BAROTRAUMA_DIR names a Barotrauma install and
AUDIT_MOD_DIR names a mod folder; it only checks that the mod loads.
"""
import io
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

import audit

REAL_WORKSHOP_DIRS = audit.default_workshop_dirs

FILES = {
    "game/Content/ContentPackages/Vanilla.xml": """<contentpackage name="Vanilla" gameversion="9.9.9.9">
  <Item file="Content/Items/v.xml" />
  <Afflictions file="Content/Afflictions.xml" />
  <ContainerTag file="Content/ContainerTags.xml" />
  <Jobs file="Content/Jobs.xml" />
  <Particles file="Content/Particles/ParticlePrefabs.xml" />
</contentpackage>""",
    "game/Content/ContentPackages/Broken.xml": "<contentpackage name=",
    "game/Content/Items/v.xml": """<Items>
  <Item identifier="steel" tags="smallitem,metal" aliases="oldsteel">
    <Sprite texture="Content/Items/v.png" />
    <ItemContainer><Containable items="runtimeonly" /></ItemContainer>
  </Item>
  <Item identifier="wrench" scale="0.5" tags="smallitem,tool">
    <Holdable slots="Any" aimpos="1.0" />
    <Price baseprice="10" />
  </Item>
  <Item identifier="lamp" scale="1" />
</Items>""",
    "game/Content/Items/v.png": "",
    "game/Content/Afflictions.xml": """<Afflictions>
  <CPRSettings revivechanceperskill="1" />
  <Affliction identifier="burn" type="burn"><Effect minstrength="0" /></Affliction>
  <Bleeding identifier="bleeding" type="bleeding" />
  <Affliction identifier="rads"><Effect minstrength="0" /></Affliction>
  <Affliction identifier="cut" type="wound"><Effect minstrength="0" /></Affliction>
</Afflictions>""",
    "game/Content/ContainerTags.xml": """<ContainerTags><ContainerTag identifier="medcab" /></ContainerTags>""",
    "game/Content/Jobs.xml": """<Jobs><Job identifier="captain" /></Jobs>""",
    "game/Content/Particles/ParticlePrefabs.xml": """<prefabs><spark lifetime="1" /></prefabs>""",
    "game/DLC/Test DLC/filelist.xml": """<ContentPackage name="Test DLC" modversion="1.0">
  <Item file="%ModDir%/Content/Items/d.xml" />
  <ItemExtensions file="%ModDir%/Content/Items/ext.xml" />
  <Particles file="%ModDir%/Content/Particles/p.xml" />
</ContentPackage>""",
    "game/DLC/Test DLC/Content/Items/d.xml": """<Items>
  <Item identifier="dlcthing" tags="vent" />
  <Override><Item identifier="lamp" scale="2" /></Override>
</Items>""",
    "game/DLC/Test DLC/Content/Items/dlc.png": "",
    "game/DLC/Test DLC/Content/Items/ext.xml": """<ItemExtensions>
  <Extension identifier="_ext_vents" tags="vent"><InfestableVentComponent /></Extension>
  <Extension identifier="my_good"><ExtraComponent /></Extension>
</ItemExtensions>""",
    "game/DLC/Test DLC/Content/Particles/p.xml": """<Particles><dlcspark /></Particles>""",
    "game/LocalMods/Installed/filelist.xml": """<contentpackage name="Installed Pkg" />""",
    "game/LocalMods/Installed/y.png": "",
    "mod/filelist.xml": """<contentpackage name="Mod" gameversion="1.7.7.0">
  <Afflictions file="%ModDir%/Afflictions.xml" />
  <Item file="%ModDir%/Items/m.xml" />
  <Item file="%ModDir%/Items/o.xml" />
  <Particles file="%ModDir%/Particles/Loaded.xml" />
  <Text file="%ModDir%/Texts/English.xml" />
</contentpackage>""",
    "mod/Texts/English.xml": "only has to exist",
    "mod/Particles/Loaded.xml": """<prefabs><modspark /></prefabs>""",
    "mod/Particles/Unloaded.xml": """<prefabs><myunloaded /></prefabs>""",
    "mod/Afflictions.xml": """<Afflictions>
  <Affliction identifier="my_aff" type="my_type">
    <Effect resistancefor="burn"><StatusEffect><ReduceAffliction identifier="gone_reduce" /></StatusEffect></Effect>
    <Effect resistancefor="gone_resist" />
    <WeirdThing />
  </Affliction>
</Afflictions>""",
    "mod/Items/m.xml": """<Items>
  <Item identifier="my_good" tags="mine" cargocontaineridentifier="steel">
    <Fabricate suitablefabricators="wrench">
      <RequiredItem identifier="steel" />
      <RequiredItem tag="metal" />
      <Item identifier="steel" />
      <Item tag="metal" />
    </Fabricate>
    <Deconstruct><Item identifier="steel" /></Deconstruct>
    <PreferredContainer primary="medcab" secondary="smallitem" />
    <Sprite texture="%ModDir%/Items/ok.png" />
    <InventoryIcon texture="local.png" />
    <Sound file="Content/Items/dlc.png" />
    <DecorativeSprite texture="%ModDir:Installed Pkg%/y.png" />
    <DamageModifier afflictionidentifiers="burn" afflictiontypes="bleeding" />
    <DamageModifier afflictionidentifiers="cut" afflictiontypes="wound,my_type" />
    <Holdable slots="Any">
      <RequiredItem items="id_captain,com,jobid:captain" type="Picked" />
      <RequiredItem items="oldsteel" type="Contained" />
      <RequiredItem tags="metal" type="Contained" />
      <StatusEffect type="OnUse">
        <Affliction identifier="burn" />
        <ReduceAffliction type="bleeding" />
        <ReduceAffliction type="wound" />
        <SpawnItem identifiers="steel" />
        <ParticleEmitter particle="Spark" />
        <ParticleEmitter particle="dlcspark" />
        <ParticleEmitter particle="modspark" />
      </StatusEffect>
      <ParticleEmitterHitItem identifiers="metal" />
    </Holdable>
    <ItemContainer><Containable items="runtimeonly" /></ItemContainer>
  </Item>
  <Item identifier="my_bad" cargocontaineridentifier="gone_cargo">
    <Fabricate suitablefabricators="gone_fabricator">
      <RequiredItem identifier="gone_item" />
      <RequiredItem tag="gone_tag" />
      <Item identifier="gone_fabitem" />
      <Item tag="gone_fabtag" />
    </Fabricate>
    <Deconstruct><Item identifier="gone_decon" /></Deconstruct>
    <PreferredContainer primary="gonecab" />
    <Sprite texture="%ModDir%/Items/missing.png" />
    <BrokenSprite texture="Content/Items/V.PNG" />
    <DecorativeSprite texture="%ModDir:Other Mod%/x.png" />
    <DecorativeSprite texture="%ModDir:Installed Pkg%/z.png" />
    <Sound file="Content/Items/nope.ogg" />
    <RemovedComponent />
    <DamageModifier afflictionidentifiers="gone_dmgaff" afflictiontypes="gone_dmgtype" />
    <DamageModifier afflictiontypes="rads" afflictionidentifiers="wound" />
    <Holdable slots="Any" newattr="1" particles="myunloaded">
      <RequiredItem items="jobid:nojob" type="Picked" />
      <RequiredItem tags="gone_tags" type="Contained" />
      <StatusEffect type="OnUse" targets="gone_target">
        <SpawnItem identifiers="gone_spawn" />
        <Affliction identifier="gone_aff" />
        <ParticleEmitter particle="noparticle" />
      </StatusEffect>
      <ParticleEmitterHitItem identifiers="gone_hit" />
    </Holdable>
  </Item>
  <Item identifier="my_variant" variantof="my_good" />
  <Item identifier="my_orphan" variantof="nothere" />
  <Item identifier="my_orphan2" inheritfrom="nothere2" />
  <Item identifier="steel" tags="smallitem" />
  <Item identifier="my_vent" tags="vent,mine" />
  <Item identifier="my_twice" />
  <Item identifier="my_twice" />
</Items>""",
    "mod/Items/ok.png": "",
    "mod/Items/local.png": "",
    "mod/Items/o.xml": """<Override>
  <Items>
    <Item identifier="wrench" scale="0.75" Tags="tool, smallitem">
      <Holdable slots="Any" aimpos="1" />
      <Extra />
    </Item>
    <Item identifier="lamp" scale="3" />
  </Items>
</Override>""",
}


class AuditFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        for rel, text in FILES.items():
            path = os.path.join(cls.tmp.name, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text)
        cls.game = os.path.join(cls.tmp.name, "game")
        cls.mod = os.path.join(cls.tmp.name, "mod")
        # Keep the real Workshop folder out of the fixture's audits.
        cls.no_workshop = mock.patch.object(audit, "default_workshop_dirs", lambda: [])
        cls.no_workshop.start()
        cls.r = audit.audit(cls.game, cls.mod)

    @classmethod
    def tearDownClass(cls):
        cls.no_workshop.stop()
        cls.tmp.cleanup()

    def test_loads_mod_and_game(self):
        self.assertEqual(len(self.r["errors"]), 1)
        self.assertIn("Content/ContentPackages/Broken.xml", self.r["errors"][0])  # guarded, not a crash
        self.assertEqual(self.r["mod_items"], 11)
        self.assertEqual(self.r["mod_afflictions"], 1)
        self.assertIn("Test DLC 1.0", self.r["versions"])

    def test_a_unresolved_references(self):
        got = {(ident, kind, value) for _, ident, _, kind, value in self.r["a_missing"]}
        self.assertEqual(got, {
            ("my_bad", "item", "gone_cargo"),
            ("my_bad", "id_or_tag", "gone_fabricator"),
            ("my_bad", "item", "gone_item"),
            ("my_bad", "tag", "gone_tag"),
            ("my_bad", "item", "gone_fabitem"),
            ("my_bad", "tag", "gone_fabtag"),
            ("my_bad", "item", "gone_decon"),
            ("my_bad", "container", "gonecab"),
            ("my_bad", "idcard", "jobid:nojob"),
            ("my_bad", "tag", "gone_tags"),
            ("my_bad", "id_or_tag", "gone_target"),
            ("my_bad", "item", "gone_spawn"),
            ("my_bad", "affliction", "gone_aff"),
            ("my_bad", "particle", "noparticle"),
            ("my_bad", "id_or_tag", "gone_hit"),
            ("my_bad", "affliction", "gone_dmgaff"),
            ("my_bad", "affliction_type", "gone_dmgtype"),
            ("my_bad", "affliction_type", "rads"),
            ("my_bad", "affliction", "wound"),
            ("my_aff", "affliction_or_type", "gone_reduce"),
            ("my_aff", "affliction_or_type", "gone_resist"),
        })
        self.assertEqual([(i, v, t) for _, i, _, _, v, t in self.r["a_alias"]], [("my_good", "oldsteel", "steel")])
        self.assertEqual(sorted(v for _, _, _, _, v in self.r["a_runtime"]), ["com", "id_captain", "runtimeonly"])

    def test_a_particles_in_unloaded_mod_file(self):
        self.assertEqual([(i, v, where) for _, i, _, v, where in self.r["a_particles_unloaded"]],
                         [("my_bad", "myunloaded", "Particles/Unloaded.xml")])

    def test_b_duplicates(self):
        dups = sorted((ident, why.split(":")[0]) for _, ident, _, why in self.r["b_duplicates"])
        self.assertEqual(dups, [("my_twice", "defined more than once in mod")] * 2
                         + [("steel", "also defined in game")])

    def test_c_override_diff(self):
        overrides = {ident: (f, game_file, diffs) for f, ident, game_file, diffs in self.r["c_overrides"]}
        self.assertEqual(set(overrides), {"wrench", "lamp"})
        f, game_file, diffs = overrides["wrench"]
        self.assertEqual((f, game_file), ("Items/o.xml", "Content/Items/v.xml"))
        text = "\n".join(diffs)
        self.assertIn("Item @scale: game = '0.5', mod = '0.75'", text)
        self.assertIn("+ only in mod: <Extra>", text)
        self.assertIn("- only in game: <Price baseprice=\"10\">", text)
        self.assertNotIn("aimpos", text)  # 1.0 == 1
        self.assertNotIn("@tags", text)  # same set, other order and case of the name
        self.assertEqual(len(diffs), 3)

    def test_c_diffs_against_dlc_override(self):
        f, game_file, diffs = {i: (f, g, d) for f, i, g, d in self.r["c_overrides"]}["lamp"]
        self.assertEqual(game_file, "DLC/Test DLC/Content/Items/d.xml")
        self.assertEqual(diffs, ["Item @scale: game = '2', mod = '3'"])

    def test_d_paths(self):
        broken = {value: detail for _, _, _, value, detail in self.r["d_broken"]}
        self.assertEqual(set(broken), {"%ModDir%/Items/missing.png", "Content/Items/nope.ogg",
                                       "%ModDir:Other Mod%/x.png", "%ModDir:Installed Pkg%/z.png"})
        self.assertIn("'Other Mod'", broken["%ModDir:Other Mod%/x.png"])
        self.assertIn("not installed", broken["%ModDir:Other Mod%/x.png"])
        self.assertIn("not found in package 'Installed Pkg'", broken["%ModDir:Installed Pkg%/z.png"])
        self.assertEqual([(v, d) for _, _, _, v, d in self.r["d_case"]],
                         [("Content/Items/V.PNG", "on disk as Content/Items/v.png")])

    def test_e_elements_and_attributes(self):
        # The fixture game uses few elements, so only assert both directions on chosen ones.
        got = {(i, t) for _, i, t in self.r["e_elements"]}
        self.assertTrue({("my_bad", "RemovedComponent"), ("wrench", "Extra"), ("my_aff", "WeirdThing")} <= got)
        self.assertFalse({("my_bad", "Holdable"), ("my_good", "Sprite"), ("wrench", "Holdable"),
                          ("my_good", "Item"), ("my_aff", "Affliction"), ("my_aff", "Effect")} & got)
        self.assertIn(("item", "holdable", "newattr"), self.r["e_attributes"])
        self.assertIn(("affliction", "effect", "resistancefor"), self.r["e_attributes"])
        self.assertNotIn(("item", "holdable", "slots"), self.r["e_attributes"])
        self.assertNotIn(("affliction", "affliction", "type"), self.r["e_attributes"])

    def test_f_variants(self):
        self.assertEqual(sorted((i, v) for _, i, _, _, v in self.r["f_variants"]),
                         [("my_orphan", "nothere"), ("my_orphan2", "nothere2")])

    def test_g_extensions(self):
        self.assertEqual(sorted((i, how) for _, i, _, how, _ in self.r["g_extensions"]),
                         [("my_good", "identifier"), ("my_vent", "tag vent")])

    def test_cli_writes_report(self):
        out = os.path.join(self.tmp.name, "out", "report.md")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(audit.main([self.game, "--mod", self.mod, "--out", out]), 0)
        with open(out, encoding="utf-8") as fh:
            report = fh.read()
        for heading in ("## a. Unresolved references, by value", "## a. Particles defined only in",
                        "## b. Duplicate", "## c. Overridden", "## d. Broken asset paths", "## e. Element names",
                        "## f. Missing variantof", "## g. Mod items selected"):
            self.assertIn(heading, report)
        self.assertNotIn(self.tmp.name, report)  # report paths stay relative
        self.assertTrue(report.startswith("# Mod audit report: Mod\n"))  # title from the mod's filelist name

    def test_cli_refuses_to_overwrite_without_force(self):
        out = os.path.join(self.tmp.name, "out2", "report.md")
        os.makedirs(os.path.dirname(out))
        with open(out, "w", encoding="utf-8") as fh:
            fh.write("old report")
        with redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as stop:
            audit.main([self.game, "--mod", self.mod, "--out", out])
        self.assertEqual(stop.exception.code, 2)
        self.assertIn("pass --force", err.getvalue())
        with open(out, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "old report")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(audit.main([self.game, "--mod", self.mod, "--out", out, "--force"]), 0)
        backups = [n for n in os.listdir(os.path.dirname(out)) if n.endswith(".bak")]
        self.assertEqual(len(backups), 1)
        with open(os.path.join(os.path.dirname(out), backups[0]), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "old report")
        with open(out, encoding="utf-8") as fh:
            self.assertIn("# Mod audit report", fh.read())

    def test_game_folder_from_environment(self):
        with mock.patch.dict(os.environ, {"BAROTRAUMA_DIR": self.game}), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(audit.main(["--mod", self.mod]), 0)
        self.assertIn("## a. Unresolved references", out.getvalue())
        env = {k: v for k, v in os.environ.items() if k != "BAROTRAUMA_DIR"}
        with mock.patch.dict(os.environ, env, clear=True), redirect_stderr(io.StringIO()) as err, \
                self.assertRaises(SystemExit) as stop:
            audit.main(["--mod", self.mod])
        self.assertEqual(stop.exception.code, 2)
        self.assertIn("set BAROTRAUMA_DIR", err.getvalue())

    def test_cli_rejects_folders_that_are_not_game_or_mod(self):
        for args, needle in (([self.mod, "--mod", self.mod], "Vanilla.xml"),
                             ([self.game, "--mod", self.game], "filelist.xml")):
            with redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
                audit.main(args)
            self.assertIn(needle, err.getvalue())


PACKAGE_FILES = {
    "game/Content/ContentPackages/Vanilla.xml": '<contentpackage name="Vanilla" gameversion="9.9.9.9" />',
    "game/LocalMods/Local/filelist.xml": '<contentpackage name="Local Pkg" />',
    "game/LocalMods/Local/l.png": "",
    "workshop/3000000001/filelist.xml": '<contentpackage name="Workshop Pkg" />',
    "workshop/3000000001/w.png": "",
    "more/Extra/filelist.xml": '<contentpackage name="Extra Pkg" altnames="Extra Classic" />',
    "more/Extra/e.png": "",
    "mod/filelist.xml": """<contentpackage name="Mod">
  <Item file="%ModDir%/Items/m.xml" />
  <Submarine file="%ModDir%/Boat.sub" />
  <Other file="%ModDir%/pic.png" />
  <Submarine file="%ModDir%/Gone.sub" />
</contentpackage>""",
    "mod/Boat.sub": "\x1f not xml at all",
    "mod/pic.png": "\x89PNG not xml",
    "mod/Items/m.xml": """<Items>
  <Item identifier="my_thing">
    <Sprite texture="%ModDir:Local Pkg%/l.png" />
    <DecorativeSprite texture="%ModDir:Workshop Pkg%/w.png" />
    <DecorativeSprite texture="%ModDir:Extra Classic%/e.png" />
    <DecorativeSprite texture="%ModDir:Gone Pkg%/g.png" />
  </Item>
</Items>""",
}


class AuditPackagesAndFiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for rel, text in PACKAGE_FILES.items():
            path = os.path.join(self.tmp.name, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text)
        self.game = os.path.join(self.tmp.name, "game")
        self.mod = os.path.join(self.tmp.name, "mod")
        self.workshop = os.path.join(self.tmp.name, "workshop")
        self.more = os.path.join(self.tmp.name, "more")
        patcher = mock.patch.object(audit, "default_workshop_dirs", lambda: [self.workshop])
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_only_xml_entries_are_parsed_and_others_must_exist(self):
        r = audit.audit(self.game, self.mod)
        self.assertEqual(r["errors"], ["Gone.sub: listed in mod filelist but not found"])
        self.assertEqual(r["mod_items"], 1)

    def test_other_packages_are_found_in_workshop_and_mods_dirs(self):
        r = audit.audit(self.game, self.mod, [self.more])
        broken = {value: detail for _, _, _, value, detail in r["d_broken"]}
        self.assertEqual(set(broken), {"%ModDir:Gone Pkg%/g.png"})
        detail = broken["%ModDir:Gone Pkg%/g.png"]
        self.assertTrue(detail.startswith("refers to another package 'Gone Pkg', not installed (searched: "
                                          "<game>/DLC; <game>/LocalMods; <game>/Mods; "), detail)
        self.assertIn(audit._shown(self.workshop), detail)
        self.assertTrue(detail.endswith(audit._shown(self.more) + ")"), detail)
        without = audit.audit(self.game, self.mod)
        self.assertEqual({v for _, _, _, v, _ in without["d_broken"]},
                         {"%ModDir:Gone Pkg%/g.png", "%ModDir:Extra Classic%/e.png"})

    def test_mods_dir_may_name_one_mod_folder(self):
        r = audit.audit(self.game, self.mod, [os.path.join(self.more, "Extra")])
        self.assertEqual({v for _, _, _, v, _ in r["d_broken"]}, {"%ModDir:Gone Pkg%/g.png"})

    def test_cli_takes_repeatable_mods_dir(self):
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(audit.main([self.game, "--mod", self.mod, "--mods-dir", self.more,
                                         "--mods-dir", self.workshop]), 0)
        self.assertNotIn("Extra Classic", out.getvalue())
        self.assertIn("Gone Pkg", out.getvalue())

    def test_malformed_mod_filelist_exits_2_with_one_line(self):
        with open(os.path.join(self.mod, "filelist.xml"), "w", encoding="utf-8") as fh:
            fh.write("<contentpackage name=")
        with redirect_stderr(io.StringIO()) as err, redirect_stdout(io.StringIO()) as out:
            self.assertEqual(audit.main([self.game, "--mod", self.mod]), 2)
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(err.getvalue().count("\n"), 1)
        self.assertIn("filelist.xml is not well-formed XML", err.getvalue())

    def test_default_workshop_folder_per_platform(self):
        tail = os.path.join("Daedalic Entertainment GmbH", "Barotrauma", "WorkshopMods", "Installed")
        home = os.path.expanduser("~")
        cases = [
            ("win32", {"LOCALAPPDATA": "C:/LAD"}, os.path.join("C:/LAD", tail)),
            ("linux", {"XDG_DATA_HOME": "/xdg"}, os.path.join("/xdg", tail)),
            ("linux", {}, os.path.join(home, ".local", "share", tail)),
            ("darwin", {}, os.path.join(home, "Library", "Application Support", tail)),
        ]
        for platform, env, expected in cases:
            clean = {k: v for k, v in os.environ.items() if k not in ("LOCALAPPDATA", "XDG_DATA_HOME")}
            with mock.patch.object(audit.sys, "platform", platform), \
                    mock.patch.dict(os.environ, {**clean, **env}, clear=True):
                self.assertEqual(REAL_WORKSHOP_DIRS(), [expected], platform)
        with mock.patch.object(audit.sys, "platform", "win32"), mock.patch.dict(os.environ, clean, clear=True):
            self.assertEqual(REAL_WORKSHOP_DIRS(), [])


@unittest.skipUnless(os.path.isdir(os.environ.get("BAROTRAUMA_DIR", ""))
                     and os.path.isdir(os.environ.get("AUDIT_MOD_DIR", "")),
                     "set BAROTRAUMA_DIR and AUDIT_MOD_DIR to audit a real mod")
class RealModSmoke(unittest.TestCase):
    def test_real_mod_loads(self):
        r = audit.audit(os.environ["BAROTRAUMA_DIR"], os.environ["AUDIT_MOD_DIR"])
        self.assertEqual(r["errors"], [])
        audit.render(r)


class FileGroups(unittest.TestCase):
    def test_files_in_a_file_group_are_audited(self):
        """A <FileGroup> holds files that load on a condition, such as a DLC being enabled."""
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(audit, "default_workshop_dirs", lambda: []):
            files = {rel: text for rel, text in FILES.items() if rel.startswith("game/")}
            files["mod/filelist.xml"] = """<contentpackage name="Mod">
  <FileGroup>
    <Conditional dependencies="testdlc" />
    <Item file="%ModDir%/grouped.xml" />
    <Item file="%ModDir%/gone.xml" />
  </FileGroup>
</contentpackage>"""
            files["mod/grouped.xml"] = """<Override><Item identifier="lamp" scale="3" /></Override>"""
            for rel, text in files.items():
                path = os.path.join(tmp, rel)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(text)
            r = audit.audit(os.path.join(tmp, "game"), os.path.join(tmp, "mod"))
        self.assertEqual(r["mod_items"], 1)
        self.assertEqual([ident for _, ident, _, _ in r["c_overrides"]], ["lamp"])
        self.assertTrue(any("gone.xml" in e for e in r["errors"]))


class OwnFolderPaths(unittest.TestCase):
    """What the game accepts for a package's own folder, and files it refuses to do without."""

    def audit(self, filelist, files):
        with tempfile.TemporaryDirectory() as tmp:
            game, mod = os.path.join(tmp, "game"), os.path.join(tmp, "mod")
            files = {os.path.join(mod, *k.split("/")): v for k, v in files.items()}
            files[os.path.join(mod, "filelist.xml")] = filelist
            files[os.path.join(game, "Content", "ContentPackages", "Vanilla.xml")] = '<contentpackage name="Vanilla" />'
            for path, text in files.items():
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(text)
            with mock.patch.object(audit, "default_workshop_dirs", lambda: []):
                return audit.audit(game, mod)

    def test_own_name_altname_and_workshop_id(self):
        for own in ("my mod", "Old Name", "123"):
            with self.subTest(own):
                r = self.audit(
                    '<contentpackage name="My Mod" altnames="Old Name" steamworkshopid="123">'
                    f'<Item file="%ModDir:{own}%/i.xml" /></contentpackage>',
                    {"i.xml": f'<Items><Item identifier="a"><Sprite texture="%ModDir:{own}%/a.png" /></Item></Items>',
                     "a.png": ""},
                )
                self.assertEqual((r["errors"], r["mod_items"], r["d_broken"]), ([], 1, []))

    def test_missing_text_file_is_a_load_error(self):
        r = self.audit('<contentpackage name="M"><Text file="%ModDir%/English.xml" /></contentpackage>', {})
        self.assertEqual(r["errors"], ["English.xml: listed in mod filelist but not found"])


if __name__ == "__main__":
    unittest.main()
