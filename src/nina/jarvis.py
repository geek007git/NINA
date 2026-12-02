"""Short, addressed conversations about the local Windows desktop."""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from threading import Event

from . import desktop_language, windows
from .config import Settings
from .desktop_common import web_url
from .errors import ToolError

FOLLOW_UP_SECONDS = 12
_STANDBY = (
    "stand by",
    "standby",
    "go to sleep",
    "cancel",
    "cancel that",
    "never mind",
    "nevermind",
)
_STOP = ("stop listening", "sign off")
_HEALTH = {
    "report": (
        "status report",
        "system status",
        "system status report",
        "system check",
        "run a health check",
        "pc health",
        "how's my pc doing",
    ),
    "battery": ("battery", "battery level", "how much battery is left"),
    "disk": ("disk space", "free space", "how much space is left", "storage"),
    "memory": ("memory", "memory usage", "ram usage"),
    "cpu": ("cpu", "cpu usage", "processor load"),
    "uptime": ("uptime", "how long has the computer been running"),
}
_HEALTH_TOPIC = {phrase: topic for topic, phrases in _HEALTH.items() for phrase in phrases}
_ACTIONS = {
    "power plan": "power_plan",
    "active power plan": "power_plan",
    "computer name": "hostname",
    "open calculator": "open_calculator",
    "open notepad": "open_notepad",
    "open file explorer": "open_explorer",
    "open task manager": "open_task_manager",
    "open device manager": "open_device_manager",
    "open command prompt": "open_command_prompt",
}
POLITE_PREFIXES = ("could you please", "could you", "can you", "would you", "please")
_POLITE = re.compile(r"^(?:" + "|".join(POLITE_PREFIXES) + ") ", re.I)
_FIND = re.compile(r"^(?:find|search for|look for)\s+(.+)$")
_ORDINALS = ("first", "second", "third", "fourth", "fifth", "sixth")


def _clean(text: str) -> str:
    return " ".join(text.casefold().replace("’", "'").split()).rstrip(".,!?")


