#!/usr/bin/env python3
"""EQ Doctor — a small AI agent that recommends speaker EQ curves.

Built for the DEV Sentry Agent Tracing Challenge (Dec 2026). The agent
loop is hand-rolled on purpose so every step shows up in Sentry traces:

    gen_ai.invoke_agent          (one span per run)
      gen_ai.chat                (each model call; manual spans around
                                  the Gemini REST calls, labeled
                                  "mock-model" when offline)
      gen_ai.execute_tool        (each tool call, with input/output)

Backends:
  live  Google Gemini via its REST API (stdlib only — the SDK's
        native deps don't build on Android/Termux). Needs GEMINI_API_KEY.
  mock  Scripted model responses that drive the same tool loop with no
        key and no network. Spans are labeled mock-model — never faked
        as real model calls. Used automatically when no key is present.

Config comes from a local .env file (git-ignored, never committed):
  SENTRY_DSN=       your Sentry project DSN (free Developer plan works)
  GEMINI_API_KEY=   free key from Google AI Studio
See README.md. Keys are entered by the owner, never pasted in chat.
"""

import argparse
import json
import os
import sys
import time
import uuid
from contextlib import contextmanager

from tools import TOOL_FUNCTIONS

AGENT_NAME = "eq-doctor"
MODEL = "gemini-3.5-flash-lite"  # 2.5-flash retired for new keys (404, Dec 2026)
MAX_TURNS = 8

SYSTEM_PROMPT = """You are EQ Doctor, an agent that recommends 10-band EQ \
curves for speakers (31 Hz to 16 kHz, dB). The user describes their \
speaker, room, and what sounds wrong. Always: 1) call speaker_profile, \
2) call lookup_preset for a starting curve, 3) adjust the bands for the \
complaint and the speaker's limits, 4) call compute_curve to validate. \
Then give the final curve as a compact list and one or two sentences on \
why. Powerful, clear, precise sound: intense bass that stays clean, \
never loose rattling. Never boost deep bass past what the speaker can \
physically reproduce."""


# ---------------------------------------------------------------- config

def load_env(path=".env"):
    """Minimal .env loader: KEY=value lines, no shell expansion."""
    here = os.path.dirname(os.path.abspath(__file__))
    env_path = os.path.join(here, path)
    if os.path.exists(env_path):
        with open(env_path) as fh:
            for line in fh:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, _, value = line.partition("=")
                    os.environ.setdefault(key.strip(), value.strip())


# ---------------------------------------------------------------- sentry

try:
    import sentry_sdk
    HAVE_SENTRY = True
except ImportError:
    sentry_sdk = None
    HAVE_SENTRY = False


def init_sentry():
    """Init Sentry if a DSN is configured. Returns True if tracing live."""
    dsn = os.environ.get("SENTRY_DSN", "").strip()
    if not HAVE_SENTRY or not dsn:
        return False
    integrations = []  # manual gen_ai spans; no SDK integration needed
    sentry_sdk.init(
        dsn=dsn,
        traces_sample_rate=1.0,  # challenge/demo: capture every run
        # Record prompts/outputs for the write-up (SDK 3.x spelling;
        # these default to True, stated explicitly for clarity).
        data_collection={"gen_ai": {"inputs": True, "outputs": True}},
        integrations=integrations,
    )
    return True


@contextmanager
def span(op, name, **attributes):
    """A Sentry span if tracing is live, else a no-op with the same shape.

    sentry-sdk 3.x: start_span(name, attributes={"sentry.op": op, ...})
    and span.set_attribute(key, value).
    """
    if HAVE_SENTRY and sentry_sdk.get_client().is_active():
        attrs = {"sentry.op": op, **attributes}
        with sentry_sdk.start_span(name=name, attributes=attrs) as sp:
            yield sp
    else:
        yield _NullSpan()


class _NullSpan:
    def set_attribute(self, *args, **kwargs):
        pass


