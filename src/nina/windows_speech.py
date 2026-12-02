"""Foreground, on-device speech for the Windows Jarvis command loop."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from typing import Any

from .desktop_language import PREFIXES
from .errors import NinaError
from .jarvis import POLITE_PREFIXES, Jarvis

_ASSEMBLY = "System.Speech, Version=4.0.0.0, Culture=neutral, PublicKeyToken=31bf3856ad364e35"


@dataclass
class WindowsSpeech:
    recognizer: Any
    speaker: Any
    listen_timeout: Any
    dictation: Any
    filename_grammar: Any | None
    dialog: Jarvis

    def use_microphone(self) -> None:
        try:
            self.recognizer.SetInputToDefaultAudioDevice()
        except Exception as exc:
            raise NinaError(
                "Windows could not open the default microphone. Check the input device and "
                "microphone permission, or use nina jarvis --text."
            ) from exc

    def listen(self) -> tuple[str, float] | None:
        try:
            free_dictation = self.dialog.free_dictation
            if self.dictation.Enabled != free_dictation:
                self.dictation.Enabled = free_dictation
            if self.filename_grammar is not None:
                pending = self.dialog.expecting_filename
                if self.filename_grammar.Enabled != pending:
                    self.filename_grammar.Enabled = pending
            result = self.recognizer.Recognize(self.listen_timeout)
        except Exception as exc:
            raise NinaError("Windows speech recognition stopped. Check the input device.") from exc
        if result is None:
            return None
        return str(result.Text), float(result.Confidence)

    def speak(self, text: str) -> None:
        try:
            # Release the microphone during playback so the assistant cannot wake itself.
            self.recognizer.SetInputToNull()
            self.speaker.Speak(text)
        except Exception as exc:
            raise NinaError(
                "Windows could not play the reply. Check the speech voice and output device, "
                "or use nina jarvis --text."
            ) from exc


@contextmanager
def open_speech(dialog: Jarvis) -> Iterator[WindowsSpeech]:
    """Load the desktop recognizer. The caller explicitly selects microphone or WAV input."""
    if sys.platform != "win32":
        raise NinaError("Hands-free Jarvis mode uses the Windows desktop speech engine.")
    try:
        import clr
    except (ImportError, RuntimeError) as exc:
        raise NinaError(
            'Install the voice extra with python -m pip install -e ".[jarvis]".'
        ) from exc

    with ExitStack() as resources:
        try:
            clr.AddReference(_ASSEMBLY)
            from System import Array, String, TimeSpan
            from System.Globalization import CultureInfo
            from System.Speech.Recognition import (
                Choices,
                DictationGrammar,
                Grammar,
                GrammarBuilder,
                SpeechRecognitionEngine,
            )
            from System.Speech.Synthesis import SpeechSynthesizer

            english = [
                item
                for item in SpeechRecognitionEngine.InstalledRecognizers()
                if item.Culture.TwoLetterISOLanguageName == "en"
            ]
            if not english:
                raise NinaError(
                    "Install an English Windows speech language, or use nina jarvis --text."
                )
            info = next(
                (r for r in english if r.Culture.Name == CultureInfo.CurrentCulture.Name),
                english[0],
            )
            engine = SpeechRecognitionEngine(info)
            resources.callback(engine.Dispose)
            speaker = SpeechSynthesizer()
            resources.callback(speaker.Dispose)

            wake = Choices(
                Array[String](
                    [prefix + name for name in dialog.aliases for prefix in ("", "hey ", "okay ")]
                )
            )
            name_only = GrammarBuilder()
            name_only.Culture = info.Culture
            name_only.Append(wake)
            engine.LoadGrammar(Grammar(name_only))

            polite = GrammarBuilder()
            polite.Culture = info.Culture
            polite.Append(Choices(Array[String](POLITE_PREFIXES)))
            negation = GrammarBuilder()
            negation.Culture = info.Culture
            negation.Append(Choices(Array[String](["do not", "don't"])))
            commands = GrammarBuilder()
            commands.Culture = info.Culture
            commands.Append(name_only, 0, 1)
            commands.Append(polite, 0, 1)
            commands.Append(negation, 0, 1)
            commands.Append(Choices(Array[String](dialog.phrases())))
            engine.LoadGrammar(Grammar(commands))

            prefixes = [
                p
                for action, group in PREFIXES.items()
                if action in dialog.settings.windows.actions
                for p in group
            ]
            if prefixes:
                request = GrammarBuilder()
                request.Culture = info.Culture
                request.Append(name_only, 0, 1)
                request.Append(polite, 0, 1)
                request.Append(negation, 0, 1)
                request.Append(Choices(Array[String](prefixes)))
                request.AppendDictation()
                engine.LoadGrammar(Grammar(request))

            filename_grammar = None
            if "find_files" in dialog.settings.windows.actions:
                search = GrammarBuilder()
                search.Culture = info.Culture
                search.Append(name_only, 0, 1)
                search.Append(polite, 0, 1)
                search.Append(negation, 0, 1)
                search.Append(Choices(Array[String](["find", "search for", "look for"])))
                name_search = GrammarBuilder()
                name_search.Culture = info.Culture
                name_search.Append(search)
                name_search.AppendDictation()
                engine.LoadGrammar(Grammar(name_search))

                # Give spoken letters in file extensions their own grammar. In ordinary
                # dictation "dot PDF" can otherwise come back as "of PDF".
                extensions = (
                    "PDF",
                    "TXT",
                    "DOCX",
                    "XLSX",
                    "PPTX",
                    "CSV",
                    "MD",
                    "MP3",
                    "WAV",
                    "PNG",
                    "JPG",
                    "ZIP",
                )
                with_extension = GrammarBuilder()
                with_extension.Culture = info.Culture
                with_extension.AppendDictation()
                with_extension.Append("dot")
                with_extension.Append(
                    Choices(
                        Array[String]([word for ext in extensions for word in (ext, " ".join(ext))])
                    )
                )
                filename_grammar = Grammar(with_extension)
                filename_grammar.Enabled = False
                engine.LoadGrammar(filename_grammar)
                explicit_search = GrammarBuilder()
                explicit_search.Culture = info.Culture
                explicit_search.Append(search)
                explicit_search.Append(with_extension)
                engine.LoadGrammar(Grammar(explicit_search))
            # General dictation competes with the wake grammar in standby and accepts
            # arbitrary file names when asked. Short follow-ups use the command grammar.
            dictation = DictationGrammar()
            engine.LoadGrammar(dictation)
            audio = WindowsSpeech(
                engine, speaker, TimeSpan.FromSeconds(1), dictation, filename_grammar, dialog
            )
        except NinaError:
            raise
        except Exception as exc:
            raise NinaError(
                "Windows could not initialize desktop speech. Check the English speech language "
                "and voice in Windows Settings, or use nina jarvis --text."
            ) from exc
        yield audio
