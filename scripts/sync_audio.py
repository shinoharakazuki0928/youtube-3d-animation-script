#!/usr/bin/env python3
"""作った声の長さを測り、カット表と台本.md の時刻を、見積もりから実際の長さに置き換える。Python 3.9以降だけで動く。

  python3 sync_audio.py 台本.md 声/ --json カット表.json   実際の長さで、制作用のカット表を書き出す
  python3 sync_audio.py 台本.md 声/ --write-times        台本.md の見出しの時刻も、実際の長さで書き直す

声のファイルは1つのフォルダに入れる。名前は次のどちらか。
  - カットの番号が入っている: 1-1.wav、1-2.wav（1つのカットを文ごとに分けたなら 1-1_1.wav、1-1_2.wav）
  - 入っていない: 001.wav のような名前の順に当てる。数が、声のあるカットの数か、読み上げ.txt の行の数と同じときだけ使える
WAVはそのまま読む。mp3 や m4a などは、ffmpeg があれば読める。

1カットの長さ = 前の間 + 声（前後の無音を除く） + 後ろの間。「秒」があれば最低でもその長さ、「間」があれば足す。
終了コード: 0 は完了、1 は直す所か足りない声がある（何も書き出さない）、2 は読めないか、声とカットを対応づけられない。
"""
import argparse
import re
import subprocess
import sys
import wave
from array import array
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_script as script  # noqa: E402  同じフォルダの道具

SOUNDS = {".wav", ".mp3", ".m4a", ".aac", ".aif", ".aiff", ".flac", ".ogg", ".opus"}
CUT_ID = re.compile(r"(?<![\d-])(\d+-\d+[a-z]?)(?![\d-])")
GAPS = {"本編": 0.6, "ショート": 0.2}  # カットの変わり目の無音（前後を合わせた秒数）
WINDOW = 0.01  # 音の大きさを見る細かさ（秒）
TAIL = 0.05  # 声の最後の響きとして残す長さ（秒）


@dataclass
class Voice:
    path: Path
    head: float  # 声が始まるまでの無音（秒）
    length: float  # 声の始まりから終わりまで（秒）


