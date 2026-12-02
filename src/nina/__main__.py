"""Command line entrypoint.

NINA adds a few commands of its own and hands everything else to LiveKit's CLI,
so ``nina dev``, ``nina start``, ``nina console`` and ``nina download-files``
keep working exactly as documented upstream.

Own commands:

``doctor``
    Check configuration and installed dependencies without connecting to
    anything. The fastest way to find out why a worker will not start.
``prompt``
    Print the generated system prompt and greeting instruction.
``memory``
    Inspect or edit the persistent memory store from a terminal.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from contextlib import ExitStack
from typing import Any

from . import __version__, windows
from .config import Settings, load_settings
from .errors import ConfigError, NinaError, ToolError
from .logging_setup import configure_logging
from .memory import MemoryStore
from .persona import build_greeting, build_instructions

OWN_COMMANDS = ("doctor", "prompt", "memory", "windows", "jarvis", "listen", "name", "version")

USAGE = f"""NINA {__version__} - a realtime voice assistant on LiveKit Agents.

Usage:
  nina dev                 Run a worker in development mode (hot reload)
  nina console             Talk to NINA in the terminal, no LiveKit room needed
  nina jarvis              Say "Jarvis" for hands-free, on-device Windows commands
  nina jarvis --text       Type the same wake phrase and follow-ups
  nina listen              Listen for your chosen wake name until you sign off
  nina name NAME           Save your preferred assistant name on this PC
  nina start               Run a worker in production mode
  nina download-files      Pre-download model files (do this in your Dockerfile)

  nina doctor              Validate configuration and dependencies
  nina prompt              Print the generated system prompt
  nina memory list         Show saved memories
  nina memory forget KEY   Delete one saved memory
  nina memory clear        Delete all saved memories
  nina windows list        List the local desktop actions and their approvals as JSON
  nina windows ACTION      Run an approved Windows action and print JSON
  nina windows find_files "NAME" [--folder FOLDER]
                           Find files by name in configured folders
  nina version             Print the version

