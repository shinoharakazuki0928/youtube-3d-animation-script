#!/usr/bin/env python3
"""チャンネルの動画一覧から「普段の何倍見られたか」を計算する。Python 3.9以降だけで動く。

  python3 outlier.py チャンネルA.txt チャンネルB.txt

1ファイル＝1チャンネル。次のどちらでも読める。
  - YouTubeのチャンネルページ（動画／ショート）の文字をそのまま貼り付けたもの
  - 1行目が見出しの CSV / TSV（title, views。あれば channel, age）
動画とショートは見られ方が違うので、ファイルを分ける。
"""
import argparse
import csv
import io
import re
import statistics
import sys
from collections import defaultdict
from pathlib import Path

UNITS = {"千": 1e3, "万": 1e4, "億": 1e8, "K": 1e3, "M": 1e6, "B": 1e9}
VIEWS = re.compile(r"([\d][\d,.]*)\s*(千|万|億|[KMB])?\s*(?:回視聴|回再生|views?\b)", re.I)
AGE = re.compile(
    r"(\d+)\s*(分|時間|日|週間|週|か月|ヶ月|カ月|ヵ月|年|minutes?|hours?|days?|weeks?|months?|years?)\s*(?:前|ago)", re.I
)
NOISE = re.compile(
    r"^(?:\d+:\d\d(?::\d\d)?|[\d,.]+[千万億KMB]?|•|・|新着|ライブ|LIVE|ショート|再生中|字幕|4K|メンバー限定|プレミア公開.*|"
    r"新しい順|人気の動画|古い順|\d+ ?(?:時間|分|秒)(?: ?\d+ ?(?:分|秒))*)$", re.I
)
DAYS = {"分": 0, "時間": 0, "日": 1, "週": 7, "か月": 30, "年": 365}
FRESH_DAYS = 14

TAGS = re.compile(r"【[^】]*】|\[[^\]]*\]|[（(][^）)]*[）)]|[#＃]\S+")
ASKING = re.compile(r"[?？]|なぜ|どうして|どうなる|どうする|どうやって|方法|理由$|\b(?:why|how|what|who|where|which)\b", re.I)
STATED = re.compile(r"(?:[ただるくすぬぶむ]|ない|せん|(?<![よろ])う|(?<![\d０-９一二三四五六七八九])つ)$")


def states_fact(title):
    """「〜でした」「〜ない」のように、問いにせず文として言い切る題名か。日本語だけを見る。"""
    body = re.sub(r"[\s。！!….・|｜/]+$", "", TAGS.sub("", title).strip())
    return bool(STATED.search(body)) and not ASKING.search(body)


# 題名の型。1本が複数の型に入ることもある
PATTERNS = [
    ("事実を言い切る", states_fact),
    ("矛盾（〜なのに）", r"のに|はずが|はずの|逆に"),
    ("常識の否定（実は・ではない）", r"実は|ではありません|ではない|じゃない|嘘|ウソ|間違い|本当は"),
    ("もしも・その場にいたら", r"たら|れば|どうなる|どうする|どこへ|助かる|どうやって(?![^。?？]*(?:のか|たの))|what (?:if|happens)"),
    ("仕組みを聞く（どうやって〜のか）", r"どうやって[^。?？]*(?:のか|たの)|どのように|仕組み|しくみ|\bhow (?:does|do|did)\b"),
    ("方法・やってみた", r"する方法|してみた|やってみ|作ってみ|結果|\bhow to\b"),
    ("理由を聞く（なぜ）", r"なぜ|どうして|理由(?=[\s。！!…#＃【]|$)|\bwhy\b"),
    ("記録・最上級", r"最も|最強|最大|最小|最悪|最古|世界一|史上|唯一|\b\w+est\b"),
    ("発見・人物", r"発見|発明|男|女性|天才|ノーベル|生まれ"),
    ("あおり（ヤバい・衝撃）", r"ヤバ|やば|衝撃|激震|閲覧注意|悲報|恐怖"),
    ("解説と書いてある", r"解説|explained"),
]


def to_number(text, unit=""):
    try:
        return float(text.replace(",", "").rstrip(".")) * UNITS.get((unit or "").upper(), 1)
    except ValueError:
        return None


def age_days(text):
    match = AGE.search(text or "")
    if not match:
        return None
    amount, unit = int(match.group(1)), match.group(2).lower()
    for key, size in (("minute", 0), ("hour", 0), ("day", 1), ("week", 7), ("month", 30), ("year", 365)):
        if unit.startswith(key):
            return amount * size
    unit = {"週間": "週", "ヶ月": "か月", "カ月": "か月", "ヵ月": "か月"}.get(unit, unit)
    return amount * DAYS[unit]


