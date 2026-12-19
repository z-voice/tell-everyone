# AGENTS.md — Z-Voice Tell Everyone (Home Assistant custom integration)

Instructions for OpenCode. You implement the task Claude gives you; Claude reviews every line of
your diff and re-runs `scripts/verify.sh`. Do exactly the task described, nothing broader.

## Where you are

- Work only inside the current Git working tree (`git rev-parse --show-toplevel`).
- A pure-Python Home Assistant custom integration, domain `z_voice_tell_everyone`, installed from
  the Home Assistant Marketplace. It wraps an existing speech-to-text entity, keeps every utterance
  in RAM, and turns "tell everyone …" and "repeat" into voice commands that play the speaker's own
  recorded voice on Assist satellites.
- Python: use `.venv/bin/python` (Python 3.14, Home Assistant and its test tools installed). Never
  use system `python3` or `pip install` anything.

## Project layout

- `custom_components/z_voice_tell_everyone/` — `manifest.json`, `__init__.py`, `config_flow.py`,
  `const.py`, `stt.py` (wrapper entity), `clips.py` (RAM clip store), `audio.py` (trim, chime, WAV),
  `triggers.py` (sentence triggers and playback), `http.py` (clip view), `services.yaml`,
  `strings.json`, `translations/en.json`, `brand/icon.png`. Files appear as tasks create them.
- `tests/` — pytest using `pytest-homeassistant-custom-component` (`hass` fixture,
  `MockConfigEntry`, `enable_custom_integrations`).

## Before you change anything

Read the files you are changing in full and match their style. Read the Home Assistant source in
`.venv/lib/python3.14/site-packages/homeassistant/` for any HA API you use instead of guessing.

## Coding rules

- Async everywhere; no blocking I/O in the event loop. Follow the typing rules below.
- Only libraries Home Assistant already ships. Do not add `requirements` to `manifest.json`.
- Keep `manifest.json` keys sorted: `domain`, `name`, then alphabetical.
- Every user-visible string goes through `strings.json` / `translations/en.json`.
- Never write clips to disk. Clips live only in memory and expire.
- Add or update tests for every behaviour you add or change. Tests must not need the network or
  real hardware. Never delete, skip, or weaken existing tests.
- Do not rename or move files unless the task says so. Do not touch unrelated files.

## Typing rules (mandatory)

- All Python in `custom_components/` must pass `pyright` in **strict** mode with zero errors or
  warnings; `tests/` must pass `pyright` in basic mode. `pyrightconfig.json` sets this, and
  `scripts/verify.sh` runs `.venv/bin/pyright`.
- Annotate every function parameter and return type, every class attribute, and every module-level
  variable. Annotate a local variable whenever pyright cannot infer an exact type for it.
- Never use `Any`, `cast()`, `# type: ignore` or `# pyright: ignore` unless it is strictly
  unavoidable; then add a comment on the same or previous line saying why (usually: Home
  Assistant's own type is partially unknown). Use a rule-specific form,
  `# pyright: ignore[ruleName]`, never a bare one.
- Type every external data boundary (service call data and responses, config entry options,
  JSON, HTTP requests, transcripts from the wrapped entity) with Home Assistant's own types and
  schemas (`probatio`/`cv` schemas, `ServiceResponse`, `HassKey` for `hass.data`,
  `ConfigEntry[...]` for runtime data) plus `dataclass`/`TypedDict` for our own shapes. Do not
  use pydantic: Home Assistant does not ship it, and the integration may not add requirements.
- Before finishing any coding task, run `scripts/verify.sh` and fix every pyright error it reports.

## Git

Make **no Git writes** (no add, commit, branch, stash, reset, checkout). Claude does all Git.
Read-only Git (`status`, `diff`, `log`) is fine.

## Forbidden

- Never read, print, or write credentials or tokens (`~/.config/opencode/`,
  `~/.local/share/opencode/`, `~/.config/gh/`, `~/.claude/`, `.env` files).
- No edits outside the working tree. No `sudo`. No network installs.

## Verifying

Before reporting done, run from the repo root:

```bash
scripts/verify.sh
```

It checks `manifest.json`/`hacs.json`, runs `ruff check`, `ruff format --check`, `pyright` and
`pytest`, and prints `VERIFY: ALL PASS` or `VERIFY: FAILED (<steps>)`. Run `.venv/bin/ruff format` before it.
Do not edit `scripts/verify.sh` to make a check pass; report the failure instead.

## When you finish

Reply with: the files you changed, a short description of each, tests added, the `PASS:`/`FAIL:`
and `VERIFY:` lines, and anything you could not complete or were unsure about.
