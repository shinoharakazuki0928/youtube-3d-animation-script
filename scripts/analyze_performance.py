#!/usr/bin/env python3
"""自分の動画の数字（動画実績.csv）を、似た動画どうしで比べる。Python 3.9以降だけで動く。

  python3 analyze_performance.py 動画実績.csv
  python3 analyze_performance.py 動画実績.csv --studio 表データ.csv   YouTube Studioの書き出しから数字を写し、続けて比べる

列の意味は references/analytics.md を参照。空欄があってもよく、埋まっている列だけで比べる。
比べる相手は、形式（本編かショートか）が同じで、長さと主な流入元が近い動画。再生数は公開から7日間の数で比べ、
それがない動画は、公開してからの日数が近い動画とだけ比べる。
"""
import argparse
import csv
import datetime
import io
import os
import re
import statistics
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
from outlier import cell, kind_of, short, to_seconds  # noqa: E402  同じフォルダの道具

ENOUGH = 3  # 「普段」を決めるのに要る、比べる相手の最低の本数
WEEK, NOW = "7日の再生数", "今の再生数"
LOOK = {  # 普段より低かったときに、まず疑う所
    "クリック率": "題名とサムネイル",
    "視聴を選んだ割合": "最初の1秒の絵",
    "30秒維持率": "題名と冒頭のずれ、最初の30秒",
    "平均再生率": "章のつなぎ、答えを出し切ったあと",
}
KINDS_OF = {"構成の型": "平均再生率", "冒頭の型": "30秒維持率", "題名とサムネイルの型": "クリック率"}  # 型 → いちばん直接に動く数字
ALIASES = {"CTR": "クリック率", "7日後の再生数": WEEK, "再生数": NOW, "サムネイルの型": "題名とサムネイルの型", "流入元": "主な流入元",
           "30秒で残った割合": "30秒維持率", "タイトル": "題名", "型": "構成の型"}
STUDIO = [  # YouTube Studioの書き出しの見出しに含まれる言葉。表示する言語や時期で変わるので、ゆるく当てる
    ("動画ID", r"^(?:コンテンツ|動画|content|video)$"),
    ("題名", r"タイトル|\btitle\b"),
    ("公開日", r"公開|publish"),
    ("長さ", r"^(?:動画の)?長さ|^(?:video )?duration$"),
    (NOW, r"^(?:視聴回数|再生回数|views)$"),
    ("クリック率", r"クリック率|click-through"),
    ("平均再生率", r"平均(?:再生|視聴)率|average percentage viewed"),
    ("視聴を選んだ割合", r"視聴を(?:選んだ|選択|継続)|stayed to watch|viewed \(vs"),
]
RENEWED = (NOW, "クリック率", "平均再生率", "視聴を選んだ割合")  # 書き出しのたびに新しい値へ替える列。ほかは空欄だけを埋める
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
WIDE = str.maketrans("０１２３４５６７８９．，％", "0123456789.,%")


@dataclass
class Video:
    title: str
    kind: str
    published: Optional[datetime.date]
    seconds: Optional[int]
    days: Optional[int]  # 公開から「見た日」までの日数
    source: str
    hours: Optional[float]
    dropped: str  # 離脱が大きかった場面
    changed: str  # 前の動画から変えた所
    values: dict  # 数字の列 → 値
    types: dict  # 型の列 → 型の名前


def number(text):
    """「1,234」「1.2万」「5.4%」「12時間」の数を取り出す。"""
    match = re.search(r"(\d[\d,]*(?:\.\d+)?)\s*([千万億])?", (text or "").translate(WIDE))
    return float(match.group(1).replace(",", "")) * {"千": 1e3, "万": 1e4, "億": 1e8}.get(match.group(2), 1) if match else None


def percent(text, column):
    """割合の列。表計算ソフトが「5%」を 0.05 と保存した物も、5 として読む。"""
    value = number(text)
    as_ratio = value is not None and "%" not in text.translate(WIDE) and 0 < value <= (0.3 if column == "クリック率" else 1.5)
    return value * 100 if as_ratio else value


def date(text):
    """「2026-05-01」「2026/5/1」「2026年5月1日」「May 1, 2026」を日付にする。"""
    text = (text or "").translate(WIDE)
    match = re.search(r"(\d{4})\D{1,2}(\d{1,2})\D{1,2}(\d{1,2})", text)
    parts = tuple(map(int, match.groups())) if match else None
    named = re.search(r"([A-Za-z]{3})[a-z]*\.? (\d{1,2}), (\d{4})", text)
    if named and named.group(1).lower() in MONTHS:
        parts = int(named.group(3)), MONTHS.index(named.group(1).lower()) + 1, int(named.group(2))
    try:
        return datetime.date(*parts) if parts else None
    except ValueError:
        return None