def from_page(text):
    """貼り付けた文字から (題名, 再生数, 経過日数) を取り出す。再生数の直前の行を題名とみなす。"""
    rows = [r.strip() for r in text.splitlines() if r.strip()]
    found, title = [], None
    for index, row in enumerate(rows):
        views = VIEWS.search(row)
        if views and len(row) < 60 and title:
            value = to_number(views.group(1), views.group(2))
            age = age_days(row)
            if age is None and index + 1 < len(rows) and len(rows[index + 1]) < 20:
                age = age_days(rows[index + 1])
            if value is not None:
                found.append((title, value, age))
            title = None
        elif not NOISE.match(row) and not AGE.fullmatch(row):
            title = row
    return found


def from_table(text):
    dialect = "\t" if "\t" in text.splitlines()[0] else ","
    groups = defaultdict(list)
    for row in csv.DictReader(io.StringIO(text), delimiter=dialect):
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items() if not isinstance(v, list)}
        title = row.get("title") or row.get("題名") or row.get("タイトル")
        raw = row.get("views") or row.get("再生数") or row.get("視聴回数") or ""
        match = re.search(r"([\d][\d,.]*)\s*(千|万|億|[KMB])?", raw, re.I)
        value = to_number(match.group(1), match.group(2)) if match else None
        if title and value is not None:
            age = age_days(row.get("age") or row.get("経過") or "")
            groups[row.get("channel") or row.get("チャンネル") or ""].append((title, value, age))
    return groups


def load(path):
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as error:
        sys.exit(f"{path} を読めない: {error}")
    first = text.splitlines()[0].lower() if text.strip() else ""
    if re.search(r"(?:^|[,\t])(?:title|題名|タイトル)(?:[,\t]|$)", first):
        return {name or path.stem: items for name, items in from_table(text).items()}
    return {path.stem: from_page(text)}


def short(views):
    return f"{views / 1e8:.1f}億" if views >= 1e8 else f"{views / 1e4:.1f}万" if views >= 1e4 else f"{views:,.0f}"


def cell(text, limit=60):
    text = text.replace("|", "｜")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def main():
    parser = argparse.ArgumentParser(description="動画一覧から「普段の何倍見られたか」を計算する")
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--top", type=int, default=8, help="チャンネルごとに出す上位の本数（既定 8）")
    args = parser.parse_args()

    ranked = []
    for path in args.files:
        for name, items in load(path).items():
            unique = list({title: (title, views, age) for title, views, age in items}.values())
            settled = [v for _, v, age in unique if age is None or age >= FRESH_DAYS]
            print(f"## {name}")
            if len(settled) < 4:
                print(f"{len(unique)}本しか読めず、普段の再生数を決められない（10本以上ほしい）\n")
                continue
            usual = statistics.median(settled)
            note = "。10本未満なので参考程度" if len(settled) < 10 else ""
            ages = "" if any(a is not None for _, _, a in unique) else "。公開日が分からないので、新しい動画は低めに出る"
            print(f"{len(unique)}本、普段の再生数（中央値）{short(usual)}{note}{ages}\n")
            print("| 倍率 | 再生数 | 題名 |\n|---:|---:|---|")
            rows = sorted(((v / usual, v, t, a) for t, v, a in unique), reverse=True)
            for ratio, views, title, age in rows[: args.top]:
                mark = "（公開2週間以内）" if age is not None and age < FRESH_DAYS else ""
                print(f"| {ratio:.1f}倍 | {short(views)} | {cell(title)}{mark} |")
            old = [x for x in rows if x[3] is None or x[3] >= FRESH_DAYS]
            low = old[-3:] if len(old) >= args.top else []
            print("\n下位: " + " / ".join(f"{cell(t, 28)}（{r:.1f}倍）" for r, _, t, _ in low) + "\n" if low else "")
            ranked += [(r, t, name) for r, _, t, _ in rows]
    if len(ranked) < 10:
        return
    print("## 題名の型ごとの倍率（全チャンネル）\n\n| 型 | 本数 | 中央の倍率 | 最高 |\n|---|---:|---:|---:|")
    summary = []
    for label, pattern in PATTERNS:
        matches = pattern if callable(pattern) else re.compile(pattern, re.I).search
        ratios = [r for r, title, _ in ranked if matches(title)]
        if len(ratios) >= 3:
            summary.append((statistics.median(ratios), len(ratios), max(ratios), label))
    for middle, amount, best, label in sorted(summary, reverse=True):
        print(f"| {label}{'（5本未満、参考）' if amount < 5 else ''} | {amount} | {middle:.1f}倍 | {best:.1f}倍 |")
    print("\n倍率は結果であって原因ではない。題材、公開時期、おすすめへの載り方も混ざっている。"
          "\n上位の題名だけでなく、題材・最初の絵・最初の一言を下位と見比べて、何が違うかを確かめること。")


if __name__ == "__main__":
    main()
