"""Text shaping, sentence splitting and mood tags for dialogue."""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any

from . import commands
from .dialogue_constants import REACTION_WORDS_MAX, SVM_HINT, default_svm_events
from .gamedata import session_language
from .protocol import MOODS, Cue, Mood, Snapshot

_MARKDOWN = re.compile(r"[*_#`~]+")
_SPACES = re.compile(r"\s+")
_CALL_SUFFIX = re.compile(r"\s*[({\[:=]")
_ITEM_ID = re.compile(r"\bIT[A-Z]{2}_[A-Z0-9_]+\b", re.I)
_TOOL_SYNTAX = re.compile(
    r"\b(?:functions?|protoc)\b|to\s*=\s*tools\.|[\"']arguments[\"']|\bcall_id\b|"
    r"</?(?:tool_call|parameter)\b|\{\s*[\"']name[\"']",
    re.IGNORECASE,
)


def tool_leak(text: str, names: Collection[str]) -> bool:
    """Single words like 'look' and 'where' are ordinary speech without call syntax."""
    known = {name.casefold() for name in names}
    if _TOOL_SYNTAX.search(text) or _ITEM_ID.search(text):
        return True
    for match in re.finditer(r"\w+", text):
        word = match.group().casefold()
        if word in known and (not word.isalpha() or _CALL_SUFFIX.match(text, match.end())):
            return True
    return False


def to_game_text(text: str) -> str:
    """Plain spoken Unicode text with markdown marks removed and whitespace collapsed."""
    return _SPACES.sub(" ", _MARKDOWN.sub("", text)).strip()


def paragraph_end(text: str) -> int | None:
    """Where the first paragraph of `text` ends: the first blank line after some words; None if none."""
    start = len(text) - len(text.lstrip())
    end = text.find("\n\n", start)
    return end if end > start else None


_LETTERS = re.compile(r"[^\W\d_]+")
# what a model's answer may start with that the npc said already ("Хм... Хм, ты прав.")
_INTERJECTION = re.compile(
    r"^\s*(?:(?:(?:хм+|м+)(?:-м+)*|э+)(?:[.,!?…]+|(?=\s))|(?:ну|так|угу|ага)[.,!?…]+)\s*", re.IGNORECASE
)
_FIRST_SENTENCE = re.compile(r"[.!?…]+[\"»)]*\s")
_NOTHING = re.compile(r"^[\s—–\-.…]*$")  # the quick model's "—": nothing to say first
_PURE_SOUNDS = frozenset(
    "хм гм ха ой ли ого ага угу эх ох ах ух тьфу фу ишь ну э м о а что чего".split()
)


def is_pure_sound(text: str) -> bool:
    """Only interjections, including stretched letters ("хммм", "ааа")."""
    words = _LETTERS.findall(text.casefold())
    return bool(words) and all(re.sub(r"(.)\1+", r"\1", word) in _PURE_SOUNDS for word in words)


def first_words_outcome(text: str, previous: str = "") -> str:
    """Filters shared by the game and the trace replay, after `first_words` parsing."""
    if not text:
        return "nothing"
    words = _LETTERS.findall(text.casefold())
    if len(words) > REACTION_WORDS_MAX:
        return "too_long"
    if words == _LETTERS.findall(previous.casefold()):
        return "same"
    return "said"


def strip_said(line: str, said: str) -> str:
    """The first line of an answer without what the npc said at once: the same words again ("Что?! Что?!
    Орки?") or another "Хм..." ("Хм... Хм, ты прав.")."""
    if words := _LETTERS.findall(said):
        again = r"^\s*" + r"[\s,-]*".join(map(re.escape, words)) + r"[.,!?…]+\s*"
        line = re.sub(again, "", line, count=1, flags=re.IGNORECASE)
    rest = _INTERJECTION.sub("", line, count=1)
    return rest[:1].upper() + rest[1:] if rest else rest


