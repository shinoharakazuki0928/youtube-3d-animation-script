#!/usr/bin/env python3
"""台本.md の長さを見積もり、直す所を書き出す。Python 3.9以降だけで動く。

  python3 check_script.py 台本.md                    長さと直す所を表示
  python3 check_script.py 台本.md --write-times      見出しの時刻と「通しで読む」を、カットから書き直す
  python3 check_script.py 台本.md --json カット表.json  制作用のカット表を書き出す
  python3 check_script.py 台本.md --voice 読み上げ.txt   合成音声に渡す文だけを書き出す（1行1文）
  python3 check_script.py 台本.md --voice 読み上げ/      同じ物を、カットごとのファイル（1-1.txt）に分ける
  python3 check_script.py 元の台本.txt               カットに分かれていない文章なら、文と時刻を並べて表示

書式は references/script-format.md を参照。1ファイルに「# 題名」を複数書くと、別々の動画として調べる。
終了コード: 0 は「直す」が0件、1 は「直す」が残っている、2 は読めないか書式が違う。
「直す」が残っている間は、カット表と読み上げ文を書き出さない。
"""
import argparse
import json
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

# 声のあるカットの秒数 = base + per × 字数 + stop × カットの途中で文が終わる所 + comma × 読点
#   字数は、空白と句読点を除き、数字だけは読んだときの音の数で数える（1,200km は「せんにひゃくキロメートル」）
# 字幕だけのカットの秒数 = 字幕ごとの読む時間の合計 + rest
KINDS = {
    # 声の長さ（0.7秒＋0.13秒×字数＋文末1.0秒＋読点0.4秒。3D解説の206カットの実測）に、カットの変わり目の無音0.6秒を足した値。
    # 字幕だけのカットは、60カットの実測。根拠は references/evidence.md
    "本編": dict(base=1.3, per=0.13, stop=1.0, comma=0.4, rest=1.0, caption=29, first_cut=8.0, begin=45.0, max_cut=10.0, turn_gap=60.0, d_limit=2, places=4),
    # カット間の無音を詰め、声を1割ほど速めた場合の目標値。実測ではない
    "ショート": dict(base=0.2, per=0.15, stop=0.0, comma=0.0, rest=0.3, caption=24, first_cut=3.0, begin=5.0, max_cut=5.0, turn_gap=20.0, d_limit=1, places=2),
}
# 構成の型ごとの、見せ場の位置の目安（全体に対する割合）。経験則で、数字の裏付けはない。references/structure.md の1
SHAPES = {
    "科学実験": (0.50, 0.80), "もしも": (0.70, 0.90), "比較": (0.75, 0.95), "ミステリー": (0.70, 0.92),
    "追体験": (0.65, 0.90), "逆算": (0.65, 0.90), "検証": (0.55, 0.85),
}
ENGLISH_PACE = 2.5  # 1秒に入る英語の語数。英語版の実測で、9割のカットがこの速さ以下だった
ALIASES = {"映像": "画面", "画": "画面", "語り": "ナレーション", "セリフ": "ナレーション", "テロップ": "画面の文字"}

TITLE = re.compile(r"^#\s+(.+?)\s*$")
CHAPTER = re.compile(r"^##\s+(.+?)\s*$")
CUT = re.compile(r"^###\s+(\d+-\d+[a-z]?)(.*)$")
READ_ALOUD = "通しで読む"  # この題名の章は、--write-times がカットの声から作る
FIELD = re.compile(r"^-\s+\**([^:：*]{1,12}?)\**\s*[:：]\s*(.*)$")
ITEM = re.compile(r"^(?:\s{2,}|\t)[-・]\s*(.*)$")
NONE = re.compile(r"^[（(]?なし[）)]?$")
TIMES = re.compile(r"[\s　]*[（(]?\d+:\d\d\s*[〜~–-]\s*\d+:\d\d[）)]?")
IGNORED = re.compile(r"[\s　|／、。，．！？!?「」『』（）()・…—〜~\-]")

