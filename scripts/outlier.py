#!/usr/bin/env python3
"""チャンネルの動画一覧から「普段の何倍見られたか」を計算する。Python 3.9以降だけで動く。

  python3 outlier.py チャンネルA.txt チャンネルB.txt

1ファイル＝1チャンネル。次のどちらでも読める。
  - YouTubeのチャンネルページ（動画／ショート）の文字をそのまま貼り付けたもの
  - 1行目が見出しの CSV / TSV（title, views。あれば channel, age か published, duration, type, id か url）

本編とショートは見られ方が違うので、別々に普段の再生数を出す。長さが3分以内の動画はショートとして扱う。
貼り付けた文字に長さ（12:34）がない動画は、同じファイルに長さのある動画があればショートとみなす。
"""
import argparse
import csv
import datetime
import io
import re
import statistics
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

UNITS = {"千": 1e3, "万": 1e4, "億": 1e8, "K": 1e3, "M": 1e6, "B": 1e9}
VIEWS = re.compile(r"([\d][\d,.]*)\s*(千|万|億|[KMB])?\s*(?:回視聴|回再生|views?\b)", re.I)
AGE = re.compile(
    r"(\d+)\s*(分|時間|日|週間|週|か月|ヶ月|カ月|ヵ月|年|minutes?|hours?|days?|weeks?|months?|years?)\s*(?:前|ago)", re.I
)
CLOCK = re.compile(r"^(?:(\d+):)?(\d+):(\d\d)$")
NOISE = re.compile(
    r"^(?:\d+:\d\d(?::\d\d)?|[\d,.]+[千万億KMB]?|•|・|新着|ライブ|LIVE|ショート|再生中|字幕|4K|メンバー限定|プレミア公開.*|"
    r"新しい順|人気の動画|古い順|\d+ ?(?:時間|分|秒)(?: ?\d+ ?(?:分|秒))*)$", re.I
)
DAYS = {"分": 0, "時間": 0, "日": 1, "週": 7, "か月": 30, "年": 365}
FRESH_DAYS = 14
SHORT_SECONDS = 180  # ショートは3分まで
NEARBY = 5  # 公開時期が近い動画として比べる、最低の本数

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


@dataclass
class Item:
    title: str
    views: float
    age: Optional[int] = None  # 公開からの日数。分からなければ None
    seconds: Optional[int] = None
    kind: str = ""
    key: str = ""  # 動画ID。あれば、これで同じ動画かどうかを決める

    @property
    def fresh(self):
        return self.age is not None and self.age < FRESH_DAYS


def to_number(text, unit=""):
    try:
        return float(text.replace(",", "").rstrip(".")) * UNITS.get((unit or "").upper(), 1)
    except ValueError:
        return None


def age_days(text, today=None):
    """「3週間前」「2 months ago」か、「2026-05-01」のような公開日を、公開からの日数にする。"""
    text = text or ""
    date = re.search(r"(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})", text)
    if date:
        try:
            published = datetime.date(*map(int, date.groups()))
        except ValueError:
            return None
        return max(0, ((today or datetime.date.today()) - published).days)
    match = AGE.search(text)
    if not match:
        return None
    amount, unit = int(match.group(1)), match.group(2).lower()
    for key, size in (("minute", 0), ("hour", 0), ("day", 1), ("week", 7), ("month", 30), ("year", 365)):
        if unit.startswith(key):
            return amount * size
    unit = {"週間": "週", "ヶ月": "か月", "カ月": "か月", "ヵ月": "か月"}.get(unit, unit)
    return amount * DAYS[unit]


def to_seconds(text):
    """「12:34」「1:02:03」「8分20秒」「500」（秒）を秒にする。"""
    text = (text or "").strip()
    match = CLOCK.match(text)
    if match:
        return int(match.group(1) or 0) * 3600 + int(match.group(2)) * 60 + int(match.group(3))
    match = re.fullmatch(r"(?:(\d+)\s*時間)?\s*(?:(\d+)\s*分)?\s*(?:(\d+)\s*秒)?", text)
    if match and any(match.groups()):
        hours, minutes, seconds = (int(x or 0) for x in match.groups())
        return hours * 3600 + minutes * 60 + seconds
    return int(float(text)) if re.fullmatch(r"\d+(?:\.\d+)?", text) else None


