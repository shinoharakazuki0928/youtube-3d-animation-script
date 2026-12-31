import csv
import datetime
import tempfile
import unittest
from pathlib import Path

from helpers import SCRIPTS, run

import analyze_performance as performance

HEAD = "題名,形式,公開日,長さ,7日の再生数,今の再生数,見た日,クリック率,30秒維持率,平均再生率,冒頭の型,動画ID"
ROWS = [
    "深海のカップ,本編,2026-05-01,7:00,12000,20000,2026-07-01,5.2%,60%,41%,起きた瞬間,aaaaaaaaaaa",
    "雲の重さ,本編,2026-05-20,6:40,9000,12000,2026-07-01,5.0%,58%,40%,起きた瞬間,bbbbbbbbbbb",
    "切手の味,本編,2026-06-10,6:00,5000,8000,2026-07-01,5.1%,35%,33%,説明から,ccccccccccc",
    "月の砂,本編,2026-07-02,7:30,15000,26000,2026-08-10,6.0%,61%,44%,起きた瞬間,ddddddddddd",
    "鉄橋の夏,本編,2026-08-01,8:00,4000,5000,2026-08-20,4.9%,36%,34%,説明から,eeeeeeeeeee",
]


class Reading(unittest.TestCase):
    def test_numbers(self):
        self.assertEqual(performance.number("1.2万回"), 12000)
        self.assertEqual(performance.number("1,234"), 1234)
        self.assertIsNone(performance.number(""))

    def test_percent_saved_as_a_ratio(self):
        self.assertAlmostEqual(performance.percent("0.05", "クリック率"), 5)
        self.assertAlmostEqual(performance.percent("5.4%", "クリック率"), 5.4)
        self.assertAlmostEqual(performance.percent("0.62", "30秒維持率"), 62)
        self.assertAlmostEqual(performance.percent("120%", "平均再生率"), 120)

    def test_dates(self):
        for text in ("2026-05-01", "2026/5/1", "2026年5月1日", "May 1, 2026"):
            self.assertEqual(performance.date(text), datetime.date(2026, 5, 1), text)


class Command(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.table = self.root / "動画実績.csv"
        self.table.write_text("\n".join([HEAD, *ROWS]) + "\n", encoding="utf-8")

    def rows(self):
        with self.table.open(encoding="utf-8-sig", newline="") as handle:
            return list(csv.DictReader(handle))

    def test_repeated_weak_point_is_suggested(self):
        done = run("analyze_performance.py", self.table)
        self.assertEqual(done.returncode, 0, done.stderr)
        advice = done.stdout.split("## 次の1本で変える候補")[1]
        self.assertIn("本編の30秒維持率", advice)
        self.assertLessEqual(advice.count("\n- "), 2)
        self.assertIn("仮説", advice)

    def test_what_the_numbers_cannot_tell_is_said(self):
        rows = list(ROWS)
        rows[0] = rows[0].replace(",20000,", ",90000,")
        rows.append("短い動画,ショート,2026-08-10,0:40,30000,31000,2026-08-20,,,80%,起きた瞬間,fffffffffff")
        self.table.write_text("\n".join([HEAD, *rows]) + "\n", encoding="utf-8")
        text = run("analyze_performance.py", self.table).stdout
        self.assertIn("あとから伸びた動画: 深海のカップ", text)
        self.assertRegex(text, r"短い動画 .*比べる相手が足りない")

    def test_overlapping_types_are_reported(self):
        head = HEAD + ",題名とサムネイルの型"
        rows = [x + ("," + ("疑問を解決" if "説明から" in x else "結果を目撃")) for x in ROWS]
        self.table.write_text("\n".join([head, *rows]) + "\n", encoding="utf-8")
        self.assertIn("同じ2本。どちらが効いたかは分けられない", run("analyze_performance.py", self.table).stdout)

    def test_excel_encoding(self):
        self.table.write_bytes("\r\n".join([HEAD, *ROWS]).encode("cp932"))
        self.assertIn("深海のカップ", run("analyze_performance.py", self.table).stdout)

    def test_empty_template(self):
        done = run("analyze_performance.py", SCRIPTS.parent / "assets" / "performance-template.csv")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("まだ1本も", done.stdout)

    def test_titles_without_numbers(self):
        self.table.write_text(f"{HEAD}\n題名だけの動画,本編,,6:30,,,,,,,,\n", encoding="utf-8")
        done = run("analyze_performance.py", self.table)
        self.assertIn("比べられない", done.stdout)
        self.assertNotIn("次の1本で変える候補", done.stdout)

    def test_studio_export_updates_without_erasing(self):
        export = self.root / "表データ.csv"
        export.write_text("コンテンツ,動画のタイトル,動画公開時刻,長さ,視聴回数,インプレッションのクリック率 (%)\n合計,,,,99,4\n"
                          "aaaaaaaaaaa,改題したカップ,2026/05/01,420,35000,5.5\nzzzzzzzzzzz,表にない動画,2025/01/01,40,10,1\n", encoding="utf-8")
        done = run("analyze_performance.py", self.table, "--studio", export)
        self.assertEqual(done.returncode, 0, done.stderr)
        first = self.rows()[0]
        self.assertEqual((first["今の再生数"], first["クリック率"]), ("35000", "5.5"))
        self.assertEqual((first["題名"], first["7日の再生数"], first["30秒維持率"]), ("深海のカップ", "12000", "60%"))
        self.assertEqual(len(self.rows()), 5)
        self.assertIn("表にない動画", done.stdout)
        run("analyze_performance.py", self.table, "--studio", export, "--add")
        self.assertEqual((len(self.rows()), self.rows()[-1]["形式"]), (6, "ショート"))
        self.assertEqual([x.name for x in self.root.iterdir() if x.name.endswith(".tmp")], [])

    def test_unknown_columns_exit_two(self):
        self.table.write_text("a,b\n1,2\n", encoding="utf-8")
        self.assertEqual(run("analyze_performance.py", self.table).returncode, 2)


if __name__ == "__main__":
    unittest.main()