def first_words(text: str) -> tuple[str, Mood | None]:
    """The quick model's first words, as said: up to the end of the first sentence (or blank line), the
    mood of its tag, the tags out; "" for its "—" (nothing to say first)."""
    tags = MoodTags()
    pieces = [*tags.feed(text), *tags.flush()]
    mood = next((p.mood for p in pieces if isinstance(p, MoodTag)), None)
    words = "".join(p for p in pieces if isinstance(p, str)).strip()
    if (end := paragraph_end(words)) is not None:
        words = words[:end]
    if (m := _FIRST_SENTENCE.search(words + " ")) is not None:
        words = words[: m.end()].strip()
    if _NOTHING.match(words):
        return "", None
    return words.lstrip("—–- "), mood  # "— Пошли тогда.": the dash of a written reply is not said


def svm_text(text: str) -> str:
    """An SVM line without parenthesized stage directions."""
    return re.sub(r"\([^)]*\)", "", text).strip()


def svm_hint(
    svm: str, text: str, *, target_name: str | None = None, self_target: bool = False,
    hint: str = SVM_HINT, events: Mapping[str, Any] | None = None,
) -> str:
    source = default_svm_events() if events is None else events
    event = source.get(svm.upper(), {}).get("event", "").format(
        target=f" — {target_name}" if target_name else "",
    )
    if not event:
        hint = hint.replace("Сейчас: {event}. ", "")
    return hint.format(
        event=event, text=svm_text(text) or text.replace("(", "").replace(")", "").strip(),
        to=f"обращаясь к {target_name}" if target_name and not self_target else "вслух",
    )


def line_duration(text: str) -> float:
    """Seconds the game gives a line (mirrors LineLibrary::durationFor in ai_bridge)."""
    return min(max(0.8 + 0.065 * len(text), 1.5), 12.0)


_FOLLOW_DELAY = re.compile(
    r"\b(?:если|когда|пока|сначала|потом|позже|попозже|завтра|послезавтра|подожди|погоди|"
    r"бы|останусь|остаюсь|никуда|ли|наверное|возможно|может|вряд)\b"
)
_FOLLOW_REFUSAL = re.compile(
    r"\bне\s+(?:иду|пойду|идем|пойдем|пошли|собираюсь|стану|могу|хочу|готов|следую|последую|"
    r"побегу|думаю|уверен)\b"
)
_FOLLOW_REPORTED = re.compile(r"\b(?:сказал|сказали|говорит|говорят|спросил|крикнул)\b")
_FOLLOW_LEADING = re.compile(r"\b(?:за мной|со мной|я поведу|я веду|я отведу|я покажу дорогу)\b")
_FOLLOW_ACCEPTED = re.compile(
    r"(?:^|[.!?;:—–,]\s*)(?:(?:да|ладно|хорошо|тогда|ну)\b[,\s]*)*"
    r"(?:пойдем(?:те)?|пошли|идем(?:те)?)\b|"
    r"\b(?:я\s+)?(?:иду|пойду|следую|отправляюсь)\s+(?:за тобой|с тобой)\b|"
    r"\bя\s+за тобой\b"
)
_FOLLOW_SHORT = re.compile(
    r"^(?:(?:да|ладно|хорошо|ну|ага|угу)\b[\s,.!—–-]*)*(?:я\s+)?(?:иду|пойду)\s*(?:$|[,!.…])"
)
_FOLLOW_LEAD = re.compile(
    r"(?:(?:да|ладно|хорошо|ну|ага|угу|тогда|давай)\b[\s,]*)*"
    r"(?:веди|ведите)(?:\s+(?:уж|же))?\s*[.!…]*"
)


_ASSENT = r"(?:(?:yes|sure|good|fine|all right|alright|ok(?:ay)?|very well)[,.!]\s+)?"
_TRAVEL_BLOCK = re.compile(
    r"""["“”«»?]|\b(?:if|unless|until|after|when|once|later|first|tomorrow|instead|maybe|"""
    r"gold|coins?|pay|paid|price|wait|stay here|changed my mind|can't|(?:i|we) won't|cannot)\b"
)


