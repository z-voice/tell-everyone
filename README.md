# Z-Voice Tell Everyone

"Tell everyone" announcements **in your own voice**, and "repeat", for any Home Assistant voice
satellite.

Say *"Tell everyone dinner is ready"* to any satellite, and every satellite in the house plays
**your recording**, not a synthetic voice, after a short two-note chime. Mention food and a
dinner triangle rings instead.
Missed it? Say *"Repeat"* and the last announcement plays again on the satellite you are talking
to.

- Works with any Assist satellite (Voice PE, ESP32 satellites, Echo devices running
  echo-dot-assist, phones, ...).
- Pure Home Assistant integration: no add-on, no extra ports, no tokens.
- Audio stays in memory only and expires after 5 minutes (configurable). Nothing is written to
  disk.

## Installation

Home Assistant 2026.10 or newer.

1. **Settings → Marketplace**, add a custom repository:
   `https://github.com/z-voice/tell-everyone` (type: Integration), then **Install**.
2. Restart Home Assistant.

## Setup

1. **Settings → Devices & services → Add integration → Z-Voice Tell Everyone.**
2. Pick the speech-to-text entity you already use, for example `onnx-asr` or `faster-whisper`.
   This creates a new speech-to-text entity, for example **onnx-asr (Tell Everyone)**.
   Add the integration again for each other speech-to-text service you want to wrap.
3. **Settings → Voice assistants**, open your assistant and set **Speech-to-text** to the
   "(Tell Everyone)" entity. Transcription is unchanged: the audio goes straight to the real
   entity.

Satellites fetch clips from Home Assistant's **local URL**. If announcements stay silent, set an
internal URL under **Settings → System → Network**.

## Voice commands

The commands work with Home Assistant's built-in conversation agent ("Home Assistant"), or with an
AI agent that has "Prefer handling commands locally" turned on.

**Announce to every satellite**

- *announce …*, *announce that …*, *announce to everyone (that) …*
- *broadcast …*, *broadcast that …*, *broadcast to everyone (that) …*
- *tell everyone (that) …*, *tell everybody (that) …*
- *make an announcement (that) …*

The wake phrase is trimmed off the front of the recording, so people hear only your message.

**Repeat the last announcement on the satellite you are talking to**

- *repeat*, *repeat that*, *say that again*, *can you repeat that*
- *what did they say*, *what was that (again)*
- *repeat the announcement*, *repeat the last announcement*, *what was the announcement*,
  *play the announcement again*

Ordinary commands spoken in between ("turn on the kitchen light") are skipped.

**Chimes:** every announcement and repeat starts with a short two-note chime. Announcements that
mention dinner, lunch, breakfast, supper, brunch, food, eat, eating, pizza, tacos, burgers, pancakes
or meal start with a dinner triangle instead, or with your own sound if you set **Dinner bell
media**.

## Options

Open the integration entry and choose **Configure**.

| Option | Default | What it does |
| --- | --- | --- |
| Keep clips for (seconds) | 300 | How long recordings stay in memory |
| Minimum / maximum trim (ms) | 450 / 2500 | Where to look for the pause after the wake phrase |
| Fallback trim (ms) | 1000 | How much to cut when no clear pause is found |
| Silence threshold | 450 | Loudness below which audio counts as the pause. Raise it in noisy rooms |
| Chime pitch (Hz) / length (ms) / volume (0–100) | 2150 / 2300 / 75 | The built-in dinner triangle |
| Dinner bell media | *(empty)* | A media ID or URL to play instead of the built-in dinner triangle |

## For automations

Every utterance is kept for the clip lifetime, so automations can find and replay what was said.
The **Z-Voice Tell Everyone: Get clips** action (`z_voice_tell_everyone.get_clips`) returns:

```yaml
clips:
  - id: "Xb3…"
    text: "Tell everyone dinner is ready"
    is_announce: true
    has_food: true
    age_seconds: 12
    created: "2026-12-18T18:02:11+00:00"
    url: "http://192.168.1.52:8123/api/z_voice_tell_everyone/clip/Xb3….wav"
    fx_url: "http://192.168.1.52:8123/api/z_voice_tell_everyone/clip/Xb3…_fx.wav"
```

Example: play the latest clip that mentions "garage" on a speaker.

```yaml
sequence:
  - action: z_voice_tell_everyone.get_clips
    response_variable: result
  - variables:
      match: "{{ result.clips | selectattr('text', 'search', 'garage', ignorecase=True) | list | first }}"
  - condition: "{{ match is defined and match }}"
  - action: media_player.play_media
    target:
      entity_id: media_player.kitchen
    data:
      media_content_id: "{{ match.url }}"
      media_content_type: music
```

## Privacy

Clip URLs are long random links that expire with the clip; anyone on your network who has a link
can play that clip until it expires. Recordings never leave memory and are gone after a restart.

## Limits

- If two people talk to two different satellites at the same moment with identical words, the
  wrong recording can be matched. Very unlikely at home.
- Only a real Home Assistant with real satellites proves the audio path; the test suite covers the
  logic.

---

Not affiliated with or endorsed by Amazon. "Echo" is mentioned only to describe compatibility.
MIT licensed.