GREETING = re.compile(r"こんにちは|こんばんは|どうも|みなさん|皆さん|ようこそ|はじめまして")
PREAMBLE = re.compile(r"今回は|今日は|本日は|この動画では|紹介します|解説します|解説していきます")
DEFINITION = re.compile(r"^[^、。]{1,18}(?<!こ)とは|というのは")
PULL = re.compile(r"[？?]|でしょうか|だろうか|のか|なぜ|どうなる|しかし|ところが|でも|だが|のに|はずが|はずなのに|実は|ではありません|ではない|違います|違う")
CTA = re.compile(r"チャンネル登録|高評価|コメント(?:欄|で|して)|通知を|フォロー(?:して|お願い)")
CLICHE = re.compile(r"いかがでした|見ていきましょう|過言では|奥が深い|徹底解説|無限の可能性|驚くべき|計り知れ|想像を絶する")
TEXTBOOK = re.compile(r"によって|によると|と呼ばれ|と言われて|ことが知られ|非常に|そのため|したがって|このように|における|が生じ|が行われ")
FIGURE = re.compile(
    r"[0-9０-９][0-9０-９,.，．]*\s*(?:%|％|パーセント|℃|度|年|倍|億|万|千|人|km|キロ|cm|センチ|mm|ミリ|m|メートル|kg|グラム|g|トン|秒|分|時間|気圧|光年|ヘルツ|種類)"
)
PENDING = re.compile(r"[\s　]*[（(【\[※]?\s*要確認\s*[）)】\]]?")
ASSUMED = re.compile(r"もし|仮に|としたら|とすると|とします|たら|なら|※")
INNER_STOP = re.compile(r"[。！？!?]+(?=[^。！？!?」』）)\s　])")  # カットの途中で文が終わる所
WIDE_DIGITS = str.maketrans("０１２３４５６７８９．，", "0123456789.,")
NUMERAL = re.compile(r"(\d[\d,]*)(?:\.(\d+))?\s*(km|cm|mm|kg|Hz|m|g|%|％|℃)?(?![A-Za-z])")
UNIT_SOUNDS = {"km": 6, "cm": 3, "mm": 2, "m": 4, "kg": 5, "g": 3, "Hz": 3, "%": 5, "％": 5, "℃": 1}
DIGIT_SOUNDS = (2, 2, 1, 2, 2, 1, 2, 2, 2, 2)  # ゼロ、いち、に、さん、よん、ご、ろく、なな、はち、きゅう
COST = re.compile(r"手間\s*[:：]?\s*([A-DＡ-Ｄ])")
SENTENCE = re.compile(r"(?<=[。！？!?])(?![。！？!?」』）)])")
NOT_SPOKEN = re.compile(r"^(?:#|\||【[^】]*】$|\[[^\]]*\]$|(?:タイトル|題名)\s*[:：]|[-=*]{3,}$)")


def count(text):
    return len(IGNORED.sub("", text))


def numeral_sounds(match):
    """数字を読んだときの音の数。小さい「ゃゅょ」は数えない。1,200km なら「せんにひゃくキロメートル」で11。"""
    value, decimals, unit = int(match.group(1).replace(",", "")), match.group(2), match.group(3)
    total = 2 if value == 0 else 0
    for size, name in ((10**12, 2), (10**8, 2), (10**4, 2), (1, 0)):  # 兆、億、万
        part, value = divmod(value, size)
        for place in (1000, 100, 10):  # せん、ひゃく、じゅう
            digit = part // place % 10
            if digit:
                total += 2 + (DIGIT_SOUNDS[digit] if digit > 1 else 0)
        if part % 10:
            total += DIGIT_SOUNDS[part % 10]
        if part:
            total += name
    if decimals:
        total += 2 + sum(DIGIT_SOUNDS[int(d)] for d in decimals)
    return total + UNIT_SOUNDS.get(unit, 0)


def sounds(text):
    """長さの見積もりに使う字数。数字だけは、読んだときの音の数で数える。"""
    text = text.translate(WIDE_DIGITS)
    return count(NUMERAL.sub(" ", text)) + sum(map(numeral_sounds, NUMERAL.finditer(text)))


def clock(seconds):
    total = int(round(seconds))
    return f"{total // 60}:{total % 60:02d}"


def spell(seconds):
    total = int(round(seconds))
    return f"{total // 60}分{total % 60:02d}秒" if total >= 60 else f"{total}秒"


def number(text):
    match = re.search(r"\d+(?:\.\d+)?", text or "")
    return float(match.group()) if match else None


def target_range(text):
    """「8分」「8分30秒」「40秒」「6〜8分」「8:00」を (下限, 上限) の秒にする。"""
    text = text or ""
    span = re.search(r"(\d+(?:\.\d+)?)\s*[〜~–-]\s*(\d+(?:\.\d+)?)\s*(分|秒)", text)
    if span:
        unit = 60 if span.group(3) == "分" else 1
        return float(span.group(1)) * unit, float(span.group(2)) * unit
    match = re.search(r"(\d+(?:\.\d+)?)\s*分(?:\s*(\d+)\s*秒)?", text)
    if match:
        value = float(match.group(1)) * 60 + float(match.group(2) or 0)
        return value, value
    match = re.search(r"(\d+):(\d\d)", text)
    if match:
        value = int(match.group(1)) * 60 + int(match.group(2))
        return value, value
    match = re.search(r"(\d+(?:\.\d+)?)\s*秒", text)
    return (float(match.group(1)),) * 2 if match else None