def read_wave(path):
    """WAVを (1秒あたりの数, チャンネル数, 16ビットの値) にする。24ビットと32ビットは上の16ビットだけを使う。"""
    with wave.open(str(path), "rb") as handle:
        rate, channels, width = handle.getframerate(), handle.getnchannels(), handle.getsampwidth()
        data = handle.readframes(handle.getnframes())
    if width == 1:
        return rate, channels, array("h", ((x - 128) << 8 for x in data))
    if width > 2:
        packed = bytearray(len(data) // width * 2)
        packed[0::2], packed[1::2] = data[width - 2::width], data[width - 1::width]
        data = bytes(packed)
    values = array("h", data[: len(data) // 2 * 2])
    if sys.byteorder == "big":
        values.byteswap()
    return rate, channels, values


def read_with_ffmpeg(path):
    command = ["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-ac", "1", "-ar", "16000", "-f", "s16le", "-"]
    try:
        done = subprocess.run(command, capture_output=True, check=True)
    except FileNotFoundError:
        script.stop(f"{path.name} を読むには ffmpeg が要る。なければ16ビットのWAVに直す")
    except subprocess.CalledProcessError as error:
        script.stop(f"{path.name} を読めない: {error.stderr.decode(errors='replace').strip()[:200]}")
    return 16000, 1, array("h", done.stdout[: len(done.stdout) // 2 * 2])


def listen(path):
    """声が始まるまでの無音と、声の長さを測る。"""
    try:
        rate, channels, values = read_wave(path) if path.suffix.lower() == ".wav" else read_with_ffmpeg(path)
    except (wave.Error, EOFError):  # 浮動小数点のWAVなど
        rate, channels, values = read_with_ffmpeg(path)
    step = max(1, int(rate * WINDOW)) * channels
    peaks = [max(max(part), -min(part)) for part in (values[i:i + step] for i in range(0, len(values), step))]
    level = max(200, max(peaks, default=0) * 0.02)
    loud = [i for i, x in enumerate(peaks) if x > level]
    if not loud:
        script.stop(f"{path.name} に声が入っていない")
    return Voice(path, loud[0] * WINDOW, (loud[-1] - loud[0] + 1) * WINDOW + TAIL)


def by_name(path):
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", path.stem)]


def match(files, cuts):
    """カットの番号 → 声のファイルの並び。番号のある名前が1つもなければ、名前の順に当てる。"""
    wanted = {c.id for c in cuts}
    found, ignored = {}, []
    for path in files:
        cut_id = next((x for x in CUT_ID.findall(path.stem) if x in wanted), None)
        if cut_id:
            found.setdefault(cut_id, []).append(path)
        else:
            ignored.append(path.name)
    if found:
        return found, ignored
    lines = [c.id for c in cuts for _ in script.voice_lines(c)]
    order = [c.id for c in cuts] if len(files) == len(cuts) else lines if len(files) == len(lines) else None
    if order is None:
        script.stop(f"声のファイルが{len(files)}個ある。声のあるカットは{len(cuts)}個、読み上げの行は{len(lines)}行なので、"
                    "どれがどのカットか決められない。ファイルの名前にカットの番号（1-1 など）を入れる")
    for cut_id, path in zip(order, files):
        found.setdefault(cut_id, []).append(path)
    return found, []


def lay_out(video, voices, gap, pause, fps):
    """実際の声の長さで、カットの始まりと長さを決め直す。声ごとの置き場所（フレーム）も返す。"""
    clock_at, placed = 0.0, {}
    for cut in video.cuts:
        heard = voices.get(cut.id)
        if heard:
            lead = max(gap / 3, heard[0].head) if clock_at == 0 else gap / 3  # 先頭のファイルが0より前から始まらないようにする
            at, places = clock_at + lead, []
            for voice in heard:
                first = round((at - voice.head) * fps)
                places.append({"file": voice.path.name, "at": first, "blender_start": first + 1,
                               "voice_from": round(at, 3), "voice_to": round(at + voice.length, 3)})
                at += voice.length + pause
            length = at - pause - clock_at + gap * 2 / 3
            cut.seconds = max(length, script.number(cut.text("秒")) or 0.0) + (script.number(cut.text("間")) or 0.0)
            placed[cut.id] = places
        cut.start = clock_at
        clock_at += cut.seconds
    return clock_at, placed


def pace_line(video, config, voices, guessed, gap):
    """見積もりと実際の比で、次から使う「話す速さ」を作る。変わり目の無音は声の速さで変わらないので、比から外す。"""
    same = [c for c in video.cuts if c.id in voices and not c.text("秒") and not c.text("間")]  # 長さを手で決めたカットは比べない
    said = sum(c.seconds - gap for c in same)
    thought = sum(guessed[c.id] - gap for c in same)
    if said <= 0 or thought <= 0:
        return ""
    ratio = said / thought
    base = max(0.0, config["base"] - gap) * ratio + gap
    per, stop, comma = (config[x] * ratio for x in ("per", "stop", "comma"))
    extra = f"＋文末{stop:.2f}秒＋読点{comma:.2f}秒" if stop or comma else ""
    return f"声の長さは、見積もりの{ratio:.2f}倍。同じ声で作るなら、次から「話す速さ: {base:.2f}秒＋{per:.3f}秒/字{extra}」\n"


def main():
    parser = argparse.ArgumentParser(description="作った声の長さで、カット表と台本の時刻を直す")
    parser.add_argument("script", type=Path, help="台本.md")
    parser.add_argument("voices", type=Path, help="声のファイルを入れたフォルダ")
    parser.add_argument("--json", type=Path, metavar="出力先", help="カット表を書き出す")
    parser.add_argument("--write-times", action="store_true", help="台本.md の見出しの時刻を、実際の長さで書き直す")
    parser.add_argument("--gap", type=float, help="カットの変わり目の無音（秒。既定は本編0.6、ショート0.2）")
    parser.add_argument("--pause", type=float, default=0.5, help="1つのカットの中で、分けた声の間に入れる無音（秒。既定 0.5）")
    parser.add_argument("--fps", type=int, default=24, help="フレームレート（既定 24）")
    parser.add_argument("--allow-missing", action="store_true", help="声がないカットを、見積もりの長さのまま書き出す")
    args = parser.parse_args()

    rows = script.read_rows(args.script)
    videos = script.parse(rows)
    if not videos:
        script.stop(f"{args.script} に「### 1-1」の形のカットがない。書式は references/script-format.md を参照")
    if not args.voices.is_dir():
        script.stop(f"{args.voices} というフォルダがない")
    files = sorted((x for x in args.voices.iterdir() if x.suffix.lower() in SOUNDS), key=by_name)
    if not files:
        script.stop(f"{args.voices} に音声ファイルがない")
    spoken = [c for v in videos for c in v.cuts if c.lines("ナレーション")]
    found, ignored = match(files, spoken)
    voices = {cut_id: [listen(x) for x in paths] for cut_id, paths in found.items()}
    missing = [c.id for c in spoken if c.id not in voices]
    if ignored:
        print(f"どのカットにも当たらないファイル: {script.join(ignored)}")

    sources, tables, broken = script.listed_sources(args.script, rows), [], 0
    for video in videos:
        config = script.settings(video)
        script.measure(video, config)
        guessed = {c.id: c.seconds for c in video.cuts}
        gap = GAPS[config["kind"]] if args.gap is None else args.gap
        total, placed = lay_out(video, voices, gap, args.pause, args.fps)
        must, maybe = script.inspect(video, config, total, sources)
        lost = [c.id for c in video.cuts if c.id in missing]
        if lost:
            (maybe if args.allow_missing else must).append(f"声のファイルがない: {script.join(lost)}（見積もりの長さのまま）")
        broken += len(must)
        script.report(video, config, total, must, maybe, label="長さ（声の実測）")
        far = [f"{c.id}（{c.seconds - guessed[c.id]:+.1f}秒）" for c in video.cuts if abs(c.seconds - guessed[c.id]) > 1.5]
        if far:
            print(f"見積もりから1.5秒以上ずれたカット: {script.join(far)}")
        print(pace_line(video, config, voices, guessed, gap))
        table = script.cut_table(video, config, total, args.fps)
        table["note"] = "長さは実際の声で測った値。audio の blender_start に声のファイルを置くと、声が voice_from から始まる。"
        for entry in table["cuts"]:
            entry["measured"] = entry["id"] in placed
            if entry["measured"]:
                entry["audio"] = placed[entry["id"]]
        tables.append(table)

    if broken:
        if args.json or args.write_times:
            print(f"「直す」が{broken}件残っているので、何も書き出していない")
        return 1
    if args.write_times:
        script.write_times(args.script, rows, videos)
        print(f"{args.script} の時刻を、実際の長さで書き直した")
    if args.json:
        script.write_table(args.json, tables)
    return 0


if __name__ == "__main__":
    sys.exit(main())