def kind_of(seconds):
    return "ショート" if seconds <= SHORT_SECONDS else "本編"


def from_page(text):
    """貼り付けた文字から動画を取り出す。再生数の直前の行を題名、その前の「12:34」を長さとみなす。"""
    rows = [r.strip() for r in text.splitlines() if r.strip()]
    found, title, seconds = [], None, None
    for index, row in enumerate(rows):
        views = VIEWS.search(row)
        if views and len(row) < 60 and title:
            value = to_number(views.group(1), views.group(2))
            age = age_days(row)
            if age is None and index + 1 < len(rows) and len(rows[index + 1]) < 20:
                age = age_days(rows[index + 1])
            if value is not None:
                found.append(Item(title, value, age, seconds))
            title = seconds = None
        elif CLOCK.match(row):
            seconds = to_seconds(row)
        elif not NOISE.match(row) and not AGE.fullmatch(row):
            title = row
    timed = [x for x in found if x.seconds is not None]
    for item in found:
        if item.seconds is not None:
            item.kind = kind_of(item.seconds)
        elif timed:  # 長さのない物が1割未満なら、ショートではなく写し漏れとみなす
            item.kind = "ショート" if len(timed) <= len(found) * 0.9 else statistics.mode(x.kind or kind_of(x.seconds) for x in timed)
    return found


def video_id(row):
    """id の列か、URL に含まれる動画IDを返す。"""
    link = re.search(r"(?:v=|youtu\.be/|/shorts/)([\w-]{11})", row.get("url") or row.get("リンク") or "")
    return row.get("id") or row.get("動画id") or (link.group(1) if link else "")


def from_table(text):
    dialect = "\t" if "\t" in text.splitlines()[0] else ","
    groups = defaultdict(list)
    for row in csv.DictReader(io.StringIO(text), delimiter=dialect):
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items() if not isinstance(v, list)}
        title = row.get("title") or row.get("題名") or row.get("タイトル")
        raw = row.get("views") or row.get("再生数") or row.get("視聴回数") or ""
        match = re.search(r"([\d][\d,.]*)\s*(千|万|億|[KMB])?", raw, re.I)
        value = to_number(match.group(1), match.group(2)) if match else None
        if not title or value is None:
            continue
        seconds = to_seconds(row.get("duration") or row.get("長さ") or row.get("動画の長さ"))
        said = row.get("type") or row.get("形式") or row.get("url") or ""
        if re.search(r"short|ショート", said, re.I):
            kind = "ショート"
        elif re.search(r"本編|動画|video|long", row.get("type") or row.get("形式") or "", re.I):
            kind = "本編"
        else:
            kind = "" if seconds is None else kind_of(seconds)
        age = age_days(row.get("age") or row.get("経過") or row.get("published") or row.get("公開日") or "")
        groups[row.get("channel") or row.get("チャンネル") or ""].append(Item(title, value, age, seconds, kind, video_id(row)))
    return groups


def load(path):
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as error:
        print(f"{path} を読めない: {error}", file=sys.stderr)
        sys.exit(2)
    first = text.splitlines()[0].lower() if text.strip() else ""
    if re.search(r"(?:^|[,\t])(?:title|題名|タイトル)(?:[,\t]|$)", first):
        return {name or path.stem: items for name, items in from_table(text).items()}
    return {path.stem: from_page(text)}


def unique(items):
    """同じ動画を1つにする。動画IDがあればIDで、なければ題名、再生数、公開時期、長さが全部同じ物だけをまとめる。"""
    return list({x.key or (x.title, x.views, x.age, x.seconds): x for x in items}.values())


def nearby_ratio(item, settled):
    """公開時期が近い動画（経過日数が半分から2倍）の中央値と比べた倍率。比べる相手が足りなければ None。"""
    if item.age is None or item.fresh:
        return None
    peers = [x.views for x in settled if x is not item and x.age is not None and item.age / 2 <= x.age <= item.age * 2]
    middle = statistics.median(peers) if len(peers) >= NEARBY else 0
    return item.views / middle if middle else None


def short(views):
    views += 1e-6  # 12,500 を「1.2万」ではなく「1.3万」と丸める
    return f"{views / 1e8:.1f}億" if views >= 1e8 else f"{views / 1e4:.1f}万" if views >= 1e4 else f"{views:,.0f}"