class Cut:
    def __init__(self, cut_id, row, chapter):
        self.id, self.row, self.chapter = cut_id, row, chapter
        self.fields = {}
        self.start = self.seconds = 0.0

    def text(self, key):
        return " ".join(self.lines(key))

    def lines(self, key):
        return [x for x in self.fields.get(key, []) if x and not NONE.match(x)]

    @property
    def words(self):
        """声か字幕の文。「（要確認）」の印は、読み上げも長さの計算もしないので外す。"""
        return [x for x in (PENDING.sub("", x) for x in self.lines("ナレーション") or self.lines("字幕")) if x]


class Video:
    def __init__(self, title):
        self.title, self.header, self.chapters, self.cuts = title, {}, [], []


def parse(rows):
    videos, video, holder, field, fenced = [], None, None, None, False
    for index, raw in enumerate(rows):
        row = raw.rstrip("\r\n")
        if row.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if fenced:
            continue
        title = TITLE.match(row)
        if title or video is None and (CHAPTER.match(row) or CUT.match(row)):
            video = Video(title.group(1) if title else "（題名なし）")
            videos.append(video)
            holder, field = video.header, None
            if title:
                continue
        if video is None:
            continue
        cut = CUT.match(row)
        if cut:
            chapter = len(video.chapters) - 1
            video.cuts.append(Cut(cut.group(1), index, chapter))
            holder, field = video.cuts[-1].fields, None
            continue
        chapter = CHAPTER.match(row)
        if chapter:
            video.chapters.append({"title": TIMES.sub("", chapter.group(1)).strip(), "row": index})
            holder, field = {}, None
            continue
        entry = FIELD.match(row)
        if entry:
            name = entry.group(1).strip()
            field = ALIASES.get(name, name)
            holder.setdefault(field, [])
            if entry.group(2).strip():
                holder[field].append(entry.group(2).strip())
            continue
        item = ITEM.match(row)
        if item and field:
            holder[field].append(item.group(1).strip())
    return [v for v in videos if v.cuts]


def settings(video):
    head = {k: " ".join(v) for k, v in video.header.items()}
    kind = "ショート" if re.search(r"ショート|縦|9:16", head.get("形式", "") + video.title) else "本編"
    config = dict(KINDS[kind], kind=kind, story=bool(re.search(r"物語|無言|セリフなし|ストーリー", head.get("種類", ""))))
    pace = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", head.get("話す速さ", ""))]
    if len(pace) >= 2:  # 数が2つだけなら、文末と読点を分けずに測った式
        config["base"], config["per"] = pace[:2]
        config["stop"], config["comma"] = pace[2:4] if len(pace) >= 4 else (0.0, 0.0)
    config["draft"] = "下書き" in head.get("状態", "")
    config["shape"] = next((x for x in SHAPES if x in head.get("構成", "")), None)
    for key, name in (("字幕の上限", "caption"), ("手間Dの上限", "d_limit")):
        value = number(head.get(key))
        if value is not None:
            config[name] = int(value)
    config["target"] = target_range(head.get("目標の長さ"))
    config["marks"] = {k: re.findall(r"\d+-\d+[a-z]?", head.get(k, "")) for k in ("始まり", "見せ場", "答え")}
    return config


def measure(video, config):
    clock_at = 0.0
    for cut in video.cuts:
        if cut.lines("ナレーション"):
            text = "".join(spoken_lines(cut, figures_only=True))
            seconds = (config["base"] + config["per"] * sounds(text)
                       + config["stop"] * len(INNER_STOP.findall(text)) + config["comma"] * text.count("、"))
        elif cut.words:
            seconds = sum(max(1.9, 0.95 + count(x) / 6.3) for x in cut.words) + config["rest"]
        else:
            seconds = 0.0
        seconds = max(seconds, number(cut.text("秒")) or 0.0) + (number(cut.text("間")) or 0.0)
        cut.start, cut.seconds = clock_at, seconds
        clock_at += seconds
    return clock_at


def join(ids, limit=8):
    ids = list(dict.fromkeys(ids))
    return "、".join(ids[:limit]) + (f" ほか{len(ids) - limit}か所" if len(ids) > limit else "")


def sentences(video):
    """カットごとに文へ区切り、(カット番号, 文末) を順に返す。"""
    for cut in video.cuts:
        for part in re.split(r"[。？！?!]", "".join(cut.words)):
            body = IGNORED.sub("", part)
            if len(body) >= 4:
                yield cut.id, body[-2:]


def stop(message):
    print(message, file=sys.stderr)
    sys.exit(2)


