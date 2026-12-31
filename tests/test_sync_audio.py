import json
import re
import tempfile
import unittest
from pathlib import Path

from helpers import make_voice, run, script_text

import check_script as script
import sync_audio


class Listen(unittest.TestCase):
    def test_silence_around_the_voice_is_left_out(self):
        with tempfile.TemporaryDirectory() as folder:
            for name, options in {"普通": {}, "2チャンネル": {"channels": 2, "rate": 44100}, "24ビット": {"width": 3}}.items():
                path = Path(folder) / f"{name}.wav"
                make_voice(path, 0.4, 1.5, 0.7, **options)
                voice = sync_audio.listen(path)
                self.assertAlmostEqual(voice.head, 0.4, delta=0.03, msg=name)
                self.assertAlmostEqual(voice.length, 1.5 + sync_audio.TAIL, delta=0.03, msg=name)


class Command(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.voices = self.root / "声"
        self.voices.mkdir()
        self.table = self.root / "カット表.json"

    def sync(self, voices, text=None, *options):
        (self.root / "台本.md").write_text(text or script_text(), encoding="utf-8")
        for name, sound in voices.items():
            make_voice(self.voices / name, 0.2, sound, 0.3)
        return run("sync_audio.py", self.root / "台本.md", self.voices, "--json", self.table, *options)

    def cuts(self):
        return json.loads(self.table.read_text(encoding="utf-8"))["cuts"]

    def test_names_with_cut_numbers(self):
        done = self.sync({"1-2.wav": 3.0, "1-1.wav": 2.0}, None, "--write-times")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        first, second = self.cuts()
        self.assertAlmostEqual(first["frames"] / 24, 2.0 + 0.6 + sync_audio.TAIL, delta=0.06)
        self.assertAlmostEqual(second["frames"] / 24, 3.0 + 0.6 + sync_audio.TAIL, delta=0.06)
        self.assertEqual(first["end"], second["start"])
        self.assertEqual(second["audio"][0]["file"], "1-2.wav")
        self.assertIn("話す速さ", done.stdout)
        self.assertRegex((self.root / "台本.md").read_text(encoding="utf-8"), r"### 1-2.*0:03")

    def test_suggested_pace_gives_the_measured_length(self):
        done = self.sync({"1-1.wav": 2.0, "1-2.wav": 3.0})
        pace = re.search(r"話す速さ: ([^」]+)", done.stdout).group(1)
        video = script.parse(script_text(extra=f"- 話す速さ: {pace}\n").splitlines(keepends=True))[0]
        guessed = script.measure(video, script.settings(video))
        self.assertAlmostEqual(guessed, sum(c["frames"] for c in self.cuts()) / 24, delta=0.15)

    def test_numbered_files_are_used_in_order(self):
        self.assertEqual(self.sync({"10.wav": 3.0, "9.wav": 2.0}).returncode, 0)
        self.assertEqual([c["audio"][0]["file"] for c in self.cuts()], ["9.wav", "10.wav"])

    def test_one_cut_split_into_sentences(self):
        self.assertEqual(self.sync({"1-1_1.wav": 1.0, "1-1_2.wav": 1.0, "1-2.wav": 2.0}).returncode, 0)
        first = self.cuts()[0]
        self.assertEqual([x["file"] for x in first["audio"]], ["1-1_1.wav", "1-1_2.wav"])
        self.assertAlmostEqual(first["frames"] / 24, 2 * (1.0 + sync_audio.TAIL) + 0.5 + 0.6, delta=0.06)

    def test_minimum_seconds_and_pause_are_kept(self):
        text = script_text().replace("- 3D: 手間B。カップ", "- 秒: 6\n- 間: 1.5\n- 3D: 手間B。カップ")
        self.assertEqual(self.sync({"1-1.wav": 2.0, "1-2.wav": 2.0}, text).returncode, 0)
        self.assertAlmostEqual(self.cuts()[0]["frames"] / 24, 7.5, delta=0.05)

    def test_missing_voice_writes_nothing(self):
        done = self.sync({"1-1.wav": 2.0})
        self.assertEqual(done.returncode, 1)
        self.assertIn("1-2", done.stdout)
        self.assertFalse(self.table.exists())

    def test_voice_starts_after_the_file_does(self):
        make_voice(self.voices / "1-1.wav", 1.0, 2.0, 0.3)
        self.sync({"1-2.wav": 2.0})
        for place in (x for cut in self.cuts() for x in cut["audio"]):
            self.assertGreaterEqual(place["at"], 0)

    def test_unclear_match_exits_two(self):
        self.assertEqual(self.sync({"a.wav": 1.0, "b.wav": 1.0, "c.wav": 1.0}).returncode, 2)


if __name__ == "__main__":
    unittest.main()
