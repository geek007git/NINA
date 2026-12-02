# NINA

[![CI status for the main branch](https://github.com/geek007git/NINA/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/geek007git/NINA/actions/workflows/ci.yml?query=branch%3Amain)

Ask “How much space is left on my PC?” and NINA can read the system drive and answer aloud. Say “Find my budget dot PDF in Downloads,” and she can look for the file by name. NINA is a Python voice assistant built on LiveKit Agents. She can also look up the forecast, remember a preference, and learn from a correction.

![A speaker and an assistant face each other across teal and amber sound waves.](docs/assets/nina-conversation.jpg)

[Quick start](#quick-start) · [Talk to Jarvis](#hands-free-jarvis-mode) · [Try the tools](#what-she-can-do) · [Windows controls](#windows-controls) · [Give feedback](#giving-feedback) · [Follow a voice turn](#architecture) · [See benchmark results](#measuring-model-quality)

## Quick start

These commands use Python 3.12. You can preview NINA’s instructions from a fresh clone, before installing the voice stack or adding credentials.

```bash
git clone https://github.com/geek007git/NINA.git
cd NINA
python agent.py prompt
```

To talk to NINA, choose your shell to install the worker and create a local `.env` file.

<details>
<summary><strong>Windows PowerShell</strong></summary>

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e .
Copy-Item .env.example .env
```

</details>

<details>
<summary><strong>macOS or Linux</strong></summary>

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e .
cp .env.example .env
```

</details>

In `.env`, set `LIVEKIT_URL`, `LIVEKIT_API_KEY`, and `LIVEKIT_API_SECRET` from your LiveKit project. For the default Gemini Live provider, also set `GOOGLE_API_KEY`. [LiveKit Cloud](https://cloud.livekit.io/) · [Google AI Studio keys](https://aistudio.google.com/apikey)

```bash
nina doctor
nina console
```

`doctor` lists configuration problems together and redacts secrets. Once it passes, `console` uses your microphone and speakers in the terminal. Press **Ctrl+T** to switch between audio and text. To try a browser conversation, run `nina dev` and connect the worker to a LiveKit room. [LiveKit Agent Console](https://docs.livekit.io/testing/agent-console/)

## What she can do

| Try saying | What NINA can do |
| --- | --- |
| “What time is it in Chennai?” | `clock` resolves city names, abbreviations such as IST, and time zones such as `Asia/Kolkata`. |
| “Will I need a jacket in Chennai today?” | `weather` looks up the city with Open-Meteo and reads the current conditions and today’s temperature range. |
| “Look up what a theremin is.” | `search` turns a DuckDuckGo instant answer into a short spoken explanation. Select Tavily for broader web search. |
| “Remember that I take my coffee black.” | `memory` saves a labelled fact. Ask “How do I take my coffee?” in a later session to recall it. You can also ask NINA to update or forget it. |
| “That was helpful.” | `feedback` attaches the rating to the last completed answer and adjusts how the local reply ranker scores future choices. |
| “What’s using more right now, CPU or memory?” | In the Windows console, `pc_health` takes a fresh reading and can also report system drive space, battery level, and uptime. |
| “Find my meeting notes in Documents.” | `find_files` returns up to six matching paths, with exact names first. It reports when a large or inaccessible folder made the search partial. |

### Hands-free Jarvis mode

**“Jarvis, status report.”** NINA reads CPU usage, memory usage and free system drive space. Ask **“And the battery?”** for a fresh battery reading. You have twelve seconds after each spoken reply to follow up without saying the name again.

From your activated Windows environment, run these commands in the checkout. This foreground mode uses an installed English Windows desktop speech recognizer, your default microphone and a Windows voice. Speech recognition, playback and PC commands run on your machine without API keys. [Windows speech recognition engine](https://learn.microsoft.com/en-us/dotnet/api/system.speech.recognition.speechrecognitionengine)

```powershell
python -m pip install -e ".[jarvis]"
python agent.py jarvis
```

| Say this | What happens |
| --- | --- |
| “Jarvis?” | NINA acknowledges you by your configured name and waits for the request. |
| “Jarvis, find a file.” → “Budget dot PDF.” | She searches your configured folders and gives the closest match. Ask “The second one” or “In Downloads instead” to narrow it down. |
| “Jarvis, open Calculator.” | The same local Windows approvals apply to voice, typed commands and the JSON CLI. |
| “Jarvis, stand by.” | She clears the current exchange and waits to hear her name again. |
| “Jarvis, stop listening.” | She signs off and releases the microphone. Ctrl+C also exits. |

Try the same exchange at the keyboard with `python agent.py jarvis --text`. For open-ended conversations, weather, memory and reply feedback, use `nina console` with your configured model. That voice assistant also answers to “Jarvis.” [Provider setup](#choosing-a-provider)

### Windows controls

On a Windows PC, try the same actions from PowerShell before connecting a voice provider. These commands print JSON and work without API keys. Install the package for the `psutil` dependency used by the health check.

```powershell
python agent.py windows pc_health
python agent.py windows power_plan
python agent.py windows find_files "budget dot P D F" --folder Downloads
python agent.py windows list
```

In `nina console` the same actions run when you ask for them. Out of the box, you can also say “Open Calculator” or “Open Notepad.” Desktop actions are available in a local Windows console or to a program running the CLI on that PC. When your local console uses a hosted model, its provider can receive the matching file names or readings used to answer.

<details>
<summary><strong>Choose apps, search folders, and automatic approvals</strong></summary>

Put the actions you want in your local `.env`, then restart the console. With the example below, “Open Calculator” launches Calculator immediately and “Open Command Prompt” opens a window where you can type. The configured list is the complete set of approvals.

```dotenv
NINA_WINDOWS_ACTIONS=pc_health,find_files,power_plan,open_calculator,open_notepad,open_command_prompt
NINA_WINDOWS_SEARCH_ROOTS=C:\Projects;D:\Audio
```

File search defaults to **Desktop**, **Documents**, and **Downloads** under your home folder. Use the folder setting for redirected folders or project drives. You can ask for part of a name, a literal extension such as `.pdf`, or a spoken spelling such as “twenty five dot P D F.” Search reads names, skips hidden entries and directory links, and returns paths relative to the configured roots.

`nina windows list` includes the available app launchers, diagnostics, approvals, and search roots. `NINA_WINDOWS_ACTIONS=none` switches off desktop actions. The optional `hostname` and `power_plan` diagnostics have fixed arguments. Keyboard input in a Command Prompt you open belongs to you.

</details>

<details>
<summary><strong>Use Windows actions from another API or local application</strong></summary>

Invoke the CLI with an argument list from a local process. A successful action returns `ok`, `message` and structured `data`. A denied or failed action returns `ok: false` and a nonzero exit status.

```python
import json
import subprocess

result = subprocess.run(["nina", "windows", "pc_health"], capture_output=True, text=True)
reply = json.loads(result.stdout)
print(reply["data"]["disk_free_bytes"] if reply["ok"] else reply["message"])
```

</details>

### Giving feedback

Suppose you ask “What’s the weather like?” and NINA has two possible next actions. One calls `get_weather` without a location. The other asks which city you mean.

<details>
<summary><strong>Which action can NINA take, and why?</strong></summary>

“Which city should I check?” is the feasible choice. The weather tool requires a `location`, so the ranker discards the proposed call with that input missing. After you say “Chennai,” the model can call the tool and use its result in the spoken reply.

If NINA ever guesses the city, say “That was wrong. You should have asked which city I meant.” The feedback tool uses your suggested reply as the preferred example. A simple “That was helpful” or “That was unhelpful” also works.

</details>

When the voice model is unsure how to proceed, it can give `choose_reply` two to six alternatives. A local feedforward neural network (FNN) ranks feasible replies using the available tools, evidence for arguments, and learned patterns of words and adjacent word pairs. It recognizes “twenty-five” and “25” as the same value and preserves negation in speech. The voice model makes any selected tool call. Feedback is tied to the checkpoint that received it, so each retrained model starts with its own preference adjustments.

| What you want to keep | Where it goes by default |
| --- | --- |
| A fact you asked NINA to remember | `.nina/memory.json` stores the label and value. An explicit correction updates the saved fact. |
| A preference about a completed reply | `.nina/feedback.sqlite3` stores the profile, model and reply IDs, and a numerical weight adjustment. It keeps up to 200 ratings per configured user and replaces repeat ratings of the same reply. Audio and transcript text are excluded from these records. |

## Architecture

A LiveKit session sends each voice turn through the configured provider. Both providers share NINA’s enabled tools, so changing how speech is processed preserves access to weather, memory, and feedback.

```mermaid
flowchart TD
    accTitle: How NINA handles a voice turn
    accDescr: The LiveKit session uses Gemini Live or a speech pipeline. Both can consult tools and return a spoken reply.
    input["You speak"] --> session["LiveKit session"]
    session --> live["Gemini Live"]
    session --> pipeline["Speech to text → LLM → text to speech"]
    live <--> tools["Enabled tools and local ranker"]
    pipeline <--> tools
    tools <--> desktop["Approved Windows actions in local console"]
    live --> output["You hear the reply"]
    pipeline --> output
```

### Choosing a provider

| Set `NINA_PROVIDER` to | How speech is handled | What you can change |
| --- | --- | --- |
| `google_realtime` (default) | Gemini Live handles speech input and output in one session. | `NINA_REALTIME_MODEL` defaults to `gemini-3.8-live`. `NINA_VOICE` defaults to `Puck`. |
| `pipeline` | LiveKit Inference runs separate transcription, language model, and speech synthesis stages. | `NINA_STT_MODEL`, `NINA_LLM_MODEL`, and `NINA_TTS_MODEL` select each stage. The default LLM is `google/gemini-3.8-flash`. |

Both paths accept audio and keep room video input disabled. `NINA_TURN_PAUSE_MS` defaults to 650 milliseconds. Gemini uses it to detect the end of speech. The pipeline adapts to pauses between that minimum and three seconds. Increase the minimum if NINA speaks before you finish dictating file names. [LiveKit turn handling](https://docs.livekit.io/agents/logic/turns/tuning/) · [Gemini Live audio settings](https://ai.google.dev/gemini-api/docs/live-guide)

<details>
<summary><strong>Connect a hosted or local Chat Completions model</strong></summary>

Install `python -m pip install -e ".[compatible]"`. Choose an endpoint that supports streaming and function calls, and set the model ID it serves. A loopback server can run without an API key. For a hosted HTTPS endpoint, set `NINA_LLM_API_KEY` locally. LiveKit still handles transcription and speech synthesis and needs its usual credentials.

```dotenv
NINA_PROVIDER=pipeline
NINA_LLM_BASE_URL=http://127.0.0.1:8000/v1
NINA_LLM_MODEL=your-served-model-id
```

</details>

<details>
<summary><strong>Find the code behind a voice turn</strong></summary>

| Part | Source |
| --- | --- |
| Session startup, provider selection, and SDK compatibility | [Runtime](src/nina/runtime.py) · [Providers](src/nina/providers.py) · [Compatibility](src/nina/compat.py) |
| System instructions and tool registration | [Persona](src/nina/persona.py) · [Agent](src/nina/agent.py) |
| Time, weather, and web lookups | [Tools](src/nina/tools/) · [HTTP client](src/nina/http_client.py) |
| Windows diagnostics, file names and app launchers | [Windows actions](src/nina/windows.py) · [Spoken text handling](src/nina/language.py) |
| Saved facts and learned reply preferences | [Memory](src/nina/memory.py) · [Ranking](src/nina/ranking.py) · [Feedback](src/nina/feedback.py) |
| Configuration and terminal commands | [Settings](src/nina/config.py) · [CLI](src/nina/__main__.py) |

</details>

### Failure handling

If a place lookup fails, the tool returns a sentence NINA can say aloud. Unexpected tool errors are logged and also produce a spoken fallback. A damaged memory file is moved aside with a `.corrupt` suffix. If the optional noise-cancellation plugin is unavailable, the voice session can continue.

## Measuring model quality

On NVIDIA’s **When2Call** multiple-choice test, the bundled FNN picked the correct next reply on **769 more questions** than the previous NINA checkpoint. Each item supplies a written question, available tools, and four candidate replies.

| Model | Correct first choices | Top-1 accuracy | Macro-F1 |
| --- | ---: | ---: | ---: |
| Previous NINA FNN | 1,955 / 3,652 | 53.53% | 39.47% |
| Linear baseline with word and phrase features | 2,591 / 3,652 | 70.95% | 53.13% |
| **NINA FNN with word and phrase features** | **2,724 / 3,652** | **74.59%** | **55.81%** |

Macro-F1 gives each response category equal weight. These are local measurements of candidate selection. VoiceBench measures the full assistant from spoken input and maintains a separate leaderboard. [When2Call results](https://github.com/NVIDIA/When2Call#results) · [VoiceBench](https://matthewcym.github.io/VoiceBench/)

<details>
<summary><strong>Reproduce the results or retrain the ranker</strong></summary>

Two preference pairs shared a question with the official test set and were excluded. Splitting the remaining pairs by question gave 8,063 for training and 935 for validation. The current linear and feedforward models share the same 216 inputs and tool-availability checks. Validation loss determined which weights to keep. The FNN’s validation preference loss fell from 0.1509 to 0.1064.

Create `.nina/when2call/` and save the pinned files there as `train.jsonl` and `test.jsonl`. [Training preferences](https://huggingface.co/datasets/nvidia/When2Call/resolve/0582f7749df63a96fdc3070932e83e72396ace53/train/when2call_train_pref.jsonl) · [MCQ test set](https://huggingface.co/datasets/nvidia/When2Call/resolve/0582f7749df63a96fdc3070932e83e72396ace53/test/when2call_test_mcq.jsonl) · [Dataset card and CC BY 4.0 license](https://huggingface.co/datasets/nvidia/When2Call)

Evaluate the shipped weights with the test file alone.

```bash
python -m pip install -e ".[benchmark]"
python benchmarks/when2call.py --test .nina/when2call/test.jsonl
```

To retrain and compare both models with the fixed seed, supply both files. Add `--output PATH` to save the fitted FNN weights.

```bash
python benchmarks/when2call.py --train .nina/when2call/train.jsonl --test .nina/when2call/test.jsonl
```

</details>

## Configuration

NINA reads settings from the environment and a local `.env`. Set `NINA_USER_NAME` and `NINA_USER_FULL_NAME` to personalize the greeting. The configured user name also identifies the feedback profile. [All settings and defaults](.env.example)

<details>
<summary><strong>Tools, storage, voice, and logging settings</strong></summary>

| Variable | Default | What it controls |
| --- | --- | --- |
| `NINA_TOOLS` | `clock,weather,search,memory,feedback,windows` | Enabled tool groups. Connected rooms omit Windows actions. Use `none` for a conversation without tools. |
| `NINA_WINDOWS_ACTIONS` | `pc_health,find_files,power_plan,open_calculator,open_notepad` | Windows actions preapproved for the local console and JSON CLI. |
| `NINA_TURN_PAUSE_MS` | `650` | End-of-speech pause for Gemini or minimum adaptive pause for the pipeline, from 200 to 2,000 milliseconds. |
| `NINA_SEARCH_PROVIDER` | `duckduckgo` | The default covers entities and definitions. Use `tavily` with `TAVILY_API_KEY` for broader searches, or `none` to disable lookup. |
| `NINA_MEMORY_PATH` | `.nina/memory.json` | File for facts saved across conversations. |
| `NINA_FEEDBACK_PATH` | `.nina/feedback.sqlite3` | Database for local preference updates. |
| `NINA_USER_NAME` / `NINA_USER_FULL_NAME` | `Shan` / `Shanmuga Priyan` | Spoken name and full name. |
| `NINA_INTERESTS` / `NINA_EXTRA_INSTRUCTIONS` | See [example configuration](.env.example) | Topics NINA can reference and additional system instructions. |
| `NINA_TEMPERATURE` | `0.8` | Gemini Live sampling temperature, from 0.0 to 2.0. |
| `NINA_NOISE_CANCELLATION` | `bvc` | Accepts `bvc`, `bvc_telephony`, or `none`. |
| `NINA_LOG_LEVEL` / `NINA_LOG_FORMAT` | `info` / `text` | Log verbosity and output format. Use `json` for structured logs. |

</details>

## Commands

| Command | Use it to |
| --- | --- |
| `nina doctor` / `nina prompt` | Check configuration and dependencies, or inspect the system prompt and greeting. |
| `nina console` / `nina dev` | Talk in the terminal, or run a worker with hot reload for a room. |
| `nina jarvis` / `nina jarvis --text` | Use a wake phrase and short follow-ups for local Windows commands, by microphone or keyboard. |
| `nina start` / `nina download-files` | Start a production worker, or pre-download model files for a configured installation. |
| `nina windows list` / `nina windows ACTION` | Inspect local approvals or run a named desktop action and return JSON. |
| `nina memory list` | Inspect the saved labels and values. |
| `nina memory forget KEY` / `nina memory clear` | Remove one fact by label, or clear all saved facts. |
| `nina version` / `nina --help` | Show the installed version or command overview. |

The repository launcher also accepts these commands, for example `python agent.py dev`.

## Development

```bash
python -m pip install -e ".[dev]"
python -m pytest
ruff check .
ruff format --check .
mypy
```

Tests use a fake HTTP client and an injected clock, so they run offline without API keys. On Windows, the suite also exercises the native health check, power-plan command and junction handling. GitHub Actions runs the suite on Linux with Python 3.10–3.13, checks linting, formatting and types, installs the package and builds the Docker image. [CI runs](https://github.com/geek007git/NINA/actions/workflows/ci.yml) · [Contributing](CONTRIBUTING.md)

## Deployment

```bash
docker build -t nina .
docker run --env-file .env --mount source=nina-state,target=/app/.nina nina
```

The container starts the production worker as a non-root user and writes JSON logs. The named volume keeps saved facts and feedback when you replace the container. [Dockerfile](Dockerfile)

### Notes on the rewrite

The original assistant lived in one script. The current greeting prompt asks NINA to greet the user by name, and the voice instructions keep replies brief and grounded in information the user or a tool supplied. An early revision also contained credentials. The security guide covers key rotation and handling local data. [Security guide](SECURITY.md)

## License

NINA is released under the [MIT License](LICENSE).