def inspect(video, config, total, sources):
    must, maybe = [], []
    cuts, short = video.cuts, config["kind"] == "ショート"

    seen = set()
    for cut in cuts:
        if cut.id in seen:
            must.append(f"{cut.id}: 番号が重なっている")
        seen.add(cut.id)
    missing = [c.id for c in cuts if not c.lines("画面")]
    if missing:
        must.append(f"「画面」がない: {join(missing)}")
    silent = [c.id for c in cuts if not c.words and number(c.text("秒")) is None]
    if silent:
        must.append(f"声も字幕もないのに「秒」がない: {join(silent)}")
    for name, ids in config["marks"].items():
        unknown = [i for i in ids if i not in seen]
        if unknown:
            must.append(f"先頭の「{name}」にあるカットが見つからない: {join(unknown)}")
        elif not ids and not config["story"]:
            maybe.append(f"先頭に「{name}」のカット番号がない")
    if short and total > 180:
        must.append(f"{spell(total)}ある。ショートは3分まで")
    if config["target"]:
        low, high = config["target"]
        if not low * 0.9 <= total <= high * 1.1:
            goal = spell(low) if low == high else f"{spell(low)}〜{spell(high)}"
            maybe.append(f"長さ{spell(total)}が目標{goal}から1割以上ずれている")
    cited = {c.id: re.findall(r"S\d+", c.text("出典")) for c in cuts}
    lost = {s: i for i, found in cited.items() for s in found if s not in sources}
    if lost:
        must.append(f"「## 出典」の表にない番号を指している: {join(f'{s}（{i}）' for s, i in lost.items())}")
    pending = [
        c.id for c in cuts
        if any("要確認" in x for v in c.fields.values() for x in v) or any(unproven(sources.get(s, "")) for s in cited[c.id])
    ]
    if pending and config["draft"]:
        maybe.append(f"確かめていないこと（要確認）が残っている: {join(pending)}。公開用にする前に、確かめるか外す")
    elif pending:
        must.append(f"確かめていないこと（要確認）が残っている: {join(pending)}。確かめるか、外すか、先頭に「状態: 下書き」と書いて下書きとして渡す")
    unsaid = []
    for source, row in sources.items():
        users = [c for c in cuts if source in cited[c.id]] if re.search(r"\|\s*仮定", row) else []
        if users and not any(ASSUMED.search("".join(c.words) + c.text("画面の文字") + c.text("画面")) for c in users):
            unsaid.append(f"{users[0].id}（{source}）")
    if unsaid:
        maybe.append(f"仮定の条件だと伝わらない: {join(unsaid)}。「もし〜なら」と言うか、画面の文字に「※」で書く")

    opening = [(c, x) for c in cuts[:4] for x in c.words][:4]
    for cut, line in opening:
        if GREETING.search(line) or PREAMBLE.search(line):
            maybe.append(f"{cut.id}: 冒頭が挨拶か前置き「{line}」")
        elif DEFINITION.search(line):
            maybe.append(f"{cut.id}: 冒頭が言葉の説明から始まる「{line}」")
    early = [c for c in cuts if c.start < (10 if short else 30)]
    if not config["story"] and not any(PULL.search("".join(c.words)) for c in early):
        maybe.append(f"最初の{10 if short else 30}秒に、問いや「でも」にあたる言葉がない（絵や事実だけで驚きが伝わるなら、このままでよい）")
    if not short and total > 60 and len(early) < 6:
        maybe.append(f"最初の30秒が{len(early)}カットしかない（目安6以上）")
    if not re.search(r"→|⇒", cuts[0].text("画面")):
        maybe.append(f"{cuts[0].id}: 最初のカットの「画面」に変化（→）がない。音を消しても目を引く出来事から始められないか")
    if cuts[0].seconds > config["first_cut"]:
        maybe.append(f"{cuts[0].id}: 最初のカットが{cuts[0].seconds:.1f}秒（目安{config['first_cut']:.0f}秒以内）")
    late = [c for c in cuts if c.id in config["marks"]["始まり"][:1] and c.start > config["begin"]]
    if late:
        maybe.append(f"題名の出来事が {late[0].id} の{clock(late[0].start)}まで始まらない（目安{config['begin']:.0f}秒以内）。前提の説明を、始まったあとへ移せないか")

    peaks = [c.start / total for c in cuts if c.id in config["marks"]["見せ場"]] if total else []
    if config["shape"] and peaks and not short:
        low, high = SHAPES[config["shape"]]
        if not any(low <= x <= high for x in peaks):
            maybe.append(f"見せ場が全体の{'、'.join(f'{x * 100:.0f}%' for x in peaks)}の所にある（{config['shape']}型の目安は{low * 100:.0f}〜{high * 100:.0f}%）")

    still = [
        f"{c.id}（{c.seconds:.0f}秒）" for c in cuts
        if c.seconds > config["max_cut"] and not re.search(r"→|⇒", c.text("画面") + c.text("カメラ"))
    ]
    if still:
        maybe.append(f"{config['max_cut']:.0f}秒を超えるのに、途中の変化（→）が書かれていない: {join(still)}")
    if not config["story"]:
        pulls = [c.start for c in cuts if PULL.search("".join(c.words))] + [total]
        for before, after in zip([0.0] + pulls, pulls):
            if after - before > config["turn_gap"]:
                maybe.append(f"{clock(before)}〜{clock(after)}に、問いや転換の言葉がない（{after - before:.0f}秒）")
        bare = [
            c.id for c in cuts
            if FIGURE.search(" ".join(c.words) + c.text("画面の文字")) and not c.lines("出典")
        ]
        if bare:
            maybe.append(f"数字があるのに「出典」がない: {join(bare)}")
    long_lines = [f"{c.id}（{count(x)}字）" for c in cuts for x in c.words if count(x) > config["caption"]]
    if long_lines:
        maybe.append(f"字幕1枚が{config['caption']}字を超える: {join(long_lines)}")

    wordy = []
    for cut in cuts:
        words, room = len(re.findall(r"[A-Za-z0-9][\w'’.,-]*", cut.text("英語"))), int(cut.seconds * ENGLISH_PACE)
        if words > room:
            wordy.append(f"{cut.id}（{words}語。{cut.seconds:.0f}秒なら{room}語まで）")
    if wordy:
        maybe.append(f"英語が長くて収まらない: {join(wordy)}")

    closing = total * (1.0 if short else 0.9)
    asks = [c.id for c in cuts if CTA.search("".join(c.words)) and c.start < closing]
    if asks:
        maybe.append(f"登録や評価のお願いが{'入っている' if short else '途中に入っている'}: {join(asks)}")
    worn = [f"{c.id}「{m.group()}」" for c in cuts for m in [CLICHE.search("".join(c.words))] if m]
    if worn:
        maybe.append(f"使い古された言い回し: {join(worn)}")
    stiff = [f"{c.id}「{m.group()}」" for c in cuts for m in [TEXTBOOK.search("".join(c.words))] if m]
    if stiff:
        maybe.append(f"教科書のような言い方: {join(stiff)}。話しかける文に直せないか（references/narration.md の8）")
    spoken = [x for c in cuts for x in SENTENCE.split("".join(c.words)) if count(x) >= 6]
    commas, letters = sum(x.count("、") for x in spoken), sum(map(count, spoken))
    if letters > 150 and commas and letters / commas < 13:
        chopped = sorted((x for x in spoken if x.count("、") > 1), key=lambda x: count(x) / x.count("、"))[:3]
        maybe.append(f"読点が多い（{letters / commas:.0f}字に1つ。目安は15字に1つ）。合成音声が途切れて聞こえやすい: {' '.join(chopped)}")
    run, previous, first = 0, None, None
    ends = list(sentences(video)) + [(None, None)]
    for cut_id, end in ends:
        if end == previous:
            run += 1
            continue
        if run >= 4:
            maybe.append(f"{first}から文末「{previous}」が{run}回続く")
        run, previous, first = 1, end, cut_id
    costly = [c.id for c in cuts if (cost_of(c) or "") == "D"]
    if len(costly) > config["d_limit"]:
        maybe.append(f"手間Dが{len(costly)}カット（上限{config['d_limit']}）: {join(costly)}")
    new_items = things(video)
    room = 4 if short else round(3 + total / 60)
    if len(new_items) > room:
        maybe.append(f"新しく作る物が{len(new_items)}個ある（1人で作るなら{room}個ほど）。複製、色替え、画面の外で減らせないか")
    angles = {re.split(r"[、。,]", c.text("カメラ"))[0].strip() for c in cuts if c.lines("カメラ")}
    if len(angles) > 2 * room:
        maybe.append(f"カメラが{len(angles)}通りある（1人で作るなら{room}か所ほど）。「舞台の配置」で名前を付けた位置を使い回せないか")
    places = [place_of(c) for c in cuts]
    if any(places):
        nowhere = [c.id for c, place in zip(cuts, places) if not place]
        if nowhere:
            maybe.append(f"「場所」がない: {join(nowhere)}")
        kinds = len(set(filter(None, places)))
        if kinds > config["places"]:
            maybe.append(f"場所が{kinds}か所ある（目安{config['places']}か所まで）")
    unpriced = [c.id for c in cuts if not cost_of(c)]
    if unpriced and len(unpriced) < len(cuts):
        maybe.append(f"「3D」に手間A〜Dがない: {join(unpriced)}")
    return must, maybe