def run_tool(name, args):
    """Execute one tool inside a gen_ai.execute_tool span."""
    with span("gen_ai.execute_tool", f"execute_tool {name}",
              **{"gen_ai.tool.name": name,
                 "gen_ai.tool.call.arguments": json.dumps(args)}) as sp:
        started = time.perf_counter()
        try:
            result = TOOL_FUNCTIONS[name](**args)
        except Exception as exc:  # tool errors go back to the model
            result = {"error": f"{type(exc).__name__}: {exc}"}
        elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
        sp.set_attribute("gen_ai.tool.call.result", json.dumps(result))
        sp.set_attribute("tool.duration_ms", elapsed_ms)
    print(f"  [tool] {name}({json.dumps(args)}) -> "
          f"{json.dumps(result)[:160]}  ({elapsed_ms} ms)")
    return result


# ---------------------------------------------------------------- mock

class MockBackend:
    """Scripted 'model' that drives the real tool loop offline.

    Keyword-matches the complaint to pick a speaker/preset, then does
    the same 3-tool dance the live model is prompted to do. Every span
    is labeled mock-model with estimated token counts.
    """

    name = "mock-model"

    def run(self, request):
        text = request.lower()
        speaker = ("soundcore select 2" if "soundcore" in text else
                   "car speakers" if "car" in text else
                   "earbuds" if "earbud" in text else
                   "tv speakers" if "tv" in text else
                   "generic bluetooth speaker")
        preset = ("mud-cutter" if any(w in text for w in
                                      ("mud", "muffled", "boxy")) else
                  "bass-boost" if "bass" in text else
                  "vocal-clarity" if any(w in text for w in
                                         ("vocal", "voice", "dialogue")) else
                  "party")

        profile = self._turn(request, "speaker_profile",
                             {"name": speaker})
        start = self._turn(request, "lookup_preset", {"name": preset})
        bands = dict(start.get("bands_db", {}))
        # Respect the speaker's physical bass floor.
        floor = profile.get("bass_floor_hz", 80)
        for freq in (31, 62):
            if freq < floor and str(freq) in bands:
                bands[str(freq)] = min(bands[str(freq)], 2)
        checked = self._turn(request, "compute_curve",
                             {"bands_db": bands, "headroom_db": 3.0})
        curve = checked["final_curve_db"]
        pretty = "  ".join(f"{f}Hz {v:+.0f}" for f, v in curve.items())
        return (f"Try this curve for your {profile['speaker']} "
                f"(from the {preset} preset, preamp "
                f"{checked['recommended_preamp_db']:.0f} dB, "
                f"clipping risk {checked['clipping_risk']}):\n  {pretty}\n"
                f"{profile['notes']}")

    def _turn(self, request, tool, args):
        with span("gen_ai.chat", f"chat {self.name}",
                  **{"gen_ai.request.model": self.name,
                     "gen_ai.usage.input_tokens": len(request) // 4,
                     "gen_ai.usage.output_tokens": 40}):
            time.sleep(0.05)  # stand-in for model latency, labeled mock
        return run_tool(tool, args)


# ---------------------------------------------------------------- live

