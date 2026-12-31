import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from helpers import run

import outlier
from outlier import Item


def shown(items, top=5):
    with contextlib.redirect_stdout(io.StringIO()) as out:
        rows = outlier.channel_report("テスト", items, top)
    return rows, out.getvalue()


class Reading(unittest.TestCase):
    def test_ages(self):
        import datetime
        today = datetime.date(2026, 12, 31)
        self.assertEqual(outlier.age_days("3 日前"), 3)
        self.assertEqual(outlier.age_days("2 か月前"), 60)
        self.assertEqual(outlier.age_days("1 year ago"), 365)
        self.assertEqual(outlier.age_days("2026-12-01", today), 30)
        self.assertIsNone(outlier.age_days("不明"))

    def test_page_with_lengths_is_split_into_kinds(self):
        page = "\n".join(["8:20", "長い動画", "1.2万 回視聴", "3 か月前", "0:44", "短い動画", "5,000 回視聴", "2 日前"])
        self.assertEqual([(x.title, x.views, x.age, x.kind) for x in outlier.from_page(page)],
                         [("長い動画", 12000, 90, "本編"), ("短い動画", 5000, 2, "ショート")])


class Counting(unittest.TestCase):
    def test_fresh_videos_stay_out_of_the_patterns(self):
        items = [Item(f"動画{i}", 1000, 100) for i in range(8)] + [Item("もし落ちたら", 90000, 3)]
        rows, text = shown(items)
        self.assertEqual(len(rows), 8)
        self.assertIn("公開2週間以内", text)

    def test_zero_median_does_not_stop(self):
        rows, text = shown([Item(f"動画{i}", 0, 100) for i in range(9)] + [Item("一つだけ", 500, 100)])
        self.assertEqual(rows, [])
        self.assertIn("倍率を出せない", text)

    def test_same_video_is_counted_once_by_id(self):
        same = [Item("同じ題名", 100, 50, key="a"), Item("題名を変えた", 120, 50, key="a"), Item("同じ題名", 100, 50, key="b")]
        self.assertEqual(len(outlier.unique(same)), 2)
        self.assertEqual(len(outlier.unique([Item("シリーズ", 100, 50), Item("シリーズ", 300, 80)])), 2)

    def test_compared_with_videos_of_the_same_age(self):
        old = [Item(f"古い{i}", 10000, 1000) for i in range(8)]
        new = [Item(f"新しい{i}", 1000, 60) for i in range(8)]
        self.assertAlmostEqual(outlier.nearby_ratio(Item("新しい当たり", 5000, 60), old + new), 5.0)
        self.assertIsNone(outlier.nearby_ratio(Item("日付なし", 5000), old + new))

    def test_unknown_dates_are_reported(self):
        _, text = shown([Item(f"日付あり{i}", 1000, 100) for i in range(8)] + [Item(f"日付なし{i}", 9000) for i in range(3)])
        self.assertIn("公開日が分からない3本", text)


class Command(unittest.TestCase):
    def test_table_keeps_long_and_short_apart(self):
        rows = ["title,views,duration,published,url"]
        rows += [f"長い{i},{1000 + i},600,2026-01-01,https://www.youtube.com/watch?v=aaaaaaaaa{i:02d}" for i in range(6)]
        rows += [f"短い{i},{90000 + i},40,2026-01-01,https://www.youtube.com/shorts/bbbbbbbbb{i:02d}" for i in range(6)]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "一覧.csv"
            path.write_text("\n".join(rows), encoding="utf-8")
            done = run("outlier.py", path)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("一覧（本編）", done.stdout)
        self.assertIn("一覧（ショート）", done.stdout)
        self.assertNotIn("80.0倍", done.stdout)


if __name__ == "__main__":
    unittest.main()