def place_of(cut):
    """「A 夜の野原」「A」はどちらも A。記号がなければ書かれた言葉をそのまま使う。"""
    text = cut.text("場所").strip()
    match = re.match(r"([A-ZＡ-Ｚ])(?![A-Za-z])", text)
    return unicodedata.normalize("NFKC", match.group(1)) if match else text


def things(video):
    """先頭の「新しく作る物」を、かっこの中を除いて「、」で区切る。"""
    text = re.sub(r"[（(][^（()）]*[）)]", "", " ".join(video.header.get("新しく作る物", [])))
    return [x for x in re.split(r"[、,，]\s*", text.strip(" 。")) if x.strip() and not NONE.match(x.strip())]


def place_names(video):
    text = " ".join(video.header.get("場所", []))
    pairs = re.findall(r"([A-ZＡ-Ｚ])[\s　:：.．=]+([^、,／/]+)", text)
    return {unicodedata.normalize("NFKC", k): v.strip() for k, v in pairs}


def cost_of(cut):
    match = COST.search(cut.text("3D"))
    return unicodedata.normalize("NFKC", match.group(1)) if match else None


def report(video, config, total, must, maybe, label="長さの見積もり"):
    cuts = video.cuts
    letters = sum(count(x) for c in cuts for x in c.words)
    labels = [config["kind"], f"{len(cuts)}カット"] + ([config["shape"] + "型"] if config["shape"] else []) + (["下書き"] if config["draft"] else [])
    print(f"■ {video.title}（{'・'.join(labels)}）")
    goal = ""
    if config["target"]:
        low, high = config["target"]
        goal = f"（目標 {spell(low)}{'' if low == high else '〜' + spell(high)}）"
    print(f"{label} {spell(total)}{goal} / {letters:,}字 / 毎秒{letters / total if total else 0:.1f}字")
    spans = []
    for index, chapter in enumerate(video.chapters):
        inside = [c for c in cuts if c.chapter == index]
        if inside:
            spans.append(f"{chapter['title']} {clock(sum(c.seconds for c in inside))}")
    if spans:
        print("章: " + " / ".join(spans))
    where = {c.id: c for c in cuts}
    places = [
        f"{name} {i} は {clock(where[i].start)}（全体の{where[i].start / total * 100:.0f}%）"
        for name, ids in config["marks"].items() for i in ids if i in where
    ]
    if places:
        print(" / ".join(places))
    names = place_names(video)
    used = Counter(filter(None, map(place_of, cuts)))
    if used:
        print("場所: " + " / ".join(f"{k}{' ' + names[k] if k in names else ''} {n}カット" for k, n in used.most_common()))
    costs = [cost_of(c) for c in cuts]
    if any(costs):
        made = things(video)
        print("手間: " + " / ".join(f"{k} {costs.count(k)}" for k in "ABCD") + (f" / 新しく作る物 {len(made)}個" if made else ""))
    for name, items in (("直す", must), ("見直す", maybe)):
        print(f"{name}: {len(items)}件")
        for item in items:
            print(f"  - {item}")
    print()