class GeminiBackend:
    """Real model loop over the Gemini REST API (stdlib urllib only).

    Why not the google-genai SDK? Its dependency chain (cryptography,
    pydantic-core) needs Rust builds that fail on Android/Termux, where
    this agent runs. REST + manual gen_ai.chat spans gives the same
    traces with zero native dependencies. Tool executions get their own
    gen_ai.execute_tool spans via run_tool().
    """

    name = MODEL
    ENDPOINT = ("https://generativelanguage.googleapis.com/v1beta/"
                f"models/{MODEL}:generateContent")

    DECLARATIONS = [
        {"name": "speaker_profile",
         "description": "Look up what a speaker can physically "
                        "reproduce (bass floor, driver, notes).",
         "parameters": {"type": "OBJECT",
                        "properties": {"name": {"type": "STRING"}},
                        "required": ["name"]}},
        {"name": "lookup_preset",
         "description": "Get a named starting EQ curve. Presets: flat, "
                        "bass-boost, vocal-clarity, mud-cutter, "
                        "night-mode, party, podcast.",
         "parameters": {"type": "OBJECT",
                        "properties": {"name": {"type": "STRING"}},
                        "required": ["name"]}},
        {"name": "compute_curve",
         "description": "Validate a 10-band curve (freq Hz -> dB): "
                        "clamp, apply headroom, report clipping risk.",
         "parameters": {"type": "OBJECT",
                        "properties": {
                            "bands_db": {"type": "OBJECT",
                                         "description":
                                             "Map of frequency Hz (as "
                                             "string) to gain dB."},
                            "headroom_db": {"type": "NUMBER"}},
                        "required": ["bands_db"]}},
    ]

    def __init__(self, api_key):
        self.api_key = api_key

    def _call_model(self, contents):
        import urllib.request
        import urllib.error
        body = {
            "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": contents,
            "tools": [{"functionDeclarations": self.DECLARATIONS}],
        }
        request = urllib.request.Request(
            self.ENDPOINT,
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json",
                     "x-goog-api-key": self.api_key},
            method="POST",
        )
        with span("gen_ai.chat", f"chat {MODEL}",
                  **{"gen_ai.request.model": MODEL}) as sp:
            started = time.perf_counter()
            try:
                with urllib.request.urlopen(request, timeout=60) as resp:
                    payload = json.loads(resp.read().decode())
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode(errors="replace")[:300]
                sp.set_attribute("gen_ai.response.finish_reasons",
                                 [f"http_{exc.code}"])
                raise RuntimeError(
                    f"Gemini API HTTP {exc.code}: {detail}") from exc
            usage = payload.get("usageMetadata", {})
            sp.set_attribute("gen_ai.usage.input_tokens",
                             usage.get("promptTokenCount", 0))
            sp.set_attribute("gen_ai.usage.output_tokens",
                             usage.get("candidatesTokenCount", 0))
            sp.set_attribute("model.duration_ms",
                             round((time.perf_counter() - started) * 1000))
        print(f"  [model] {MODEL} tokens in="
              f"{usage.get('promptTokenCount', '?')} out="
              f"{usage.get('candidatesTokenCount', '?')}")
        return payload

    def run(self, request):
        contents = [{"role": "user", "parts": [{"text": request}]}]
        for _ in range(MAX_TURNS):
            payload = self._call_model(contents)
            candidate = (payload.get("candidates") or [{}])[0]
            content = candidate.get("content", {})
            parts = content.get("parts", [])
            calls = [p["functionCall"] for p in parts
                     if "functionCall" in p]
            if not calls:
                text = "".join(p.get("text", "") for p in parts)
                return text or "(model returned no text)"
            # Echo the model turn back exactly, then answer each call.
            contents.append(content)
            response_parts = []
            for call in calls:
                result = run_tool(call["name"], call.get("args") or {})
                response_parts.append({"functionResponse": {
                    "name": call["name"],
                    "response": {"result": result},
                }})
            contents.append({"role": "user", "parts": response_parts})
        return "(agent hit the turn limit without a final answer)"


# ---------------------------------------------------------------- main

def main(argv=None):
    parser = argparse.ArgumentParser(description="EQ Doctor agent")
    parser.add_argument("request", nargs="*",
                        help="describe your speaker and what sounds wrong")
    parser.add_argument("--mock", action="store_true",
                        help="force the offline mock backend")
    args = parser.parse_args(argv)

    load_env()
    tracing = init_sentry()
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    use_mock = args.mock or not api_key
    backend = MockBackend() if use_mock else GeminiBackend(api_key)

    request = " ".join(args.request) or \
        "My Soundcore Select 2 sounds muddy in the basement"
    conversation_id = uuid.uuid4().hex[:12]

    print(f"EQ Doctor | backend={backend.name} | "
          f"sentry={'live' if tracing else 'off (no DSN)'}")
    print(f"Request: {request}\n")

    with span("gen_ai.invoke_agent", f"invoke_agent {AGENT_NAME}",
              **{"gen_ai.agent.name": AGENT_NAME,
                 "gen_ai.conversation.id": conversation_id,
                 "gen_ai.request.model": backend.name}):
        answer = backend.run(request)

    print(f"\n{answer}")
    if HAVE_SENTRY:
        sentry_sdk.flush(timeout=5)
    return 0


if __name__ == "__main__":
    sys.exit(main())