def cell(text, limit=60):
    text = text.replace("|", "｜")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def channel_report(name, items, top):
    """1チャンネルの1つの形式を表示し、題名の型の集計に使う (倍率, 題名, 時期をそろえたか) を返す。"""
    settled = [x for x in items if not x.fresh]
    fresh = sorted((x for x in items if x.fresh), key=lambda x: -x.views)
    print(f"## {name}")
    if len(settled) < 4:
        print(f"{len(items)}本しか読めず、普段の再生数を決められない（公開2週間以内を除いて10本以上ほしい）\n")
        return []
    usual = statistics.median(x.views for x in settled)
    if usual <= 0:
        print(f"{len(items)}本の半分以上が0回なので、倍率を出せない\n")
        return []
    dated = [x for x in settled if x.age is not None]
    unknown = len(settled) - len(dated)
    print(f"{len(items)}本、普段の再生数（中央値）{short(usual)}" + ("。10本未満なので参考程度" if len(settled) < 10 else ""))
    if not dated:
        print("公開日が1本も分からない。新しい動画は低めに、古い動画は高めに出る")
    elif unknown:
        print(f"公開日が分からない{unknown}本も中央値に入れた。除くと{short(statistics.median(x.views for x in dated))}")
    near = {id(x): nearby_ratio(x, settled) for x in settled}
    timed = any(near.values())
    ranked = sorted(settled, key=lambda x: -x.views)
    print("\n| 倍率 |" + (" 同じ時期の中での倍率 |" if timed else "") + " 再生数 | 題名 |\n|---:|" + ("---:|" if timed else "") + "---:|---|")
    for item in ranked[:top]:
        ratio = near[id(item)]
        print(f"| {item.views / usual:.1f}倍 |" + (f" {f'{ratio:.1f}倍' if ratio else '—'} |" if timed else "") + f" {short(item.views)} | {cell(item.title)} |")
    if len(ranked) > top + 2:
        print("\n下位: " + " / ".join(f"{cell(x.title, 28)}（{x.views / usual:.1f}倍）" for x in ranked[-3:]))
    if fresh:
        print("\n公開2週間以内（まだ増える途中。中央値にも型の表にも入れていない）: "
              + " / ".join(f"{cell(x.title, 28)}（{x.age}日で{x.views / usual:.1f}倍）" for x in fresh[:5]))
    print()
    return [(near[id(x)] or x.views / usual, x.title, bool(near[id(x)])) for x in settled]


def main():
    parser = argparse.ArgumentParser(description="動画一覧から「普段の何倍見られたか」を計算する")
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--top", type=int, default=8, help="チャンネルごとに出す上位の本数（既定 8）")
    args = parser.parse_args()

    ranked = defaultdict(list)
    for path in args.files:
        for name, items in load(path).items():
            kinds = defaultdict(list)
            for item in unique(items):
                kinds[item.kind].append(item)
            for kind, group in kinds.items():
                ranked[kind] += channel_report(f"{name}（{kind}）" if kind else name, group, args.top)
    for kind, rows in ranked.items():
        if len(rows) < 10:
            continue
        print(f"## 題名の型ごとの倍率（{kind or '全チャンネル'}、公開2週間以内を除く）\n\n| 型 | 本数 | 中央の倍率 | 最高 |\n|---|---:|---:|---:|")
        summary = []
        for label, pattern in PATTERNS:
            matches = pattern if callable(pattern) else re.compile(pattern, re.I).search
            ratios = [r for r, title, _ in rows if matches(title)]
            if len(ratios) >= 3:
                summary.append((statistics.median(ratios), len(ratios), max(ratios), label))
        for middle, amount, best, label in sorted(summary, reverse=True):
            print(f"| {label}{'（5本未満、参考）' if amount < 5 else ''} | {amount} | {middle:.1f}倍 | {best:.1f}倍 |")
        if any(matched for _, _, matched in rows):
            print("\n公開日が分かる動画は、同じ時期の中での倍率で数えた。")
        print()
    if any(len(rows) >= 10 for rows in ranked.values()):
        print("倍率は結果であって原因ではない。題材、公開時期、おすすめへの載り方も混ざっている。"
              "\n上位の題名だけでなく、題材・最初の絵・最初の一言を下位と見比べて、何が違うかを確かめること。")


if __name__ == "__main__":
    main()