def _travel_promise(reply: str) -> str:
    """Keep the commitment separate from a trailing warning like 'But don't rush ahead.'"""
    text = reply.strip().lower().replace("’", "'")
    if _TRAVEL_BLOCK.search(text):
        return ""
    advice = (r"(?<=[.!…])\s+(?=(?:but )?(?:don't |do not |stay close\b|keep |watch |be careful\b|"
              r"i'll watch your back[.!…]*$))")
    parts = re.split(advice, text, maxsplit=1)
    if len(parts) == 2 and re.search(r"[.!…]\s+\w", parts[1]):
        return ""
    return parts[0]


_SEND = re.compile(
    r"(?:^|[,.!?;:—]\s*|\b(?:you to|you|please|you must|you should)\s+)"
    r"(?:go|travel|head|walk|report|make your way) (?:over )?to (?:the )?"
    r"([\w '’-]+?)(?= and | then | right now\b| now\b| please\b|[,.!?;:—]|$)", re.I
)
_DEPART = re.compile(
    r"\bi(?:'ll| will|'m| am) (?:go|head|travel|walk|report|make my way|going|heading|on my way)\b"
    r"(?=$|[.!…,;]| (?:there|now|(?:over )?to)\b)"
    r"(?! to (?:my|the|our) (?:chest|work|business|duties)\b)"
)
_INQUIRE = re.compile(
    r"\b(?:i(?:'ll| will| shall)|let me) (?:be )?(?:go )?"
    r"(?:ask(?:ing)?|question(?:ing)?|check with|speak to) "
    r"(?!(?:you|myself|again|around|one|no|for|a question)\b)\w+"
)


def visit_request(text: str) -> str:
    """Only recover a single immediate destination in a direct request."""
    text = text.strip().lower().replace("’", "'")
    if re.search(
        r"\b(?:not|don't|never|can't|won't|if|unless|later|tomorrow|after|instead|or|when|why|where)\b"
        r"|[\"“”«»]|\b(?:did|do|have) you\b|\band (?:go|travel|head|walk|report) to\b", text,
    ):
        return ""
    places = _SEND.findall(text)
    return places[0].strip() if len(places) == 1 else ""


def visit_agreement(destination: str, reply: str) -> bool:
    text = reply.lower().replace("’", "'")
    if not destination or not _DEPART.search(text):
        return False
    if re.search(r"""["“”«»?]|\b(?:if|unless|later|tomorrow|first|once|after|when|maybe|"""
                 r"""instead|gold|pay|can't|won't|cannot|not|with you|follow me)\b""", text):
        return False
    for action in _DEPART.finditer(text):
        tail = text[action.end():].lstrip()
        if tail and not re.match(r"[.!…,;]|(?:now|there)\b", tail):
            target = re.match(r"(?:over )?to (?:the )?([\w '’-]+?)(?= and | now\b|[,.!;:—]|$)", tail)
            if not target or target[1].strip() != destination:
                return False
    return True


def commitment(line: str) -> str:
    """Keep these promises out of speech and memory until the corresponding action succeeds."""
    text = line.lower().replace("’", "'")
    if _INQUIRE.search(text) or re.search(
        r"(?:^|[,—]\s*)question \w+ about\b|\blet me hear it from \w+'s own mouth\b", text
    ):
        return "ask_witness"
    if _DEPART.search(text) or re.search(
        r"\bi'll (?:see (?:to )?this (?:matter )?at|be there|meet \w+ there)\b", text
    ):
        return "visit"
    return ""


