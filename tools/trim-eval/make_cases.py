"""Build 16 kHz test clips: [lead silence+noise][prefix][message][tail], record the true cut."""

import json
import subprocess
import sys
import wave

import numpy as np

cases = [
    ("tell everyone", "dinner is ready"),
    ("broadcast to everyone that", "the car is here"),
    ("announce", "we are leaving in five minutes"),
    ("tell everybody that", "grandma is here"),
    ("make an announcement", "pizza is here"),
]


def synth(voice, text):
    out = f"_tmp_{voice}.wav"
    subprocess.run(
        [sys.executable, "-m", "piper", "-m", f"voices/en_US-{voice}-medium.onnx", "-f", out],
        input=text.encode(),
        check=True,
        capture_output=True,
    )
    w = wave.open(out)
    a = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float64)
    r = w.getframerate()
    t = np.arange(0, len(a) / r, 1 / 16000)
    a = np.interp(t, np.arange(len(a)) / r, a)
    nz = np.where(np.abs(a) > 300)[0]  # drop Piper's own edge silence
    return a[nz[0] : nz[-1] + 1]


meta = []
rng = np.random.default_rng(1)
for voice in ("lessac", "ryan"):
    for lead_ms in (400, 1000):
        for prefix, msg in cases:
            p, m = synth(voice, prefix), synth(voice, msg)
            lead = np.zeros(16 * lead_ms)
            tail = np.zeros(16 * 300)
            sig = np.concatenate([lead, p, m, tail])
            sig = sig + rng.normal(0, 80, len(sig))
            pcm = np.clip(sig, -32768, 32767).astype("<i2").tobytes()
            name = f"{voice}_{lead_ms}_{prefix.replace(' ', '_')}.pcm"
            open(name, "wb").write(pcm)
            meta.append(
                {
                    "file": name,
                    "text": f"{prefix} {msg}",
                    "prefix": prefix,
                    "true_cut_ms": (len(lead) + len(p)) / 16,
                    "voice": voice,
                    "lead_ms": lead_ms,
                }
            )
json.dump(meta, open("cases.json", "w"), indent=1)
print(len(meta), "cases")