def read_table(path):
    """CSVかTSVを (見出し, 行) にする。Excelが作る文字コードも読む。"""
    try:
        data = path.read_bytes()
    except OSError as error:
        stop(f"{path} を読めない: {error}")
    for encoding in ("utf-8-sig", "cp932"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        stop(f"{path} の文字を読めない。UTF-8のCSVで保存し直す")
    first = text.splitlines()[0] if text.strip() else ""
    reader = csv.DictReader(io.StringIO(text, newline=""), delimiter="\t" if "\t" in first else ",")
    names = [(x or "").strip() for x in reader.fieldnames or []]
    reader.fieldnames = names
    rows = [{k: (v or "").strip() for k, v in row.items() if k and not isinstance(v, list)} for row in reader]
    return names, [row for row in rows if any(row.values())]


def stop(message):
    print(message, file=sys.stderr)
    sys.exit(2)


def to_video(row):
    row = {**{ALIASES.get(k, k): v for k, v in row.items() if v}, **{k: v for k, v in row.items() if v and k not in ALIASES}}
    seconds = to_seconds(row.get("長さ"))
    said = row.get("形式", "")
    kind = "ショート" if re.search(r"ショート|short", said, re.I) else "本編" if said or seconds is None else kind_of(seconds)
    published, seen = date(row.get("公開日")), date(row.get("見た日"))
    values = {x: number(row.get(x)) for x in (WEEK, NOW)}
    values.update({x: percent(row.get(x, ""), x) for x in LOOK})
    return Video(
        title=row.get("題名") or row.get("題材") or "（題名なし）", kind=kind, published=published, seconds=seconds,
        days=max(0, (seen - published).days) if seen and published else None,
        source=row.get("主な流入元", ""), hours=number(row.get("制作時間")),
        dropped=row.get("離脱が大きかった場面", ""), changed=row.get("変えた所", ""),
        values={k: v for k, v in values.items() if v is not None},
        types={k: row[k] for k in KINDS_OF if row.get(k)},
    )


def peers(video, videos, metric):
    """比べる相手。流入元と長さが近い → 長さが近い → 形式が同じ、の順に、3本そろう所まで条件をゆるめる。"""
    same = [x for x in videos if x is not video and x.kind == video.kind and metric in x.values]
    if metric == NOW:
        same = [x for x in same if video.days and x.days and video.days / 2 <= x.days <= video.days * 2]
    near = [x for x in same if video.seconds and x.seconds and video.seconds / 2 <= x.seconds <= video.seconds * 2]
    close = [x for x in near if video.source and x.source == video.source]
    return next((group for group in (close, near, same) if len(group) >= ENOUGH), [])


def ratio(video, videos, metric):
    """似た動画の中央値の何倍か。比べる相手が足りなければ None。"""
    group = peers(video, videos, metric) if metric in video.values else []
    usual = statistics.median(x.values[metric] for x in group) if group else 0
    return video.values[metric] / usual if usual else None


def reach(video, videos):
    """再生数の倍率と、使った列。7日間の数がなければ、今の再生数を日数の近い動画と比べる。"""
    column = WEEK if WEEK in video.values else NOW if NOW in video.values else ""
    return (ratio(video, videos, column) if column else None), column


def weakest(video, videos):
    """普段の9割を切った割合のうち、いちばん低い列。"""
    low = [(r, x) for x, r in ((x, ratio(video, videos, x)) for x in LOOK) if r and r < 0.9]
    return min(low)[1] if low else ""


def shown(video, videos, metric):
    if metric not in video.values:
        return "—"
    value, times = video.values[metric], ratio(video, videos, metric)
    text = short(value) if metric in (WEEK, NOW) else f"{value:.1f}%" if value < 10 else f"{value:.0f}%"
    return text + (f"（{times:.1f}倍）" if times else "")


def table(head, rows):
    print("| " + " | ".join(head) + " |\n|" + "---|" * len(head))
    for row in rows:
        print("| " + " | ".join(row) + " |")
    print()


def kind_report(kind, videos, last):
    """1つの形式（本編かショート）を表示し、次に変える候補を (列, 本数, 見た本数) で返す。"""
    group = sorted((x for x in videos if x.kind == kind), key=lambda x: x.published or datetime.date.min, reverse=True)
    metrics = [x for x in (WEEK, NOW, *LOOK) if any(x in v.values for v in group)]
    print(f"## {kind}（{len(group)}本）\n")
    if not metrics:
        print("この形式の数字は、まだ1つも入っていない\n")
        return []
    counts = {x: sum(x in v.values for v in group) for x in metrics}
    print("中央の値: " + " / ".join(
        f"{x} {short(m) if x in (WEEK, NOW) else f'{m:.1f}%'}（{counts[x]}本）"
        for x, m in ((x, statistics.median(v.values[x] for v in group if x in v.values)) for x in metrics)) + "\n")
    rows, remarks, later = [], [], []
    for video in group[:last]:
        weak = weakest(video, videos)
        times = reach(video, videos)[0]
        judged = times or any(ratio(video, videos, x) for x in LOOK)
        note = (f"{weak} → {LOOK[weak]}" if weak else "再生数だけ低い → 題材か、似た動画との違い" if times and times < 0.5
                else "目立つ所はない" if judged else "比べる相手が足りない")
        remark = " / ".join(f"{label} {x}" for label, x in (("離脱", video.dropped), ("変えた所", video.changed)) if x)
        if remark:
            remarks.append(f"- {cell(video.title, 30)}: {remark}")
        if WEEK in video.values and video.values.get(NOW, 0) >= video.values[WEEK] * 5:
            later.append(f"{cell(video.title, 30)}（7日で{short(video.values[WEEK])}回、いまは{short(video.values[NOW])}回"
                         + (f"。主な流入元は{video.source}" if video.source else "") + "）")
        rows.append([str(video.published or "—"), cell(video.title, 30), *(shown(video, videos, x) for x in metrics), note])
    table(["公開日", "題名", *metrics, "いちばん弱い所 → 疑う所"], rows)
    if later:
        print(f"あとから伸びた動画: {'、'.join(later)}。最初の7日の数とは分けて見る\n")
    if remarks:
        print("離脱が大きかった場面と、変えた所:\n" + "\n".join(remarks) + "\n")

    sets = {}
    for column, metric in KINDS_OF.items():
        if kind == "ショート" and column == "冒頭の型":
            metric = "視聴を選んだ割合"  # ショートは30秒より前に決まる
        named = defaultdict(list)
        for video in group:
            if column in video.types:
                named[video.types[column]].append(video)
        if len(named) >= 2 and any(len(x) >= 2 for x in named.values()):
            rows = []
            for name, members in sorted(named.items(), key=lambda x: -len(x[1])):
                hits = [r for r in (reach(x, videos)[0] for x in members) if r]
                direct = [x.values[metric] for x in members if metric in x.values]
                sets[f"「{name}」（{column}）"] = {id(x) for x in members}
                rows.append([cell(name, 24), f"{len(members)}" + ("（参考）" if len(members) < ENOUGH else ""),
                             f"{statistics.median(direct):.1f}%" if direct else "—", f"{statistics.median(hits):.1f}倍" if hits else "—"])
            table([column, "本数", f"{metric}（中央）", "再生数の倍率（中央）"], rows)
        latest = [v.types.get(column) for v in group[:3]]
        if len(latest) == 3 and latest[0] and len(set(latest)) == 1:
            print(f"直近3本の{column}が、どれも「{latest[0]}」。次は変える\n")

    for (one, first), (other, second) in combinations(sets.items(), 2):
        if first == second and len(first) >= 2:
            print(f"{one}と{other}は、同じ{len(first)}本。どちらが効いたかは分けられない\n")
    pace = [v.hours / (v.seconds / 60) for v in group if v.hours and v.seconds]
    if len(pace) >= 2 and kind == "本編":
        print(f"制作時間は、動画1分あたり中央{statistics.median(pace):.1f}時間\n")
    timed = [(v.values[WEEK] / v.hours, v.title) for v in group if WEEK in v.values and v.hours]
    if len(timed) >= 2:
        best, worst = max(timed), min(timed)
        print(f"制作1時間あたりの7日の再生数: 中央 {short(statistics.median(x for x, _ in timed))}回、"
              f"最高 {short(best[0])}回（{cell(best[1], 24)}）、最低 {short(worst[0])}回（{cell(worst[1], 24)}）\n")
    recent = group[:5]
    found = Counter(x for x in (weakest(v, videos) for v in recent) if x)
    return [(kind, column, amount, len(recent)) for column, amount in found.most_common(2) if amount >= 2]  # 1本だけの落ち込みは数えない


def report(videos, last):
    print(f"# 自分の動画の数字（{len(videos)}本）\n")
    if not any(x.values for x in videos):
        print("数字がまだ1つも入っていないので、比べられない。\n"
              "公開日、公開から7日間の再生数、クリック率、30秒維持率、平均再生率の順に埋めると、早く比べられる（列の意味は references/analytics.md）")
        return
    changes = [x for kind in ("本編", "ショート") if any(v.kind == kind for v in videos) for x in kind_report(kind, videos, last)]
    print("## 次の1本で変える候補（多くて2つ）\n")
    changes.sort(key=lambda x: -x[2] / x[3])
    for kind, column, amount, looked in changes[:2]:
        print(f"- {kind}の{column}: 直近{looked}本のうち{amount}本で、普段の9割を切り、いちばん弱かった。疑う所は、{LOOK[column]}")
    if not changes:
        print("- 2本以上で続いている弱い所はない（似た動画が3本そろわない列は、判定していない）")
    small = [k for k in ("本編", "ショート") if 0 < sum(v.kind == k for v in videos) < 10]
    if small:
        print(f"\n{'と'.join(small)}は10本に足りない。1本で数字が大きく動くので、ここに出た違いは決まりではなく、次に試す仮説として使う。")
    print("倍率は、長さと主な流入元が近い動画の、中央の値と比べた物。動画ごとに比べる相手が違うので、再生数の順番と合わないことがある。"
          "題材と公開時期の差も混ざっている。")


def studio_rows(path):
    """YouTube Studioの書き出しを、動画実績.csv の列に直す。合計の行は外す。"""
    names, rows = read_table(path)
    columns = {target: next((x for x in names if re.search(pattern, x, re.I)), "") for target, pattern in STUDIO}
    if not columns["題名"]:
        stop(f"{path} に、題名の列が見つからない。見出し: {'、'.join(names)}")
    unused = [x for x in names if x not in columns.values()]
    print(f"{path.name}: 使った列 {'、'.join(f'{v}→{k}' for k, v in columns.items() if v)}" + (f" / 使わなかった列 {'、'.join(unused)}" if unused else ""))
    found = [{k: row.get(v, "") for k, v in columns.items() if v} for row in rows]
    return [x for x in found if x["題名"] and not re.fullmatch(r"合計|total", x.get("動画ID", "") or x["題名"], re.I)]


def bring_in(path, names, rows, studio, add):
    """書き出しの数字を、同じ動画（動画ID、なければ題名）の行へ写して保存する。"""
    known = {}
    for row in rows:
        for key in (row.get("動画ID"), row.get("題名")):
            if key:
                known.setdefault(key, row)
    today, changed, left = datetime.date.today().isoformat(), 0, []
    for fresh in studio_rows(studio):
        row = known.get(fresh.get("動画ID") or "") or known.get(fresh["題名"])
        published = date(fresh.get("公開日"))
        fresh["公開日"] = published.isoformat() if published else ""
        if row is None:
            left.append(fresh["題名"])
            if not add:
                continue
            seconds = to_seconds(fresh.get("長さ"))
            row = {"形式": kind_of(seconds) if seconds else ""}
            rows.append(row)
        for column, value in fresh.items():
            if value and (column in RENEWED or not row.get(column)):
                row[column] = value
        row["見た日"] = today
        changed += 1
    names += [x for x in ("題名", "形式", "公開日", "長さ", *RENEWED, "見た日", "動画ID") if x not in names and any(r.get(x) for r in rows)]
    if changed:
        draft = path.with_name(path.name + ".tmp")
        with draft.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, names, restval="", extrasaction="ignore", lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        os.replace(draft, path)
    print(f"{path.name}: {changed}本の数字を新しくした" + (f"（うち{len(left)}本は新しく足した）" if add and left else ""))
    if left and not add:
        print(f"{path.name} にない動画が{len(left)}本ある（{'、'.join(cell(x, 20) for x in left[:3])}{' など' if len(left) > 3 else ''}）。足すなら --add を付ける")
    print()


def main():
    parser = argparse.ArgumentParser(description="自分の動画の数字を、似た動画どうしで比べる")
    parser.add_argument("table", type=Path, help="動画実績.csv")
    parser.add_argument("--studio", type=Path, metavar="CSV", help="YouTube Studioの詳細モードで書き出した表から、数字を写す")
    parser.add_argument("--add", action="store_true", help="--studio のとき、動画実績.csv にない動画も足す")
    parser.add_argument("--last", type=int, default=8, help="1本ずつ表示する本数（新しい順。既定 8）")
    args = parser.parse_args()

    names, rows = read_table(args.table)
    if "題名" not in {ALIASES.get(x, x) for x in names} and "題材" not in names:
        stop(f"{args.table} に「題名」の列がない。assets/performance-template.csv の見出しを使う")
    if args.studio:
        bring_in(args.table, names, rows, args.studio, args.add)
    if not rows:
        print("まだ1本も書かれていない")
        return 0
    report([to_video(x) for x in rows], args.last)
    return 0


if __name__ == "__main__":
    sys.exit(main())