def guide_agreement(heard: str, reply: str) -> str:
    """Return a promised destination only for a direct invitation and a clear offer to lead."""
    if session_language() != "en":
        return ""
    request = heard.strip().lower().replace("’", "'")
    invitation = re.fullmatch(
        _ASSENT + r"(?:(?:let's|let us) go|lead the way|(?:please )?(?:(?:can|will|could) you )?"
        r"(?:lead|guide|take) (?:me|us))(?: to (?:the )?([\w '’-]+))?[.!?…]*", request
    )
    if not invitation:
        return ""
    match = re.fullmatch(
        _ASSENT + r"(?:i(?:'ll| will) (?:lead the way|(?:guide|lead|take) you)|follow me)"
        r" to (?:the )?([\w '’-]+)[.!…]*", _travel_promise(reply)
    )
    if not match or (invitation[1] and commands.words(invitation[1]) != commands.words(match[1])):
        return ""
    return match[1]


def follow_agreement(heard: str, reply: str, name: str = "") -> bool:
    """An invitation and an unconditional agreement to go, in these two lines specifically.

    A model's incidental "пойдём разберёмся" does not invite itself into the hero's party: the hero
    must have asked it to go. Refusals, conditions, later promises and somebody else's words do not
    commit the body either. Unclear pairs stay the conversational model's responsibility.
    """
    names = frozenset(commands.words(name))
    if session_language() == "en":
        request = heard.strip().lower().replace("’", "'")
        if not commands.follow_request(heard, names.__contains__) and not re.fullmatch(
            _ASSENT + r"(?:hey,? )?(?:follow me,? )?(?:let's|let us) go[.!…]*", request
        ):
            return False
        return bool(re.fullmatch(
            _ASSENT + r"(?:lead the way|(?:i'm )?right behind you(?:, then)?|"
            r"i(?:'ll| will) (?:follow you|come with you)|"
            r"i(?:'m| am) (?:coming|with you))[.!…]*",
            _travel_promise(reply),
        ))
    if not commands.follow_request(heard, names.__contains__):
        return False
    answer = reply.lower().replace("ё", "е").strip(" —–-")
    if (
        _FOLLOW_DELAY.search(answer)
        or _FOLLOW_REFUSAL.search(answer)
        or _FOLLOW_REPORTED.search(answer)
        or _FOLLOW_LEADING.search(answer)
        or re.search(
            r"\b(?:не сейчас|не с тобой|не за тобой|без меня|без тебя|без вас|иди сам|идите сами)\b", answer
        )
        or any(mark in answer for mark in ('"', "«", "»"))
        or re.match(r"нет\b(?!\s+проблем\b)", answer)
    ):
        return False
    sentences = re.split(r"(?<=[.!?…])\s+", answer)
    return any(
        bool(
            _FOLLOW_ACCEPTED.search(line)
            or _FOLLOW_SHORT.match(line)
            or _FOLLOW_LEAD.fullmatch(line)
        )
        for line in sentences
        if not line.endswith("?")
    )


_SENTENCE_END = re.compile(r"(?<=[.!?…])[\"»)]*\s+")
_CLAUSE_END = re.compile(r"(?<=[,;:—–])\s+")
_WORD = re.compile(r"\S+\s+")
FIRST_CLAUSE_MIN = 12  # a first line cut at a comma is at least this long
FIRST_WORDS_MAX = 10  # ...or cut after this many words when there is no punctuation
# a cut never leaves one of these at the end of the first line ("вместе с" | "армией")
_FUNCTION_WORDS = frozenset(
    "а и но да или что чтобы как когда если не же ли бы "
    "в во на с со к ко по о об от до из за для у при без над под".split()
)


