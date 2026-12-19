# EQ Doctor

A small AI agent that recommends 10-band speaker EQ curves, built for the
DEV **Sentry Agent Tracing Challenge** (entries close Dec 27, 2026,
11:59 PM PST). Describe your speaker and what sounds wrong; the agent
looks up the speaker's physical limits, picks a starting preset, adjusts
it, validates the curve for clipping risk, and hands back a final curve.

Every run is traced with Sentry Agent Tracing:

```
gen_ai.invoke_agent        one span per run
  gen_ai.chat              each model call (manual spans around the
                           Gemini REST calls)
  gen_ai.execute_tool      each tool call, with arguments and result
```

Tools: `speaker_profile`, `lookup_preset`, `compute_curve`
(see `tools.py`). Band layout matches EveryWave:
31, 62, 125, 250, 500, 1k, 2k, 4k, 8k, 16k Hz.

## Run it with no keys (mock mode)

```bash
python3 agent.py --mock "My Soundcore Select 2 sounds muddy in the basement"
```

Mock mode drives the same tool loop with scripted model responses.
Spans are labeled `mock-model` — honestly offline, never faked as real
model calls. No dependencies needed for mock mode.

The live backend calls the Gemini REST API with the Python standard
library only. The google-genai SDK's dependency chain (cryptography,
pydantic-core) needs Rust builds that fail on Android/Termux, where
this agent runs — so the only installed dependency is sentry-sdk
(pure Python), and model-call spans are instrumented by hand.

## Go live (real model + real traces)

1. Install deps:
   ```bash
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```
2. Create the two free accounts and get your values:
   - **Sentry**: sentry.io → free account (Developer plan includes Agent
     Tracing) → create a Python project → copy the DSN.
   - **Gemini**: aistudio.google.com → Get API key (free tier).
3. Copy `.env.example` to `.env` and fill in `SENTRY_DSN` and
   `GEMINI_API_KEY` yourself. `.env` is git-ignored. Never commit it,
   never paste these values in chat.
4. Run:
   ```bash
   .venv/bin/python agent.py "car speakers, bass rattles, vocals buried"
   ```
   Traces appear in Sentry under Explore → Traces and the Agents
   dashboard.

## Challenge checklist

- [ ] Live runs captured in Sentry (latency, tokens, tool calls)
- [ ] One thing that broke + how it was fixed, from the traces
- [ ] Public repo with setup instructions (`.env` excluded)
- [ ] Demo video or working link
- [ ] DEV post with the challenge template + `#sentrychallenge`
- [ ] Submit by Dec 26 (deadline Dec 27, 11:59 PM PST)
