"""Usage: score.py <cases dir> <old|new>, run with the repo .venv python and -I.

Prints the cut error per case (negative = part of the prefix left in).
"""

import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from custom_components.z_voice_tell_everyone import audio
from custom_components.z_voice_tell_everyone.const import ANNOUNCE_RE

d = pathlib.Path(sys.argv[1])
mode = sys.argv[2]
errs = []
for c in json.load(open(d / "cases.json")):
    pcm = (d / c["file"]).read_bytes()
    if mode == "old":
        cut = audio.detect_smart_offset(pcm, 16000, 2, 1, {})
    else:
        prefix = ANNOUNCE_RE.match(c["text"]).group(0)
        cut = audio.find_prefix_end(pcm, 16000, 2, 1, c["text"], prefix, {})
    err = cut / 32 - c["true_cut_ms"]
    errs.append(err)
    print(
        f"{c['voice']:6} lead {c['lead_ms']:4}  {c['prefix']:28} "
        f"true {c['true_cut_ms']:6.0f} ms  cut {cut / 32:6.0f} ms  error {err:+5.0f} ms"
    )
ok = sum(1 for e in errs if -60 <= e <= 120)
print(f"within -60..+120 ms: {ok}/{len(errs)}")