class SentenceSplitter:
    """Cuts streamed text into subtitle lines: whole sentences, merged if short, split if too long.
    `first_min_len` lets the first line go out sooner (with TTS it is voiced before it is heard);
    `first_clause` goes further: the first line ends at the first clause (a comma) or after a few
    words, whichever comes first."""

    def __init__(
        self,
        min_len: int = 24,
        max_len: int = 200,
        first_min_len: int | None = None,
        first_clause: bool = False,
    ) -> None:
        self.min_len = min_len
        self.max_len = max_len
        self.first_min_len = 1 if first_clause else min_len if first_min_len is None else first_min_len
        self.first_clause = first_clause
        self._emitted = False
        self._buf = ""

    def _first_cut(self) -> int | None:
        cuts = []
        if m := _SENTENCE_END.search(self._buf):
            cuts.append(m.end())
        for m in _CLAUSE_END.finditer(self._buf):
            if len(self._buf[: m.end()].strip()) >= FIRST_CLAUSE_MIN:
                cuts.append(m.end())
                break
        words = list(_WORD.finditer(self._buf))
        n = FIRST_WORDS_MAX
        while n <= len(words) and words[n - 1].group().strip().lower() in _FUNCTION_WORDS:
            n += 1
        if n <= len(words):
            cuts.append(words[n - 1].end())
        return min(cuts) if cuts else None

    def feed(self, text: str) -> list[str]:
        self._buf += text
        out: list[str] = []
        if self.first_clause and not self._emitted and (cut := self._first_cut()) is not None:
            out.append(self._buf[:cut].strip())
            self._buf = self._buf[cut:]
            self._emitted = True
        start = 0
        pending = ""
        for m in _SENTENCE_END.finditer(self._buf):
            pending += self._buf[start : m.end()]
            start = m.end()
            if len(pending.strip()) >= (self.min_len if self._emitted or out else self.first_min_len):
                out.extend(self._limit(pending))
                pending = ""
        self._buf = pending + self._buf[start:]
        self._emitted = self._emitted or bool(out)
        return out

    def flush(self) -> list[str]:
        rest, self._buf = self._buf, ""
        return self._limit(rest) if rest.strip() else []

    def _limit(self, sentence: str) -> list[str]:
        sentence = sentence.strip()
        parts = []
        while len(sentence) > self.max_len:
            cut = sentence.rfind(", ", 0, self.max_len)
            cut = cut + 1 if cut > self.min_len else sentence.rfind(" ", 0, self.max_len)
            if cut <= 0:
                cut = self.max_len
            parts.append(sentence[:cut].strip())
            sentence = sentence[cut:].strip()
        if sentence:
            parts.append(sentence)
        return parts


# The model starts a reply (or a sentence where the mood changes) with a tag: "[angry] Опять ты?". Russian
# words and near synonyms are taken too: the model sometimes writes them.
MOOD_TAG_MAX = 24  # bound candidate tags even if a stage direction never closes
_MOOD_ALIASES: dict[str, Mood] = {
    "calm": "neutral",
    "спокойно": "neutral",
    "спокойствие": "neutral",
    "нейтрально": "neutral",
    "happy": "friendly",
    "smile": "friendly",
    "дружелюбно": "friendly",
    "приветливо": "friendly",
    "радость": "friendly",
    "улыбка": "friendly",
    "anger": "angry",
    "злость": "angry",
    "гнев": "angry",
    "сердито": "angry",
    "раздражение": "angry",
    "враждебно": "hostile",
    "угроза": "hostile",
    "презрение": "hostile",
    "fear": "afraid",
    "scared": "afraid",
    "страх": "afraid",
    "испуг": "afraid",
    "испуганно": "afraid",
    "hurt": "pain",
    "боль": "pain",
}


def mood_of(tag: str) -> Mood | None:
    t = tag.strip().lower()
    for mood in MOODS:
        if t == mood:
            return mood
    return _MOOD_ALIASES.get(t)


_CUE_ALIASES: dict[str, Cue] = {
    "flash": "flash", "вспышка бровей": "flash",
    "doubt": "doubt", "сомнение": "doubt",
    "smirk": "smirk", "ухмылка": "smirk",
    "press": "press", "поджатые губы": "press",
    "disgust": "disgust", "брезгливость": "disgust",
    "squint": "squint", "прищур": "squint",
    "frown": "frown", "хмурится": "frown",
    "chin": "chin", "подбородок": "chin",
    "wince": "wince", "поморщился": "wince",
    "glance": "glance", "взгляд в сторону": "glance", "отвёл взгляд": "glance",
    "roll": "roll", "закатил глаза": "roll",
}


@dataclass(frozen=True)
class MoodTag:
    mood: Mood


