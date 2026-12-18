# Trim evaluation (development only)

Measures how well announcement trimming removes the "tell everyone" prefix, on real
synthesized speech with a known cut point. Not part of the integration.

1. Make a separate Piper environment and voices (outside the repo, e.g. in /tmp):

   ```bash
   uv venv --python 3.12 /tmp/trim-eval/.venv
   uv pip install --python /tmp/trim-eval/.venv/bin/python piper-tts
   cd /tmp/trim-eval
   .venv/bin/python -m piper.download_voices --download-dir voices en_US-lessac-medium en_US-ryan-medium
   ```

2. Build the cases (prefix and message are synthesized separately and joined with no
   pause, with 400 ms or 1000 ms of leading silence and background noise, at 16 kHz):

   ```bash
   cd /tmp/trim-eval && .venv/bin/python <repo>/tools/trim-eval/make_cases.py
   ```

3. Score with the repo's Python (`new` = `find_prefix_end`, `old` = the legacy method):

   ```bash
   <repo>/.venv/bin/python -I <repo>/tools/trim-eval/score.py /tmp/trim-eval new
   ```

Results when v0.2.0 shipped: old 2/20, new 19/20 within -60..+120 ms of the true boundary
(negative = part of the prefix left in). Real recordings from a satellite (the `raw_url`
of a clip from the `get_clips` action) are the better test; add them as cases with a
hand-measured cut point.
