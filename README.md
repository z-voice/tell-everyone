# Z-Voice Tell Everyone

"Tell everyone" announcements **in your own voice**, and "repeat", for any Home Assistant voice
satellite.

Say *"Tell everyone dinner is ready"* to any satellite, and every satellite in the house plays
**your recording**, not a synthetic voice, after a short two-note chime. Mention food and a
dinner triangle rings instead.
Missed it? Say *"Repeat"* and the last announcement plays again, only on the satellite you asked.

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

Or say the phrase on its own (*"Tell everyone"*, *"Make an announcement"*). The satellite asks
*"What's the announcement?"* and keeps listening; your answer is the announcement. Say *"never
mind"* or *"cancel"* to stop.

**Announce to one room**

- *announce to (the) kitchen (that) …*, *broadcast to (the) kitchen …*, *tell (the) kitchen …*

Room names come from your Home Assistant areas and their aliases, and new or renamed areas work
straight away. The announcement plays on every satellite in that area, including the one you spoke
to; the "never announce" and quiet-hours options do not apply, because you asked for the room by
name. *"Announce to the kitchen"* on its own asks *"What's the announcement?"* like the house-wide
version.

**Reply to an announcement**

- *reply (that) …*, *reply with …*, *send a reply …*

The reply plays only on the satellite that sent the latest announcement or reply from another
satellite, so a back-and-forth works. *"Reply"* on its own asks *"What's your reply?"*. Replies are
not announcements: *"repeat"* still plays the last announcement.

**Repeat the last announcement, only on the satellite you asked**

- *repeat*, *repeat that*, *say that again*, *can you repeat that*
- *what did they say*, *what was that (again)*
- *repeat the announcement*, *repeat the last announcement*, *what was the announcement*,
  *play the announcement again*

Ordinary commands spoken in between ("turn on the kitchen light") are skipped.

A repeat always plays on the satellite you asked, even one set to never announce or quiet.

**Chimes:** every announcement and repeat starts with a short two-note chime. Announcements that
mention dinner, lunch, breakfast, supper, brunch, food, eat, eating, pizza, tacos, burgers, pancakes
or meal start with a dinner triangle instead, or with your own sound if you set **Dinner bell
media**.

## Options

Open the integration entry and choose **Configure**.

| Option | Default | What it does |
| --- | --- | --- |
| Cache all voice | Off | Keep every voice command in memory for automations, not just announcements |
| Play on the satellite you spoke to | On | Also play house-wide announcements on the satellite that recorded them |
| Never announce on | *(none)* | Satellites that never play house-wide announcements |
| Quiet satellites / quiet hours | *(none)* / 21:00–07:00 | Satellites that skip house-wide announcements during these hours (the window may cross midnight) |
| Keep clips for (seconds) | 300 | How long recordings stay in memory |
| Minimum / maximum trim (ms) | 450 / 2500 | Where to look for the pause after the wake phrase |
| Fallback trim (ms) | 1000 | How much to cut when no clear pause is found |
| Silence threshold | 450 | Loudness below which audio counts as the pause. Raise it in noisy rooms |
| Chime pitch (Hz) / length (ms) / volume (0–100) | 2150 / 2300 / 75 | The built-in dinner triangle |
| Dinner bell media | *(empty)* | A media ID or URL to play instead of the built-in dinner triangle |

## For automations

Announcements are kept for the clip lifetime, and so is every other voice command when **Cache all
voice** is on, so automations can find and replay what was said. The **Z-Voice Tell Everyone: Get
clips** action (`z_voice_tell_everyone.get_clips`) returns them newest first. It is admin-only:
automations can use it, but scripts started by non-admin users cannot.

Optional fields:

| Field | What it does |
| --- | --- |
| `search` | Words that must all appear in the text, in any order, ignoring case |
| `announcements_only` | Only return announcements |
| `limit` | Return at most this many clips (1–100) |

It returns:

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

Example: play the latest clip that mentions "garage door" on a speaker.

```yaml
sequence:
  - action: z_voice_tell_everyone.get_clips
    data:
      search: garage door
      limit: 1
    response_variable: result
  - condition: "{{ result.clips | count > 0 }}"
  - action: media_player.play_media
    target:
      entity_id: media_player.kitchen
    data:
      media_content_id: "{{ result.clips[0].url }}"
      media_content_type: music
```

## Privacy

- Recordings live only in memory, never on disk, and are gone after the clip lifetime or a restart.
- By default only announcements are kept; other voice commands are dropped as soon as they are
  transcribed (see **Cache all voice**).
- Clip URLs are long random links that expire with the clip. They answer only at Home Assistant's
  internal URL (**Settings > System > Network**) and only to devices on your local network; a
  request through your external or cloud address gets "not found".
- Satellites fetch clips over plain HTTP on your network, so anyone on your network who has a link
  can play that clip until it expires.
- Listing clips (**Get clips**) is admin-only.

## Limits

- If two people talk to two different satellites at the same moment with identical words, the
  wrong recording can be matched. Very unlikely at home.
- After *"What's the announcement?"*, the next thing said to any satellite within 15 seconds is
  taken as the announcement, because speech-to-text cannot tell which satellite is speaking.
- Only a real Home Assistant with real satellites proves the audio path; the test suite covers the
  logic.

---

Not affiliated with or endorsed by Amazon. "Echo" is mentioned only to describe compatibility.
MIT licensed.
