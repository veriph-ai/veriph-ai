"""N3 checkpoint 2: build the speech gate's synthetic control fixtures. macOS only (uses `say`).

    <natives python> -I scripts/make_vad_fixtures.py <empty output dir>

Every fixture is made here, on this machine, from a fixed seed and macOS's own text-to-speech. No
dataset audio is used. Written as 16 kHz mono 16-bit WAV, with a MANIFEST.json of names, levels and
the long file's speech span.

  silence.wav          30 s of digital zero                              -> no_speech
  pink.wav             30 s of pink noise at -20 dBFS RMS                -> no_speech
  hum.wav              30 s of 60 Hz hum (+ 120/180 Hz) at -20 dBFS RMS  -> no_speech
  quiet_speech_NN.wav  ten `say` sentences scaled to -35 dBFS RMS, over
                       pink noise at -60 dBFS RMS, 1 s of noise each side -> speech (>= 9 of 10)
  long.wav             30 min of pink noise at -50 dBFS RMS with ~20 s of
                       `say` speech at -25 dBFS RMS starting at 900.0 s   -> segments cover the speech
"""

import json
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np

SR = 16000
SEED = 20261019
SENTENCES = [
    "The meeting moved to Thursday afternoon.",
    "Please send the revised schedule before noon.",
    "We counted forty boxes in the north warehouse.",
    "The second invoice was paid last month.",
    "Call the front desk when the delivery arrives.",
    "The printer on the third floor is out of paper.",
    "Bring the blue folder to the conference room.",
    "The train leaves at seven fifteen tomorrow.",
    "I left the keys on the kitchen table.",
    "The report needs one more table and a summary.",
]


def dbfs_scale(x: np.ndarray, dbfs: float) -> np.ndarray:
    rms = float(np.sqrt(np.mean(x.astype(np.float64) ** 2)))
    return x * (10 ** (dbfs / 20) / rms)


def pink(n: int, rng: np.random.Generator) -> np.ndarray:
    spec = np.fft.rfft(rng.standard_normal(n))
    f = np.fft.rfftfreq(n, 1 / SR)
    f[0] = f[1]
    return np.fft.irfft(spec / np.sqrt(f), n)


def say(text: str, tmp: Path) -> np.ndarray:
    out = tmp / "say.wav"
    subprocess.run(["/usr/bin/say", "-o", str(out), "--file-format=WAVE", "--data-format=LEI16@16000", text],
                   check=True)
    with wave.open(str(out), "rb") as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, SR)
        return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float64) / 32768.0


def write(path: Path, x: np.ndarray) -> None:
    pcm = np.clip(np.round(x * 32767), -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


def main() -> None:
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=False)
    rng = np.random.default_rng(SEED)
    manifest = {"seed": SEED, "sample_rate": SR, "files": {}}

    def put(name, x, expect, **extra):
        write(out / name, x)
        manifest["files"][name] = dict(expect=expect, duration_s=round(len(x) / SR, 3), **extra)

    n30 = 30 * SR
    put("silence.wav", np.zeros(n30), "no_speech", level="digital zero")
    put("pink.wav", dbfs_scale(pink(n30, rng), -20), "no_speech", level_dbfs_rms=-20)
    t = np.arange(n30) / SR
    hum = np.sin(2 * np.pi * 60 * t) + 0.3 * np.sin(2 * np.pi * 120 * t) + 0.2 * np.sin(2 * np.pi * 180 * t)
    put("hum.wav", dbfs_scale(hum, -20), "no_speech", level_dbfs_rms=-20)

    with tempfile.TemporaryDirectory(dir=out) as td:
        tmp = Path(td)
        for i, s in enumerate(SENTENCES, 1):
            v = dbfs_scale(say(s, tmp), -35)
            pad = SR
            x = dbfs_scale(pink(len(v) + 2 * pad, rng), -60)
            x[pad:pad + len(v)] += v
            put(f"quiet_speech_{i:02d}.wav", x, "speech", speech_dbfs_rms=-35, noise_dbfs_rms=-60,
                speech_span_s=[1.0, round((pad + len(v)) / SR, 3)])

        clips = []
        for s in SENTENCES:
            clips.append(say(s, tmp))
            clips.append(np.zeros(SR // 4))
            if sum(len(c) for c in clips) >= 20 * SR:
                break
        v = dbfs_scale(np.concatenate(clips), -25)
    n = 30 * 60 * SR
    start = 900 * SR
    x = dbfs_scale(pink(n, rng), -50)
    x[start:start + len(v)] += v
    put("long.wav", x, "speech", speech_dbfs_rms=-25, noise_dbfs_rms=-50,
        speech_span_s=[900.0, round((start + len(v)) / SR, 3)])

    (out / "MANIFEST.json").write_text(json.dumps(manifest, indent=1) + "\n")
    print(json.dumps({k: v["duration_s"] for k, v in manifest["files"].items()}))


if __name__ == "__main__":
    main()
