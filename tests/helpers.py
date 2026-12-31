"""テストで使う、作り物の台本と声。"""
import math
import subprocess
import sys
import wave
from array import array
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.dont_write_bytecode = True

HEAD = """# 深海に沈めたカップ

- 形式: 本編 16:9
- 目標の長さ: {goal}
- 約束: 水圧の強さが、カップの大きさで分かる
- 始まり: 1-1
- 見せ場: 1-2
- 答え: 1-2
- 場所: A 海の中
- 新しく作る物: カップ
{extra}
## 1. なぜ、縮んだのか

### 1-1

- 場所: A
- 画面: 普通のカップ→親指ほどに縮む
- カメラ: 寄り
- ナレーション:
  - {first}
- 3D: 手間B。カップは新しく作る
- 出典: S1

### 1-2

- 場所: A
- 画面: 1万mの底に、小さなカップが着く→砂が舞う
- カメラ: 引き
- ナレーション:
  - でも、空気が抜けただけです。
- 3D: 手間A。
- 出典: S2

## 出典

| 番号 | 台本で言うこと | 根拠（題名とリンク） | 種類 | 見た日 |
|---|---|---|---|---|
| S1 | カップは縮む | {proof} | 観測 | 2026-01-10 |
| S2 | 空気が抜ける | [海洋の研究所](https://example.com/2) | {kind} | 2026-01-10 |
"""


def script_text(first="なぜ、縮んだのでしょうか。", extra="", goal="9秒", proof="[研究所](https://example.com/1)", kind="観測"):
    return HEAD.format(first=first, extra=extra, goal=goal, proof=proof, kind=kind)


def run(name, *args, cwd=None):
    """道具を、利用者と同じようにコマンドとして動かす。"""
    return subprocess.run([sys.executable, "-B", str(SCRIPTS / name), *map(str, args)], capture_output=True, text=True,
                          encoding="utf-8", cwd=cwd, env={"PYTHONIOENCODING": "utf-8", "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"})


def make_voice(path, before, sound, after, rate=16000, channels=1, width=2):
    """無音、音、無音の順に並んだWAVを作る（秒）。"""
    tone = [int(9000 * math.sin(2 * math.pi * 220 * i / rate)) for i in range(round(rate * sound))]
    values = array("h", (x for v in [0] * round(rate * before) + tone + [0] * round(rate * after) for x in [v] * channels))
    data = values.tobytes()
    if width == 3:
        data = b"".join(b"\0" + data[i:i + 2] for i in range(0, len(data), 2))
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(width)
        handle.setframerate(rate)
        handle.writeframes(data)
