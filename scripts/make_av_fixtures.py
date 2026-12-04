"""N3 checkpoint 3: build the transcription route's synthetic fixtures. macOS only (uses `say`).

    <natives python> -I scripts/make_av_fixtures.py <ffmpeg> <empty output dir>

Every fixture is made here, from macOS's own text-to-speech, ffmpeg's built-in test sources and a
fixed seed. No dataset audio is used. The ffmpeg named here only BUILDS fixtures.

  speech.wav      the known sentence, 44.1 kHz stereo (so extraction must resample and downmix)
  speech.mp4      the same sentence as AAC beside an H.264 picture, moov at the front
  two_audio.mp4   speech.mp4 plus a second, silent audio stream     -> speech; 2 audio streams counted
  silence.wav     30 s of digital zero, 44.1 kHz stereo           -> no_speech, nothing transcribed
  video_only.mp4  an H.264 picture with no audio stream           -> refused: no audio stream
  truncated.mp4   speech.mp4 cut to 60 % of its bytes             -> refused, no hang
  not_media.mp4   4 KiB of random bytes named .mp4                -> refused
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

SENTENCE = "The committee approved the budget on Tuesday."
SEED = 20261019


def main() -> None:
    ffmpeg, out = sys.argv[1], Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=False)

    def ff(*args):
        subprocess.run([ffmpeg, "-nostdin", "-hide_banner", "-v", "error", *args], check=True)

    with tempfile.TemporaryDirectory(dir=out) as td:
        aiff = Path(td) / "say.aiff"
        subprocess.run(["/usr/bin/say", "-o", str(aiff), SENTENCE], check=True)
        ff("-i", str(aiff), "-af", "apad=pad_dur=1,adelay=1000:all=1", "-ac", "2", "-ar", "44100",
           "-c:a", "pcm_s16le", str(out / "speech.wav"))
        ff("-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25", "-i", str(out / "speech.wav"),
           "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k",
           "-movflags", "+faststart", str(out / "speech.mp4"))
    ff("-i", str(out / "speech.mp4"), "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-map", "0:v",
       "-map", "0:a", "-map", "1:a", "-shortest", "-c:v", "copy", "-c:a", "aac", "-movflags", "+faststart",
       str(out / "two_audio.mp4"))
    ff("-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", "30", "-c:a", "pcm_s16le", str(out / "silence.wav"))
    ff("-f", "lavfi", "-i", "testsrc2=size=320x240:rate=25", "-t", "5", "-c:v", "libx264", "-pix_fmt", "yuv420p",
       str(out / "video_only.mp4"))
    whole = (out / "speech.mp4").read_bytes()
    (out / "truncated.mp4").write_bytes(whole[: int(len(whole) * 0.6)])
    (out / "not_media.mp4").write_bytes(np.random.default_rng(SEED).bytes(4096))
    (out / "MANIFEST.json").write_text(json.dumps({"sentence": SENTENCE, "seed": SEED,
                                                   "files": sorted(p.name for p in out.iterdir())}, indent=1) + "\n")


if __name__ == "__main__":
    main()