class Jarvis:
    """Keep follow-ups local to one short exchange. All PC actions use the same approvals."""

    def __init__(self, settings: Settings, *, clock: Callable[[], float] = time.monotonic):
        self.settings = settings
        self.clock = clock
        self.aliases = tuple(dict.fromkeys(("jarvis", _clean(settings.persona.assistant_name))))
        names = "|".join(re.escape(name) for name in self.aliases if name)
        self._address = re.compile(
            rf"^(?:(?:hey|okay|ok)[\s,]+)?(?:{names})(?=$|[\s,.!?])[\s,.!?]*", re.I
        )
        self.finished = False
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="nina-download")
        self._download: Future[windows.DesktopResult] | None = None
        self._cancel_download = Event()
        self._stand_by()

    def close(self) -> None:
        self._cancel_download.set()
        self._worker.shutdown(wait=False, cancel_futures=True)

    def _download_status(self, cancel: bool = False) -> str:
        if self._download is None:
            return "There is no download in this session."
        if self._download.done():
            return self._download.result().message
        if cancel:
            self._cancel_download.set()
            return "Canceling the current download."
        return "The download is in progress."

    def _stand_by(self) -> None:
        self._deadline: float | None = None
        self._query = ""
        self._matches: list[str] = []
        self._awaiting_name = False

    def reply_finished(self) -> None:
        """Start the follow-up interval after speech playback has finished."""
        if self._deadline is not None:
            self._deadline = self.clock() + FOLLOW_UP_SECONDS

    @property
    def free_dictation(self) -> bool:
        """Accept background speech in standby and unrestricted names after a file prompt."""
        return self._deadline is None or self.clock() >= self._deadline or self._awaiting_name

    @property
    def expecting_filename(self) -> bool:
        return self._awaiting_name and self._deadline is not None and self.clock() < self._deadline

    def phrases(self) -> list[str]:
        """Give the speech engine the same phrases the dispatcher understands."""
        phrases = ["help", "what can you do", *_STANDBY, *_STOP]
        policy = self.settings.windows.actions
        if "pc_health" in policy:
            phrases.extend(_HEALTH_TOPIC)
            phrases.extend(
                prefix + topic
                for prefix in ("and the ", "what about the ", "how about the ")
                for topic in ("battery", "cpu", "memory", "uptime", "disk space")
            )
        for phrase, action in _ACTIONS.items():
            if action not in policy:
                continue
            if action.startswith("open_"):
                app = phrase.removeprefix("open ")
                phrases.extend(
                    f"{verb} {article}{app}"
                    for verb in ("open", "launch", "start")
                    for article in ("", "the ")
                )
            else:
                phrases.append(phrase)
        if "find_files" in policy:
            phrases.extend(["find a file", *(f"the {ordinal} one" for ordinal in _ORDINALS)])
            phrases.extend(
                f"in {root.name}{ending}"
                for root in self.settings.windows.roots
                if root.name
                for ending in ("", " instead")
            )
        return list(dict.fromkeys([*phrases, *desktop_language.phrases(policy)]))

    def hear(self, transcript: str, confidence: float = 1.0) -> str | None:
        """Return a spoken reply, or silence for unaddressed speech in standby."""
        if self.finished:
            return None
        now = self.clock()
        if self._deadline is not None and now >= self._deadline:
            self._stand_by()
        original = " ".join(transcript.split())
        if not original:
            return None
        address = self._address.match(original)
        if address:
            original = original[address.end() :]
        elif self._deadline is None:
            return None
        text = _clean(original)
        literal_text = text
        text = _POLITE.sub("", text).removesuffix(" please").strip()
        original = re.sub(r"\s+please[.!?]?$", "", _POLITE.sub("", original), flags=re.I).strip()
        standby = text in _STANDBY or text.startswith(("don't ", "do not "))
        literal_name = self._awaiting_name and not address
        # Two-word navigation phrases can score lower than an addressed phrase.
        # Relax confidence only for a fixed browser shortcut inside an awake exchange.
        navigation = desktop_language.FIXED.get(text)
        short_followup = (
            not address and navigation is not None and navigation[0] == "chrome_control"
        )
        threshold = 0.65 if short_followup else 0.70
        if confidence < threshold and (not literal_name or standby or text in _STOP):
            return None
        if text in _STOP:
            self.finished = True
            self._stand_by()
            return "Signing off."
        if standby:
            self._stand_by()
            return "Standing by."
        self._deadline = now + FOLLOW_UP_SECONDS
        if not text:
            return f"Yes, {self.settings.persona.user_name}?"
        try:
            if literal_name:
                # A dictated file name such as "open calculator" is data in this turn.
                return self._find(literal_text)
            return self._answer(text, original)
        except ToolError as exc:
            return str(exc)

    def _answer(self, text: str, original: str) -> str:
        policy = self.settings.windows
        if text in ("help", "what can you do"):
            examples = []
            if "pc_health" in policy.actions:
                examples.append("status report")
            if "find_files" in policy.actions:
                examples.append("find a file")
            examples.extend(desktop_language.phrases(policy.actions))
            examples.extend(p for p, a in _ACTIONS.items() if a in policy.actions)
            if not examples:
                return "Desktop actions are switched off in your local settings."
            return "Try saying " + ", or ".join(examples[:3]) + "."

        topic_phrase = re.sub(r"^(?:(?:and |what about |how about )(?:the )?|the )", "", text)
        if topic := _HEALTH_TOPIC.get(topic_phrase):
            self._awaiting_name = False
            result = windows.run_action(policy, "pc_health")
            data = result.data
            if topic == "battery":
                if data["battery_percent"] is None:
                    return "Windows has no battery reading."
                power = {True: ", plugged in", False: ", on battery power"}.get(
                    data["plugged_in"], ""
                )
                return f"Battery at {data['battery_percent']:g} percent{power}."
            if topic == "disk":
                return (
                    f"The system drive has {data['disk_free_bytes'] / 1024**3:.1f} gibibytes free."
                )
            if topic == "uptime":
                hours, minutes = divmod(data["uptime_seconds"] // 60, 60)
                return f"The PC has been running for {hours} hours and {minutes} minutes."
            if topic in ("cpu", "memory"):
                label = "CPU" if topic == "cpu" else "Memory"
                return f"{label} is at {data[topic + '_percent']:g} percent."
            return (
                f"CPU at {data['cpu_percent']:g} percent, "
                f"memory at {data['memory_percent']:g} percent. "
                f"The system drive has {data['disk_free_bytes'] / 1024**3:.1f} gibibytes free."
            )
        action = _ACTIONS.get(re.sub(r"^(?:open|launch|start) (?:the )?", "open ", text))
        if action and (
            action in policy.actions
            or not action.startswith("open_")
            or "open_app" not in policy.actions
        ):
            self._awaiting_name = False
            return windows.run_action(policy, action).message

        if text in ("download status", "cancel download") and "download_file" in policy.actions:
            return self._download_status(text == "cancel download")
        if command := desktop_language.parse(text, original):
            self._awaiting_name = False
            action, value = command
            if action == "download_file" and action in policy.actions:
                url = web_url(value, allow_domain=True)
                if self._download is not None and not self._download.done():
                    return (
                        "A download is already in progress. Say download status or cancel download."
                    )
                self._cancel_download.clear()
                self._download = self._worker.submit(
                    windows.run_action,
                    policy,
                    action,
                    query=url,
                    cancel_download=self._cancel_download,
                )
                return "Download started. You can keep talking or ask for download status."
            if value:
                return windows.run_action(policy, action, query=value).message
            return windows.run_action(policy, action).message

        if text in ("find a file", "find my file", "find files"):
            if "find_files" not in policy.actions:
                return "File search is switched off in your local Windows approvals."
            self._awaiting_name = True
            self._matches = []
            self._query = ""
            return "What file name should I look for?"
        if match := _FIND.fullmatch(text):
            query = re.sub(r"^(?:(?:a |the )?file (?:named |called )|my )", "", match[1])
            return self._find(query)
        if self._awaiting_name:
            return self._find(text)
        if self._query and text.startswith("in "):
            return self._find(self._query, text[3:].removeprefix("my ").removesuffix(" instead"))
        for index, ordinal in enumerate(_ORDINALS):
            if text in {
                f"the {ordinal} one",
                f"where is the {ordinal} one",
                f"and the {ordinal} one",
            }:
                if index < len(self._matches):
                    return f"The {ordinal} match is {self._matches[index]}."
                return "I don't have that match. Which file should I look for?"
        return "I didn't catch a desktop command. Say help for examples."

    def _find(self, query: str, folder: str = "") -> str:
        if not folder and " in " in query:
            query, folder = query.rsplit(" in ", 1)
            folder = folder.removeprefix("my ")
        self._awaiting_name = False
        self._matches = []
        self._query = query
        result = windows.run_action(self.settings.windows, "find_files", query=query, folder=folder)
        self._matches = result.data["matches"]
        if len(self._matches) < 2:
            return result.message
        count = result.data["match_count"]
        answer = f"I found {count} matches. The closest is {self._matches[0]}."
        return answer + (" That search was partial." if result.data["partial"] else "")