def unproven(row):
    """出典の行に「要確認」とあるか、表の「根拠」が空か。"""
    cells = [x.strip() for x in row.strip().strip("|").split("|")]
    return "要確認" in row or row.lstrip().startswith("|") and len(cells) >= 3 and not cells[2]


def listed_sources(path, rows):
    """「## 出典」の番号と、その行。ショートは同じフォルダの本編の表も使う。別のファイルに分けた 出典.md も読む。"""
    def section(lines):
        inside, found = False, []
        for line in lines:
            heading = re.match(r"^#{1,2}\s+(.+)", line)
            if heading:
                inside = heading.group(1).startswith("出典")
            elif inside:
                found.append(line)
        return found

    lines = section(rows)
    for name in ("台本.md", "出典.md"):
        other = path.parent / name
        if other.is_file() and other.resolve() != path.resolve():
            text = other.read_text(encoding="utf-8-sig").splitlines()
            lines += text if name == "出典.md" else section(text)
    sources = {}
    for line in lines:
        first = line.strip().strip("|").split("|")[0]
        for source in re.findall(r"S\d+", first) or re.findall(r"S\d+", line):
            sources.setdefault(source, line)
    return sources


def write_times(path, rows, videos):
    for video in videos:
        end = lambda c: c.start + c.seconds
        for cut in video.cuts:
            match = CUT.match(rows[cut.row].rstrip("\r\n"))
            label = TIMES.sub("", match.group(2)).strip(" 　")
            newline = rows[cut.row][len(rows[cut.row].rstrip("\r\n")):]
            times = f"{clock(cut.start)}〜{clock(end(cut))}"
            rows[cut.row] = f"### {cut.id}　{times}{'　' + label if label else ''}{newline}"
        for index, chapter in enumerate(video.chapters):
            inside = [c for c in video.cuts if c.chapter == index]
            if inside:
                row = rows[chapter["row"]]
                newline = row[len(row.rstrip("\r\n")):]
                span = f"（{clock(inside[0].start)}〜{clock(end(inside[-1]))}）"
                rows[chapter["row"]] = f"## {chapter['title']}{span}{newline}"
    # 行の数が変わるので、見出しを全部書き直したあとに、後ろの動画から差し替える
    for video in reversed(videos):
        for chapter, after in reversed(list(zip(video.chapters, video.chapters[1:]))):
            if chapter["title"].startswith(READ_ALOUD) and not any(video.chapters[c.chapter] is chapter for c in video.cuts):
                row = rows[chapter["row"]]
                newline = row[len(row.rstrip("\r\n")):]
                rows[chapter["row"] + 1:after["row"]] = [x + newline for x in read_aloud(video)]
    path.write_bytes("".join(rows).encode("utf-8"))


