# CLAUDE.md — Z-Voice Tell Everyone (Home Assistant custom integration)

Instructions for Claude Code. OpenCode follows `AGENTS.md`; both files describe the same project rules.

## Project

A pure-Python Home Assistant custom integration, installed from the Home Assistant Marketplace
(HACS became the built-in Marketplace in HA 2026.11). Domain `z_voice_tell_everyone`, shown as
"Z-Voice Tell Everyone". It works with any Assist voice satellite.

- A config entry wraps one existing speech-to-text entity (for example `stt.onnx_asr`) and creates
  a new STT entity "<name> (Tell Everyone)". The user picks that entity in their voice assistant.
- The wrapper streams audio straight to the wrapped entity inside Home Assistant (no ports, no
  Supervisor) and keeps every utterance in RAM for `ttl_seconds` with its transcript.
- "Tell everyone …" / "announce …" and "repeat" are registered as conversation trigger sentences.
  The trigger knows the satellite that spoke, plays the speaker's own recorded voice on every
  satellite (dinner chime first for food words), and gives a spoken reply.
- Clips are served by a Home Assistant HTTP view at an unguessable, expiring URL (the TTS proxy
  pattern). Automations list clips with the `z_voice_tell_everyone.get_clips` action.

Predecessor: the Rust add-on in `JonoPorter/wyoming-voice-cache-addon` (same behaviour, Wyoming
ports). Port its audio logic (trimming, chime, food words) rather than reinventing it.

## Where things are

- `custom_components/z_voice_tell_everyone/` — the integration (manifest, config flow, STT entity,
  triggers, clip store, audio, HTTP view, services, `brand/icon.png`).
- `tests/` — pytest with `pytest-homeassistant-custom-component`.
- `hacs.json`, `README.md` — required by the Marketplace at the repo root.
- `.github/workflows/validate.yaml` — hassfest and the HACS action, as the catalog requires.
- `scripts/verify.sh` — the check every change must pass.
- `.venv/` — project Python 3.14 (created with `uv`), gitignored, with `pyright` as a dev-only tool
  (`uv pip install --python .venv/bin/python pyright`). Never install into system Python.

## Role split (minimise Claude usage)

1. Claude is a **light orchestrator**: design calls, task prompts, review, all Git writes.
   OpenCode (`opencode run`, default model from `~/.config/opencode/opencode.json`; never pass
   `--model`) does the coding: implementation, tests, verification, routine debugging and retries.
2. Delegate **whole, self-contained tasks**, kept small (1-3 related changes, explicit completion
   criteria), one after another. Check `git status` and the reply between runs.
3. **Edit directly** only for tiny fixes (a few lines) or docs.

## Delegating to OpenCode

```bash
cd "$(git rev-parse --show-toplevel)" && opencode run "<task prompt>"
```

- Run it from this repo's root so OpenCode reads this repo's `AGENTS.md`.
- Every prompt states the goal, files, expected behaviour and tests, and the constraints: follow
  `AGENTS.md`; no Git writes; no edits outside the repo; no new requirements; preserve behaviour
  beyond the task; fix your own errors; finish with `scripts/verify.sh` and paste its result.
- After each run: read the reply, `git status` and the **full** `git diff`, re-run
  `scripts/verify.sh`. Reject changes beyond the task, weakened tests, or new dependencies.

## Verification

`scripts/verify.sh` runs: JSON validity and key order of `manifest.json`/`hacs.json`, `ruff check`,
`ruff format --check`, `pyright` (strict on `custom_components/`, basic on `tests/`), and `pytest`. It prints `VERIFY: ALL PASS` or `VERIFY: FAILED (<steps>)`.
hassfest and the HACS action run on GitHub on every push (`.github/workflows/validate.yaml`);
check them with `gh run list` once the Claude GitHub app or a token covers this repo.

Only a real Home Assistant with real satellites proves the voice path. Say plainly what was only
unit-tested.

## Typing rules (mandatory)

The same rules as in `AGENTS.md`. Follow them in direct edits, check them when reviewing every
OpenCode diff, and state them in every OpenCode task prompt.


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

## Git workflow

- Claude makes all Git writes; OpenCode makes none.
- Default branch `main`. Pushes use this repo's own deploy key
  (`~/.ssh/forge_z_voice_tell_everyone`, set in this repo's `core.sshCommand`).
- A Marketplace update needs a **published GitHub release** whose tag equals `version` in
  `manifest.json`. Create releases only when the user asks for one.
- Never force-push, rewrite published history, run `reset --hard` or `clean`, or discard changes you
  did not make.

## Rules

- **Dependencies:** only what Home Assistant already ships (Pillow, numpy are available). No
  `requirements` in the manifest unless the user agrees.
- **Internal APIs:** the trigger sentences use `conversation.agent_manager.get_agent_manager(hass)
  .register_trigger(...)`, the same call HA's own sentence triggers use. Keep every such use in one
  module so an HA change is a one-file fix.
- **Names:** never use Amazon trademarks (Alexa, Echo) in names; describing compatibility in the
  README is fine.
- **Credentials:** never print or quote tokens or keys. Do not read `~/.config/opencode/`,
  `~/.local/share/opencode/`, `~/.config/gh/hosts.yml` or `~/.claude/`.
- **Scope:** no edits outside this repo; no `sudo`.
