# NINA

A realtime voice AI assistant built on [LiveKit Agents](https://docs.livekit.io/agents/).
You talk, she answers out loud, and she can look things up and remember what you
tell her between conversations.

Speech-to-speech through Gemini Live by default, with a swappable STT → LLM → TTS
pipeline as an alternative. Configuration is validated up front, tools fail into
a sentence instead of a stack trace, and the whole thing is covered by a test
suite that needs no network and no API keys.

---

## Quick start

```bash
git clone https://github.com/geek007git/NINA.git
cd NINA

python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate

pip install -e ".[dev]"

cp .env.example .env               # Windows: copy .env.example .env
# fill in LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET, GOOGLE_API_KEY

nina doctor                        # validates config and dependencies
nina console                       # talk to NINA in your terminal
```

`nina console` needs no LiveKit room and no frontend — it is the fastest way to
hear whether she works. When you are ready for a real client, run `nina dev` and
connect with the [LiveKit Agents Playground](https://agents-playground.livekit.io/).

You will need:

| What | Where |
| --- | --- |
| LiveKit project URL and API keys | <https://cloud.livekit.io> (free tier is fine) |
| Google Gemini API key | <https://aistudio.google.com/apikey> |

---

## Commands

```
nina dev                 Run a worker with hot reload
nina console             Talk to NINA in the terminal, no room needed
nina start               Run a worker in production mode
nina download-files      Pre-download model files (use this in your Dockerfile)

nina doctor              Validate configuration and dependencies
nina prompt              Print the generated system prompt
nina memory list         Show saved memories
nina memory forget KEY   Delete one memory
nina memory clear        Delete all memories
```

`python agent.py <command>` still works and does the same thing, so existing
muscle memory and any scripts you already had keep working.

**`nina doctor` is the first thing to run when something is wrong.** It checks
every dependency and every setting without connecting to anything, and prints
your resolved configuration with secrets redacted.

---

## What she can do

Tools are enabled with `NINA_TOOLS` and are described to the model only when they
are actually turned on, so she never offers a capability she does not have.

| Tool | What it does | Needs |
| --- | --- | --- |
| `clock` | Current date and time in any timezone. Understands `IST`, `Asia/Kolkata`, and `Chennai` alike. | nothing |
| `weather` | Current conditions and today's range for any place, via [Open-Meteo](https://open-meteo.com/). | nothing |
| `search` | Web lookup for facts and recent events. | nothing (DuckDuckGo) or a Tavily key |
| `memory` | `remember`, `recall`, `forget`, `list` — persists to a JSON file across sessions. | nothing |
| `feedback` | Compares possible replies and learns from explicit ratings or corrections of the last spoken answer. | nothing |

The DuckDuckGo backend is keyless but only answers entity and definition queries.
For real coverage, set `NINA_SEARCH_PROVIDER=tavily` and a `TAVILY_API_KEY`.

---

## Configuration

Everything is environment variables, read from the process environment or a local
`.env`. `.env.example` documents every one; the essentials:

| Variable | Default | Notes |
| --- | --- | --- |
| `LIVEKIT_URL` | — | **Required.** Must start with `ws://` or `wss://` |
| `LIVEKIT_API_KEY` / `LIVEKIT_API_SECRET` | — | **Required** |
| `GOOGLE_API_KEY` | — | **Required** for the default provider |
| `NINA_PROVIDER` | `google_realtime` | or `pipeline` |
| `NINA_REALTIME_MODEL` | `gemini-3.8-live` | Gemini Live model |
| `NINA_LLM_MODEL` | `google/gemini-3.8-flash` | Reasoning model for the pipeline provider |
| `NINA_VOICE` | `Puck` | Gemini Live voice |
| `NINA_TEMPERATURE` | `0.8` | 0.0 – 2.0 |
| `NINA_TOOLS` | all five | Comma-separated, or `none` |
| `NINA_SEARCH_PROVIDER` | `duckduckgo` | `duckduckgo`, `tavily`, `none` |
| `NINA_USER_NAME` | `Shan` | Who she is talking to |
| `NINA_INTERESTS` | (see `.env.example`) | Comma-separated |
| `NINA_EXTRA_INSTRUCTIONS` | — | Appended to the system prompt |
| `NINA_MEMORY_PATH` | `.nina/memory.json` | Where memories are stored |
| `NINA_FEEDBACK_PATH` | `.nina/feedback.sqlite3` | Local preference updates, grouped by `NINA_USER_NAME` |
| `NINA_NOISE_CANCELLATION` | `bvc` | `bvc`, `bvc_telephony`, `none` |
| `NINA_LOG_LEVEL` / `NINA_LOG_FORMAT` | `info` / `text` | Use `json` in containers |

Bad configuration fails at startup with **every** problem listed at once, not one
per restart:

```
Invalid NINA configuration:
  - LIVEKIT_URL='http://x' must start with ws:// or wss://
  - NINA_TEMPERATURE=9.0 is outside the allowed range [0.0, 2.0]
  - NINA_TOOLS contains unknown entries: teleprt (allowed: clock, weather, search, memory, feedback)
```

### Choosing a provider

**`google_realtime`** (default) — one speech-to-speech model. Lowest latency,
most natural interruptions and turn-taking, fewest moving parts.

**`pipeline`** — separate STT, LLM and TTS stages through LiveKit's inference
gateway. Higher latency, but each stage is swappable and you get a readable
transcript at every step. Set `NINA_PROVIDER=pipeline` plus `NINA_STT_MODEL`,
`NINA_LLM_MODEL` and `NINA_TTS_MODEL`.

### Giving feedback

After NINA answers, say “That was helpful” or “That was wrong. You should have
asked which city I meant.” NINA can attach that feedback to the completed
question and answer. A correction takes effect in the conversation and teaches
the local ranker which kind of reply you preferred. To save a particular fact,
ask NINA to remember it.

When the next action is unclear, either voice provider can ask `choose_reply`
to compare proposed replies against the available tool schemas. Its feedforward
network considers whether the required arguments are present and whether the
question supplies their values. The voice model then speaks the selected reply
or invokes the relevant tool. The ranker runs locally.

NINA stores up to 200 ratings per configured user. Each row contains a reply ID
and a numerical update to the network's output weights. Re-rating a reply
replaces its earlier rating. Audio and transcripts stay out of the feedback
database. Remove `feedback` from `NINA_TOOLS` to disable both feedback tools.

### Measuring model quality

The bundled ranker was trained on NVIDIA's When2Call response preferences.
Two preference pairs shared a question with the official test split and were
excluded. Grouping the rest by question left 8,063 pairs for training and 935
for validation. Both models used the same features, training pairs and
tool-availability checks. Validation preference loss selected the weights.
[When2Call dataset and CC BY 4.0 license](https://huggingface.co/datasets/nvidia/When2Call)

| Model on the public MCQ test split | Correct first choices | Top-1 accuracy | Macro-F1 |
| --- | ---: | ---: | ---: |
| Trained linear baseline | 1,921 / 3,652 | 52.60% | 37.26% |
| NINA feedforward ranker | 1,955 / 3,652 | 53.53% | 39.47% |

These are local, text-based candidate-selection scores. NVIDIA reports 52.4
macro-F1 for its MNM 8B dataset-RPO model in its published MCQ comparison.
VoiceBench evaluates the full assistant from speech input and publishes a
separate leaderboard. [NVIDIA's results](https://github.com/NVIDIA/When2Call#results) · [VoiceBench leaderboard](https://matthewcym.github.io/VoiceBench/)

Save the pinned dataset files as `train.jsonl` and `test.jsonl` under
`.nina/when2call/`. [Training preferences](https://huggingface.co/datasets/nvidia/When2Call/resolve/0582f7749df63a96fdc3070932e83e72396ace53/train/when2call_train_pref.jsonl) · [MCQ test set](https://huggingface.co/datasets/nvidia/When2Call/resolve/0582f7749df63a96fdc3070932e83e72396ace53/test/when2call_test_mcq.jsonl)

```bash
pip install -e ".[benchmark]"
python benchmarks/when2call.py --test .nina/when2call/test.jsonl
python benchmarks/when2call.py --train .nina/when2call/train.jsonl --test .nina/when2call/test.jsonl
```

The first command after installation evaluates the shipped weights. The second
retrains the FNN and linear baseline with a fixed seed. Pass `--output PATH`
when training to save a checkpoint.

---

## Architecture

```
agent.py                  thin launcher, keeps `python agent.py dev` working
src/nina/
  __main__.py             CLI: doctor, prompt, memory; delegates the rest to LiveKit
  config.py               env → validated, immutable Settings
  persona.py              builds the system prompt and greeting from config
  providers.py            picks and builds the model stack
  agent.py                the Agent, and the tool registration/guarding
  runtime.py              worker and session lifecycle
  memory.py               atomic, size-capped JSON memory store
  http_client.py          async HTTP seam the tools depend on
  compat.py               all version-sensitive LiveKit imports, in one place
  tools/                  clock, weather, websearch — plain async functions
```

Two rules hold the layout together:

**LiveKit is only imported in three files.** `compat.py`, `providers.py` and
`runtime.py` (plus `agent.py`, lazily). Everything else — config, persona,
memory, tools — is plain Python, so it runs in tests without the agent framework
installed and without a network.

**Tools do not know they are tools.** `tools/weather.py` is an async function
that takes a place and an HTTP client and returns a sentence. `agent.py` wraps it
in `@function_tool` and a guard. That is why the tools are cheap to test and why
swapping frameworks would not touch them.

### Failure handling

A tool that raises kills the conversation. Every tool here is wrapped so that
failures become something the model can read out instead:

- `ToolError` → spoken as-is (*"I could not find a place called Atlantis"*)
- anything unexpected → logged with a traceback, spoken as a generic apology
- a corrupt memory file → quarantined to `.corrupt`, store starts empty, agent still boots
- a missing noise-cancellation plugin → warned about, session continues without it

---

## Development

```bash
pip install -e ".[dev]"

pytest                  # no network or API keys
ruff check .            # lint
ruff format .           # format
mypy                    # strict type checking
```

Or all of it at once, if you have `make`:

```bash
make check
```

The test suite replaces the HTTP layer with a fake and injects the clock, so it
is fast and deterministic. Nothing in it reads your `.env` or touches the
network.

---

## Deployment

```bash
docker build -t nina .
docker run --env-file .env nina
```

The image runs as a non-root user, pre-downloads model files at build time so
cold starts are fast, and defaults to `NINA_LOG_FORMAT=json` for log shippers.
Mount a volume at `/app/.nina` if you want memories to survive a restart.

---

## Notes on the rewrite

The original version was a single 40-line `agent.py` plus two prompt constants.
The behavioural fixes worth knowing about:

- **The greeting prompt was a sample answer.** `AGENT_RESPONSE` contained an
  invented heart-rate reading and VO₂ max projection, and was passed as
  `instructions` to both the model and `generate_reply` — so NINA was being told
  to open every conversation by reciting fake biometrics. It is now an
  instruction to greet, and the system prompt explicitly forbids inventing
  sensor data.
- **Voice output rules.** Nothing previously stopped the model emitting markdown
  and emoji, which a TTS engine reads aloud character by character.
- **`.env` was committed** early in the history. The keys in it should be
  considered compromised and rotated — deleting the file does not remove it from
  the git history.
- **`.gitignore` was a Play framework template** and did not ignore
  `__pycache__`, virtualenvs, or tooling caches.

---

## License

MIT — see [LICENSE](LICENSE).