def read_aloud(video):
    """声の全文を、章ごとに、カットの番号を付けて並べる。声のないカットは、画面をかっこに入れる（長ければ途中の動きまで）。"""
    def shown(cut):
        first, *rest = [x.strip() for x in re.split("→|⇒", cut.text("画面"))]
        while rest and count(first + rest[0]) <= 70:
            first += "→" + rest.pop(0)
        return f"（{first}{'→…' if rest else ''}）"

    rows = ["", "下のカットから自動で作った全文。直すときは、下のカットのほうを直す。"]
    for index, chapter in enumerate(video.chapters):
        inside = [c for c in video.cuts if c.chapter == index]
        if inside:
            rows += ["", f"**{chapter['title']}**（{clock(inside[0].start)}〜{clock(inside[-1].start + inside[-1].seconds)}）", ""]
            rows += [f"- {c.id}　{''.join(c.lines('ナレーション') or c.lines('字幕')) or shown(c)}" for c in inside]
    return rows + [""]


def plain(path, rows):
    """カットに分かれていない文章を、1カット分（15〜45字ほど）ずつ時刻と並べ、離れる原因になりやすい文に印を付ける。"""
    groups, joined = [], False
    for row in rows:
        line = row.strip()
        if not line or NOT_SPOKEN.match(line):
            joined = False
            continue
        for index, part in enumerate(x.strip() for x in SENTENCE.split(line) if x.strip()):
            room = 45 if index else 30 if joined and count(groups[-1]) < 15 else 0
            if groups and room and count(groups[-1] + part) <= room:
                groups[-1] += part
            else:
                groups.append(part)
        joined = True
    if not groups or sum(row.lstrip().startswith("|") for row in rows) > len(groups):
        stop(f"{path} は、文章としては読めない。表で書かれた台本は references/script-format.md の形に移す")
    config, at, lines, pulls = KINDS["本編"], 0.0, [], []
    signs = ((GREETING, "挨拶"), (PREAMBLE, "前置き"), (DEFINITION, "言葉の説明"), (CLICHE, "決まり文句"), (CTA, "登録のお願い"), (TEXTBOOK, "教科書のような言い方"))
    for text in groups:
        found = [name for pattern, name in signs if pattern.search(text)]
        lines.append(f"  {clock(at)}  {text}{'　← ' + '、'.join(found) if found else ''}")
        if PULL.search(text) and not found:
            pulls.append(at)
        at += config["base"] + config["per"] * sounds(text) + config["stop"] * len(INNER_STOP.findall(text)) + config["comma"] * text.count("、")
    print(f"■ {path.name}（「### 1-1」の形のカットがないので、文をまとめて見積もった）")
    print(f"長さの見積もり {spell(at)} / {sum(map(count, groups)):,}字")
    print("公開済みで実際の長さが分かるなら、その比で時刻を読み替える")
    print("\n".join(lines))
    print(f"最初の問いや「でも」にあたる言葉: {clock(pulls[0]) if pulls else 'なし'}\n")


def voice_lines(cut):
    """文の途中で改行されていてもつなぎ、1行1文にする。句点のないカットは、書かれた改行のまま返す。"""
    lines = spoken_lines(cut)
    if not re.search(r"[。！？!?]", "".join(lines)):
        return lines
    return [x.strip() for x in SENTENCE.split("".join(lines)) if x.strip()]


def spoken_lines(cut, figures_only=False):
    """「読み」を当てはめた文。長い言葉から置き換え、「3万度」が「約3万度」を壊さないようにする。figures_only なら、数字の読みだけを当てはめる。"""
    pairs = [p.split("=", 1) for p in re.split(r"[、,]\s*", cut.text("読み").replace("＝", "=")) if "=" in p]
    pairs = [(a.strip(), b.strip()) for a, b in pairs if a.strip() and (not figures_only or re.search(r"\d", a))]
    pairs.sort(key=lambda x: -len(x[0]))
    if not pairs:
        return cut.words
    table = dict(pairs)
    pattern = re.compile("|".join(re.escape(a) for a, _ in pairs))
    return [pattern.sub(lambda m: table[m.group()], line) for line in cut.words]


