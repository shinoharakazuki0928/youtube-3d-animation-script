import json
import tempfile
import unittest
from pathlib import Path

from helpers import run, script_text

import check_script as script


def checked(text):
    """台本の文を調べて (直す, 見直す, 動画, 設定) を返す。"""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "台本.md"
        rows = text.splitlines(keepends=True)
        video = script.parse(rows)[0]
        config = script.settings(video)
        total = script.measure(video, config)
        must, maybe = script.inspect(video, config, total, script.listed_sources(path, rows))
    return must, maybe, video, config


class Sounds(unittest.TestCase):
    def test_numerals_count_as_read(self):
        for text, expected in {
            "1,200km": 11,  # せんにひゃくキロメートル
            "10": 2, "100": 2, "3000": 4, "0": 2,
            "4.7": 6,  # よんてんなな
            "１２": 3,  # じゅうに（全角）
            "10000": 4,  # いちまん
        }.items():
            self.assertEqual(script.sounds(text), expected, text)

    def test_words_count_as_letters(self):
        self.assertEqual(script.sounds("氷は、浮きます。"), 6)


class Length(unittest.TestCase):
    def seconds(self, first, extra=""):
        return checked(script_text(first, extra))[2].cuts[0].seconds

    def test_default_formula(self):
        self.assertAlmostEqual(self.seconds("水が、沸く。氷になる。"), 1.3 + 0.13 * 8 + 1.0 + 0.4)

    def test_two_numbers_keep_the_older_formula(self):
        self.assertAlmostEqual(self.seconds("水が、沸く。氷になる。", "- 話す速さ: 1.3秒＋0.163秒/字\n"), 1.3 + 0.163 * 8)

    def test_four_numbers_from_a_measured_voice(self):
        self.assertAlmostEqual(self.seconds("水が、沸く。氷になる。", "- 話す速さ: 1.2秒＋0.12秒/字＋文末0.9秒＋読点0.3秒\n"), 1.2 + 0.12 * 8 + 0.9 + 0.3)

    def test_reading_of_a_number_changes_the_length(self):
        text = script_text("深さは4.7km。").replace("- 3D: 手間B。カップ", "- 読み: 4.7km=よんてんななキロ\n- 3D: 手間B。カップ")
        self.assertAlmostEqual(checked(text)[2].cuts[0].seconds, 1.3 + 0.13 * (3 + 8))


class Certainty(unittest.TestCase):
    def test_pending_blocks_a_public_script(self):
        must, _, _, _ = checked(script_text("なぜか、半分に縮みます（要確認）。"))
        self.assertTrue(any("要確認" in x and "1-1" in x for x in must))

    def test_pending_is_only_a_note_in_a_draft(self):
        must, maybe, _, _ = checked(script_text("なぜか、半分に縮みます（要確認）。", "- 状態: 下書き\n"))
        self.assertEqual(must, [])
        self.assertTrue(any("要確認" in x for x in maybe))

    def test_pending_or_empty_source_blocks_its_cuts(self):
        for proof in ("要確認", ""):
            must, _, _, _ = checked(script_text(proof=proof))
            self.assertTrue(any("要確認" in x and "1-1" in x and "1-2" not in x for x in must), proof)

    def test_mark_is_neither_read_nor_counted(self):
        plain, marked = (checked(script_text(x, "- 状態: 下書き\n"))[2].cuts[0] for x in ("半分に縮みます。", "半分に縮みます（要確認）。"))
        self.assertAlmostEqual(plain.seconds, marked.seconds)
        self.assertNotIn("要確認", "".join(script.voice_lines(marked)))

    def test_assumption_must_be_said(self):
        _, maybe, _, _ = checked(script_text(kind="仮定"))
        self.assertTrue(any("仮定" in x and "1-2" in x for x in maybe))
        said = script_text(kind="仮定").replace("でも、空気が抜けただけです。", "でも、もし水がなければ縮みません。")
        self.assertFalse(any("仮定" in x for x in checked(said)[1]))
        calculated = script_text(proof="計算: 密度は一様と仮定", kind="計算")  # 種類が「仮定」の物だけを見る
        self.assertFalse(any("仮定" in x for x in checked(calculated)[1]))

    def test_missing_source_number(self):
        must, _, _, _ = checked(script_text().replace("- 出典: S1", "- 出典: S9"))
        self.assertTrue(any("S9" in x for x in must))


class Shape(unittest.TestCase):
    def test_peak_is_judged_by_the_chosen_shape(self):
        self.assertTrue(any("比較型の目安" in x for x in checked(script_text(extra="- 構成: 比較\n"))[1]))
        self.assertFalse(any("の目安は" in x and "見せ場" in x for x in checked(script_text())[1]))
        halfway = script_text("なぜ、カップは半分に縮んだのでしょうか。", "- 構成: 科学実験型\n")  # 見せ場が55%の所に来る長さ
        self.assertFalse(any("科学実験型の目安" in x for x in checked(halfway)[1]))

    def test_first_cut_needs_a_change(self):
        still = script_text().replace("普通のカップ→親指ほどに縮む", "普通のカップ")
        self.assertTrue(any("最初のカット" in x and "変化" in x for x in checked(still)[1]))


class Frames(unittest.TestCase):
    def test_ranges_touch_without_gaps(self):
        _, _, video, config = checked(script_text())
        table = script.cut_table(video, config, sum(c.seconds for c in video.cuts), 24)
        first, second = table["cuts"]
        self.assertEqual(first["start"], 0)
        self.assertEqual(first["end"], second["start"])
        self.assertEqual(second["end"], table["frames"])
        for cut in table["cuts"]:
            self.assertEqual(cut["frames"], cut["end"] - cut["start"])
            self.assertEqual((cut["blender_start"], cut["blender_end"]), (cut["start"] + 1, cut["end"]))


class Command(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)

    def write(self, text):
        path = self.root / "台本.md"
        path.write_text(text, encoding="utf-8")
        return path

    def test_good_script_exits_zero_and_writes_everything(self):
        path = self.write(script_text().replace("## 1. なぜ", "## 通しで読む\n\n## 1. なぜ"))
        done = run("check_script.py", path, "--write-times", "--json", self.root / "表.json", "--voice", self.root / "読み上げ")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(len(json.loads((self.root / "表.json").read_text(encoding="utf-8"))["cuts"]), 2)
        self.assertEqual(sorted(x.name for x in (self.root / "読み上げ").iterdir()), ["1-1.txt", "1-2.txt"])
        text = path.read_text(encoding="utf-8")
        self.assertRegex(text, r"### 1-1.*0:00")
        self.assertIn("空気が抜けただけです", text.split("## 1. なぜ")[0])

    def test_problem_exits_one_and_writes_nothing(self):
        path = self.write(script_text("半分に縮みます（要確認）。"))
        done = run("check_script.py", path, "--json", self.root / "表.json", "--voice", self.root / "声.txt")
        self.assertEqual(done.returncode, 1)
        self.assertEqual([x.name for x in self.root.iterdir()], ["台本.md"])

    def test_unreadable_exits_two(self):
        self.assertEqual(run("check_script.py", self.root / "ない.md").returncode, 2)
        self.assertEqual(run("check_script.py", self.write("ただの文章です。"), "--json", self.root / "表.json").returncode, 2)

    def test_plain_text_is_only_timed(self):
        done = run("check_script.py", self.write("こんにちは。今回は氷の話をします。\n氷は浮きます。\n"))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("氷は浮きます", done.stdout)


if __name__ == "__main__":
    unittest.main()