@dataclass(frozen=True)
class CueTag:
    cue: Cue


@dataclass(frozen=True)
class FeltTag:
    felt: Mood


@dataclass(frozen=True)
class BracketFragment:
    raw: str


SpeechPiece = str | MoodTag | CueTag | FeltTag | BracketFragment


_ELEMENT = re.compile(r"<(/?)([a-zA-Z_][\w.:-]*)[^<>]*>")


class ToolMarkup:
    """Keep XML calls and their arguments out of speech, even across token and line breaks."""

    def __init__(self) -> None:
        self._partial = ""
        self._outer = ""
        self._depth = 0

    def feed(self, text: str) -> str:
        if not self._partial and "<" not in text:
            return "" if self._outer else text
        text = self._partial + text
        self._partial = ""
        out = []
        start = 0
        for tag in _ELEMENT.finditer(text):
            name = tag[2].casefold()
            if not self._outer:
                out.append(text[start:tag.start()])
                out.append(" ")
                if not tag[1] and not tag[0].endswith("/>"):
                    self._outer = name
                    self._depth = 1
            elif name == self._outer and not tag[0].endswith("/>"):
                self._depth += -1 if tag[1] else 1
                if not self._depth:
                    self._outer = ""
            start = tag.end()
        tail = text[start:]
        if (pos := tail.rfind("<")) >= 0 and re.fullmatch(r"</?(?:[a-zA-Z_][^<>]*)?", tail[pos:]):
            self._partial = tail[pos:]
            tail = tail[:pos]
        if not self._outer:
            out.append(tail)
        return "".join(out)


def clean_tool_text(text: str) -> str:
    """Keep written-out calls out of subsequent prompts, including earlier saved replies."""
    return _ITEM_ID.sub("", ToolMarkup().feed(text)).strip() if "<" in text else text


class MoodTags:
    """Strip bracketed asides from speech and turn short, complete tags into animation cues."""

    def __init__(self, *, keep_fragments: bool = False) -> None:
        self._markup = ToolMarkup()
        self._keep_fragments = keep_fragments
        self._depth = 0
        self._tag: str | None = None

    def feed(self, text: str) -> list[SpeechPiece]:
        text = self._markup.feed(text)
        out: list[SpeechPiece] = []
        start = 0
        for i, char in enumerate(text):
            if char == "[":
                if not self._depth:
                    if start < i:
                        out.append(text[start:i])
                    start = i
                self._tag = None if self._depth else ""
                self._depth += 1
            elif self._depth and (
                char == "]" or (char == ")" and self._tag and self._tag.isalpha())
            ):  # A single mood word sometimes ends with a mismatched parenthesis.
                self._depth -= 1
                if self._depth:
                    continue
                if self._keep_fragments:
                    out.append(BracketFragment(text[start : i + 1]))
                start = i + 1
                tag, self._tag = self._tag, None
                if tag is None:
                    continue
                if (mood := mood_of(tag)) is not None:
                    out.append(MoodTag(mood))
                elif (cue := _CUE_ALIASES.get(tag.strip().lower())) is not None:
                    out.append(CueTag(cue))
                elif tag.strip().lower().startswith("felt:"):
                    felt = mood_of(tag.strip()[5:])
                    if felt is not None and felt != "neutral":
                        out.append(FeltTag(felt))
            elif self._tag is not None:
                self._tag = self._tag + char if len(self._tag) < MOOD_TAG_MAX else None
        if not self._depth and start < len(text):
            out.append(text[start:])
        elif self._depth and self._keep_fragments and start < len(text):
            out.append(BracketFragment(text[start:]))
        return out

    def flush(self) -> list[SpeechPiece]:
        self._markup = ToolMarkup()
        self._depth = 0
        self._tag = None
        return []


# --- conversation -------------------------------------------------------------------


def game_time(snap: Snapshot | None) -> str | None:
    if snap is None:
        return None
    w = snap.world
    return f"day {w.day + 1}, {w.hour:02d}:{w.minute:02d}"