FRAME_NOTE = ("start と end は0から数えたフレーム番号。start は含み、end は含まない（end は次のカットの start と同じ）。"
              "Blenderのタイムラインは1から数えるので、blender_start と blender_end（両端を含む）をそのまま使う。")


def frame_range(start, end, fps):
    """秒をフレームに直す。前のカットの終わりと次のカットの始まりは必ず同じ数になり、すき間も重なりもできない。"""
    first, last = round(start * fps), round(end * fps)
    return {"start": first, "end": last, "frames": last - first, "blender_start": first + 1, "blender_end": last}


def cut_table(video, config, total, fps):
    names = place_names(video)
    cuts = []
    for cut in video.cuts:
        entry = {
            "id": cut.id,
            "chapter": video.chapters[cut.chapter]["title"] if cut.chapter >= 0 else "",
            **frame_range(cut.start, cut.start + cut.seconds, fps),
            "lines": [{"text": a, "read": b} for a, b in zip(cut.words, spoken_lines(cut))],
            "narrated": bool(cut.lines("ナレーション")),
        }
        for key, name in (("画面", "screen"), ("カメラ", "camera"), ("画面の文字", "overlay"), ("音", "sound"),
                          ("3D", "blender"), ("出典", "sources"), ("英語", "english")):
            if cut.lines(key):
                entry[name] = cut.text(key)
        if place_of(cut):
            entry["place"] = names.get(place_of(cut), place_of(cut))
        cuts.append(entry)
    return {"title": video.title, "kind": config["kind"], "draft": config["draft"], "fps": fps, "frames": round(total * fps),
            "range": FRAME_NOTE, "note": "長さは見積もり。声を作ったら sync_audio.py で実際の長さに置き換える。", "cuts": cuts}


def write_voice(target, videos):
    """読み上げる文だけを書き出す。拡張子のある名前なら1つのファイル（1行1文）、なければカットごとのファイル。"""
    spoken = [[(c.id, voice_lines(c)) for c in v.cuts if c.lines("ナレーション")] for v in videos]
    if target.suffix:
        target.write_text("\n\n".join("\n".join(x for _, lines in cuts for x in lines) for cuts in spoken) + "\n", encoding="utf-8")
        return
    target.mkdir(parents=True, exist_ok=True)
    for cut_id, lines in (x for cuts in spoken for x in cuts):
        (target / f"{cut_id}.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def read_rows(path):
    try:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            return handle.read().splitlines(keepends=True)
    except (OSError, UnicodeDecodeError) as error:
        stop(f"{path} を読めない: {error}")


def write_table(path, tables):
    path.write_text(json.dumps(tables[0] if len(tables) == 1 else tables, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{path} にカット表を書き出した")


def main():
    parser = argparse.ArgumentParser(description="台本.md の長さを見積もり、直す所を書き出す")
    parser.add_argument("files", nargs="+", type=Path, help="台本.md（複数可）")
    parser.add_argument("--write-times", action="store_true", help="見出しの時刻を見積もりで書き直す")
    parser.add_argument("--json", type=Path, metavar="出力先", help="制作用のカット表をJSONで書き出す")
    parser.add_argument("--voice", type=Path, metavar="出力先", help="合成音声に渡す読み上げ文だけを書き出す。読み上げ.txt なら1つに、読み上げ/ ならカットごとに分ける")
    parser.add_argument("--fps", type=int, default=24, help="カット表のフレームレート（既定 24）")
    args = parser.parse_args()

    tables, checked, broken = [], [], 0
    for path in args.files:
        rows = read_rows(path)
        videos = parse(rows)
        if not videos:
            if args.json or args.voice or args.write_times:
                stop(f"{path} に「### 1-1」の形のカットがない。書式は references/script-format.md を参照")
            plain(path, rows)
            continue
        sources = listed_sources(path, rows)
        for video in videos:
            config = settings(video)
            total = measure(video, config)
            must, maybe = inspect(video, config, total, sources)
            broken += len(must)
            report(video, config, total, must, maybe)
            tables.append(cut_table(video, config, total, args.fps))
            checked.append(video)
        if args.write_times:
            write_times(path, rows, videos)
            print(f"{path} の見出しの時刻と「{READ_ALOUD}」を書き直した")
    if broken and (args.json or args.voice):
        print(f"「直す」が{broken}件残っているので、カット表と読み上げ文は書き出していない")
    elif not broken:
        if args.json:
            write_table(args.json, tables)
        if args.voice:
            write_voice(args.voice, checked)
            print(f"{args.voice} に読み上げ文を書き出した")
            if any(t["draft"] for t in tables):
                print("下書きなので、長さを測るための仮の声に使う。公開する声は、要確認の所を確かめてから作る")
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main())
