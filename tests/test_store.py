import json
import tempfile
import unittest
from pathlib import Path

from pxd import store


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pxstore-"))
        self.s = store.Store(self.tmp / "profiles.json", self.tmp / "backups")

    def sample(self):
        d = store.default_store()
        d["macros"].append({"id": "spam", "name": "Spam", "mode": "hold", "count": 1,
                            "steps": [{"t": "button", "btn": "BTN_LEFT", "act": "tap"}, {"t": "delay", "ms": 20}]})
        d["profiles"][0]["assignments"] = {
            "BTN_SIDE": {"type": "key", "keys": "ctrl+c"},
            "BTN_EXTRA": {"type": "macro", "id": "spam"},
            "BTN_MIDDLE": {"type": "dpi", "op": "shift", "value": 400},
        }
        p = store.new_profile("game", "Game")
        p["match"]["class"] = "^steam_app_"
        d["profiles"].append(p)
        return d

    def test_missing_file_gives_defaults(self):
        d = self.s.load()
        self.assertEqual(d["default_profile"], "default")
        self.assertEqual(store.validate(d), [])

    def test_round_trip(self):
        d = self.sample()
        self.s.save(d)
        self.assertEqual(self.s.load()["profiles"][0]["assignments"]["BTN_SIDE"]["keys"], "ctrl+c")
        self.assertEqual(self.s.load()["macros"][0]["id"], "spam")

    def test_save_is_atomic_and_leaves_no_tmp(self):
        self.s.save(self.sample())
        self.assertEqual([p.name for p in self.tmp.iterdir() if p.name.startswith(".")], [])

    def test_validation_catches_problems(self):
        d = self.sample()
        d["profiles"][0]["assignments"]["BTN_SIDE"] = {"type": "key", "keys": "ctrl+nonsense"}
        d["profiles"][0]["assignments"]["BTN_LEFT"] = {"type": "macro", "id": "ghost"}
        d["profiles"][1]["match"]["class"] = "(unclosed"
        d["macros"][0]["steps"].append({"t": "delay", "ms": -5})
        errs = " | ".join(store.validate(d))
        for needle in ("nonsense", "ghost", "regex", "delay"):
            self.assertIn(needle, errs)
        with self.assertRaises(ValueError):
            self.s.save(d)

    def test_unknown_button_and_bad_default(self):
        d = self.sample()
        d["profiles"][0]["assignments"]["BTN_NOPE"] = {"type": "default"}
        d["default_profile"] = "missing"
        errs = " | ".join(store.validate(d))
        self.assertIn("BTN_NOPE", errs)
        self.assertIn("default_profile", errs)

    def test_corrupt_file_is_quarantined(self):
        (self.tmp / "profiles.json").write_text("{not json")
        d = self.s.load()
        self.assertEqual(d["default_profile"], "default")
        self.assertIn("invalid", self.s.last_error)
        self.assertFalse((self.tmp / "profiles.json").exists())
        self.assertTrue(list(self.tmp.glob("profiles.json.corrupt-*")))

    def test_semantically_invalid_file_is_quarantined(self):
        (self.tmp / "profiles.json").write_text(json.dumps({"profiles": [], "version": 1}))
        self.s.load()
        self.assertIsNotNone(self.s.last_error)

    def test_newer_version_refused(self):
        (self.tmp / "profiles.json").write_text(json.dumps({"version": 99, "profiles": [store.new_profile()],
                                                            "default_profile": "default"}))
        self.s.load()
        self.assertIn("version", self.s.last_error)

    def test_backups_rotate(self):
        d = self.sample()
        for i in range(store.KEEP_BACKUPS + 5):
            d["profiles"][0]["name"] = f"v{i}"
            self.s.save(d)
        self.assertEqual(len(self.s.backups()), store.KEEP_BACKUPS)

    def test_restore_from_backup(self):
        d = self.sample()
        d["profiles"][0]["name"] = "first"
        self.s.save(d)
        d["profiles"][0]["name"] = "second"
        self.s.save(d)
        newest_backup = self.s.backups()[0]  # holds "first"
        self.s.restore(newest_backup)
        self.assertEqual(self.s.load()["profiles"][0]["name"], "first")

    def test_export_import_replace(self):
        self.s.save(self.sample())
        out = self.tmp / "export.json"
        self.s.export_to(out)
        other = store.Store(self.tmp / "other.json", self.tmp / "b2")
        other.import_from(out)
        self.assertEqual(other.load()["macros"][0]["id"], "spam")

    def test_import_merge_resolves_id_collisions(self):
        self.s.save(self.sample())
        out = self.tmp / "export.json"
        self.s.export_to(out)
        self.s.import_from(out, merge=True)
        d = self.s.load()
        self.assertEqual(len({p["id"] for p in d["profiles"]}), len(d["profiles"]))
        self.assertEqual(len({m["id"] for m in d["macros"]}), len(d["macros"]))
        self.assertEqual(len(d["macros"]), 2)
        # the imported default profile's macro reference was rewritten to the renamed macro
        imported = [p for p in d["profiles"] if p["id"] not in ("default", "game")][0]
        self.assertEqual(imported["assignments"]["BTN_EXTRA"]["id"], d["macros"][1]["id"])

    def test_import_rejects_invalid(self):
        bad = self.tmp / "bad.json"
        bad.write_text(json.dumps({"version": 1, "default_profile": "x", "profiles": [store.new_profile()]}))
        with self.assertRaises(ValueError):
            self.s.import_from(bad)

    def test_slugify_dedupes(self):
        self.assertEqual(store.slugify("My Game!", {"my-game"}), "my-game-2")
        self.assertEqual(store.slugify("***"), "item")

    def test_state_roundtrip(self):
        p = self.tmp / "state.json"
        store.save_state({"active": "game"}, p)
        self.assertEqual(store.load_state(p), {"active": "game"})
        self.assertEqual(store.load_state(self.tmp / "nope.json"), {})


if __name__ == "__main__":
    unittest.main()