Configuration is read from the environment and from a local .env file.
See .env.example for every supported variable.
"""


def _load_dotenv() -> None:
    try:
        from dotenv import load_dotenv  # noqa: PLC0415
    except ImportError:
        return
    load_dotenv()


def _print_err(message: str) -> None:
    print(message, file=sys.stderr)


def _check_import(label: str, module: str) -> bool:
    """Report whether an optional runtime dependency is importable."""
    try:
        __import__(module)
    except ImportError as exc:
        print(f"  [MISSING] {label}: {exc}")
        return False
    print(f"  [ok]      {label}")
    return True


def cmd_doctor() -> int:
    """Validate configuration and dependencies. Returns a process exit code."""
    _load_dotenv()
    print(f"NINA {__version__} doctor\n")

    print("Dependencies:")
    deps_ok = all(
        [
            _check_import("livekit-agents", "livekit.agents"),
            _check_import("livekit google plugin", "livekit.plugins.google"),
            _check_import("httpx", "httpx"),
        ]
    )
    _check_import("noise cancellation plugin (optional)", "livekit.plugins.noise_cancellation")
    print()

    print("Configuration:")
    config_ok = True
    settings: Settings | None = None
    try:
        settings = load_settings()
        print("  [ok]      all required settings present and valid")
    except ConfigError as exc:
        config_ok = False
        for problem in exc.problems:
            print(f"  [PROBLEM] {problem}")
        # Fall back to a lenient read so the summary below is still useful.
        try:
            settings = load_settings(require_credentials=False)
        except ConfigError:
            settings = None
    print()

    if settings is not None:
        from . import providers  # noqa: PLC0415 - keeps `doctor` usable without LiveKit

        if settings.model.provider == "pipeline" and settings.model.llm_base_url:
            deps_ok = (
                _check_import("custom LLM endpoint plugin", "livekit.plugins.openai") and deps_ok
            )
        if "windows" in settings.tools_for_session(local_console=True) and (
            "pc_health" in settings.windows.actions
        ):
            deps_ok = _check_import("Windows health checks", "psutil") and deps_ok
        print("Summary:")
        print(f"  stack:  {providers.describe(settings)}")
        print(f"  room tools:  {', '.join(settings.available_tools) or 'none'}")
        if "windows" in settings.tools_for_session(local_console=True):
            print(f"  Windows console actions: {', '.join(settings.windows.actions)}")
        print(f"  memory: {settings.memory.path if settings.memory.enabled else 'disabled'}")
        print(f"  user:   {settings.persona.user_name}")
        print()
        print("Resolved settings (secrets redacted):")
        for key, value in sorted(settings.redacted().items()):
            print(f"  {key} = {value}")
        print()

    if config_ok and deps_ok:
        print("All good. Run `nina console` to talk to NINA locally.")
        return 0
    _print_err("Doctor found problems. Fix the items marked above, then re-run `nina doctor`.")
    return 1


def cmd_prompt() -> int:
    """Print the generated prompts, for prompt-engineering iteration."""
    _load_dotenv()
    settings = load_settings(require_credentials=False)
    print("=== SYSTEM INSTRUCTIONS ===\n")
    print(build_instructions(settings.persona, tools=settings.available_tools))
    print("\n=== GREETING INSTRUCTION ===\n")
    print(build_greeting(settings.persona))
    return 0


def cmd_memory(argv: list[str]) -> int:
    """Inspect or edit the persistent memory store."""
    _load_dotenv()
    settings = load_settings(require_credentials=False)
    store = MemoryStore(
        settings.memory.path,
        max_items=settings.memory.max_items,
        max_value_chars=settings.memory.max_value_chars,
    )
    store.load()

    action = argv[0] if argv else "list"

    if action == "list":
        items = store.all_items()
        if not items:
            print(f"No memories saved at {settings.memory.path}.")
            return 0
        print(f"{len(items)} memories at {settings.memory.path}:\n")
        for item in items:
            print(f"  {item.key}: {item.value}")
        return 0

    if action == "forget":
        if len(argv) < 2:
            _print_err("usage: nina memory forget KEY")
            return 2
        key = " ".join(argv[1:])
        if store.forget(key):
            print(f"Removed {key}.")
            return 0
        _print_err(f"Nothing saved under {key}.")
        return 1

    if action == "clear":
        count = len(store)
        store.clear()
        print(f"Cleared {count} memories.")
        return 0

    _print_err(f"unknown memory command {action!r}; expected list, forget, or clear")
    return 2


def cmd_windows(argv: list[str]) -> int:
    """Expose the same approved operations to local applications without a voice session."""
    parser = argparse.ArgumentParser(prog="nina windows")
    parser.add_argument("action", nargs="?", default="list", help="list or a named Windows action")
    parser.add_argument(
        "query", nargs="?", default="", help="app, text, URL, device name or control value"
    )
    parser.add_argument("--folder", default="", help="configured search folder name")
    args = parser.parse_args(argv)
    _load_dotenv()
    try:
        policy = load_settings(require_credentials=False).windows
        if args.action == "list":
            if args.query or args.folder:
                raise ToolError("Listing Windows actions takes no arguments.")
            print(
                json.dumps(
                    {
                        "ok": True,
                        "platform_supported": sys.platform == "win32",
                        "actions": {
                            name: {"description": description, "approved": name in policy.actions}
                            for name, description in windows.ACTION_HELP.items()
                        },
                        "search_roots": [str(root) for root in policy.roots],
                        "download_dir": str(policy.download_dir),
                        "music_dir": str(policy.music_dir),
                    }
                )
            )
            return 0
        result = windows.run_action(policy, args.action, query=args.query, folder=args.folder)
    except NinaError as exc:
        print(json.dumps({"ok": False, "action": args.action, "message": str(exc)}))
        return 1
    print(
        json.dumps(
            {"ok": True, "action": args.action, "message": result.message, "data": result.data}
        )
    )
    return 0


def cmd_name(argv: list[str]) -> int:
    from .identity import set_name

    _load_dotenv()
    if not argv:
        print(load_settings(require_credentials=False).persona.assistant_name)
        return 0
    try:
        name = set_name(os.environ, " ".join(argv))
    except OSError as exc:
        raise ToolError("I couldn't save the name in your local settings folder.") from exc
    print(f"Saved {name} for new sessions.")
    if (override := os.environ.get("NINA_ASSISTANT_NAME")) and override != name:
        print(f"The current NINA_ASSISTANT_NAME override is {override}.")
    return 0


def cmd_jarvis(argv: list[str]) -> int:
    from .jarvis import Jarvis
    from .windows_speech import open_speech

    parser = argparse.ArgumentParser(
        prog="nina jarvis", description="Local Windows voice commands."
    )
    parser.add_argument(
        "--text", action="store_true", help="use keyboard input and printed replies"
    )
    args = parser.parse_args(argv)
    _load_dotenv()
    dialog = Jarvis(load_settings(require_credentials=False))
    with ExitStack() as stack:
        stack.callback(dialog.close)
        audio = None if args.text else stack.enter_context(open_speech(dialog))
        if audio:
            audio.use_microphone()
        print(
            f'Standing by. Try "{dialog.settings.persona.assistant_name}, status report." '
            "Press Ctrl+C to exit.",
            flush=True,
        )
        while not dialog.finished:
            try:
                transcript = audio.listen() if audio else (input(), 1.0)
            except EOFError:
                break
            if not transcript or not (reply := dialog.hear(*transcript)):
                continue
            print(reply, flush=True)
            if audio:
                audio.speak(reply)
                if not dialog.finished:
                    audio.use_microphone()
            dialog.reply_finished()
    return 0


def _delegate_to_livekit() -> int:
    """Hand control to LiveKit's CLI for dev/start/console/download-files."""
    from .runtime import run  # noqa: PLC0415 - imported only when actually running

    run()
    return 0


def main(argv: list[str] | None = None) -> int:
    """Dispatch a command. Returns a process exit code."""
    argv = sys.argv[1:] if argv is None else argv
    command = argv[0] if argv else ""

    if command in ("-h", "--help", "help", ""):
        print(USAGE)
        return 0
    if command in ("version", "--version", "-V"):
        print(f"NINA {__version__}")
        return 0

    # Own commands get plain logging; LiveKit configures its own.
    if command in OWN_COMMANDS:
        configure_logging("WARNING", "text")

    try:
        if command == "doctor":
            return cmd_doctor()
        if command == "prompt":
            return cmd_prompt()
        if command == "memory":
            return cmd_memory(argv[1:])
        if command == "windows":
            return cmd_windows(argv[1:])
        if command == "name":
            return cmd_name(argv[1:])
        if command in ("jarvis", "listen"):
            return cmd_jarvis(argv[1:])
        return _delegate_to_livekit()
    except ConfigError as exc:
        _print_err(str(exc))
        _print_err("\nRun `nina doctor` for a full check, or see .env.example.")
        return 2
    except NinaError as exc:
        _print_err(f"error: {exc}")
        return 1
    except KeyboardInterrupt:  # pragma: no cover
        return 130


def _cli() -> Any:
    sys.exit(main())


if __name__ == "__main__":
    _cli()
