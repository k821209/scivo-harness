"""A turn that ends on a promise.

A small local model writes a sentence to the user and its turn is over: in
two sessions, 195 assistant messages, not one carried words AND a tool call,
and of 43 turns one made a call after it had spoken (feedback 02339140ad2d,
2026-12-02). So "I'll check and let you know" is the end — nothing checks,
nothing lets anyone know, and the person finds out by asking. The cure is not
a line in the prompt: "say it, then do it" asks for the one thing the model
cannot do.

`promised(text)` says whether the last thing said is such a promise. It is a
list of phrasings, which is the weak kind of rule — it will miss a wording
nobody thought of — so what decides whether the turn is held is not this
alone (guardrails.Guardrails.on_stop): the session must be on a small local
model, and nothing may be on its way to wake it. What this function is
careful about is the other direction, because holding the wrong turn pushes
the model to act:

- a turn that ends by ASKING is a turn that ended properly;
- an offer that waits for the user ("say the word and I'll set that up",
  "원하면 해줄게") is not a promise to do it now.
"""
from __future__ import annotations

import re

# How much of the end is read: a promise three paragraphs up, followed by a
# report of what was done, is not how the turn ended.
TAIL_SENTENCES = 2

_SENTENCE_END = re.compile(r"(?<=[.!?。！？…~])\s+|\n+")
# Lines that trail a turn's last words without being them: the items of a
# list, a code fence, a quotation. A promise followed by a sketch of the
# command it will run is still how the turn ended.
_TRAILER = re.compile(r"^\s*(?:[-*•]\s+|\d+[.)]\s+|```|>\s)")
_DECORATION = re.compile(r"[\s*_`>#\-–—•·\"'“”‘’()\[\]]+|[\U0001F000-\U0001FAFF☀-➿‍️⏩-⏺]+")

# The user is being asked, or the offer waits on them.
_QUESTION = re.compile(r"[?？]\s*$|(까요|을까|할까|ㄹ까|나요|는지|니|래|죠|지)\s*[?？]\s*$")
_WAITS_ON_USER = re.compile(
    # "-(으)시면", "-신다면", "주시는 대로": the honorific conditional is said TO
    # someone, so its condition is the user's to meet; "끝나면", "나오면" are
    # conditions on an event and are not here.
    r"시면|신다면|주시는\s*대로|주신\s*(?:뒤|후|다음)|받은\s*(?:뒤|후|다음)에(?:만)?"
    r"|(?:원하|필요하|괜찮|좋[으다]|말해|말씀|알려\s*주|허락|승인|수락|동의|확인해\s*주|골라|고르|정해|시키|하라고|라고\s*하|된다고\s*하|돌린다|한다)[가-힣\s]{0,8}면"
    r"|(?:지시|말씀|요청|승인|허락|답|대답|결정|선택)[이가을를]?\s*(?:있으면|오면|주면|받으면|나면)"
    r"|주면\b|해\s*줘야|알려\s*줘|말해\s*줘|골라\s*줘|정해\s*줘|말씀만|여쭙"
    r"|(?:알려|말씀해|말해|골라|정해|확인해|답해|허락해|승인해)\s*주세요"
    r"|\bif you\b|\bonce you\b|\bwhen you(?:'re| are)? ready\b|\bsay (?:the word|go|so)\b"
    r"|\blet me know\b|\btell me\b|\bjust say\b|\byour call\b|\bup to you\b|\bwith your (?:ok|okay|go-ahead|approval)\b",
    re.IGNORECASE)

# English: the speaker's own future action, or a request to wait for it.
_PROMISE_EN = re.compile(
    r"\b(?:one (?:moment|sec(?:ond)?|minute)|hang on|hold on|please wait|bear with me|stand by|stay tuned"
    r"|give me a (?:moment|sec(?:ond)?|minute)|working on it|on it now"
    r"|i(?:'ll| will) (?:now |just |go |then |quickly |immediately )?(?:get back|let you know|report back|update you|check"
    r"|start|begin|run|fix|look|dig|investigate|do|take|handle|get|find|try|make|write|launch|kick|set|render|generate)\w*"
    r"|i(?:'m| am) (?:going to|about to|now going to)\b|let me \w+"
    r"|(?:starting|kicking off|launching|running|rendering|generating) (?:it |that |this )?(?:now|right away)\b)",
    re.IGNORECASE)

# Korean. The volitional ending "-ㄹ게(요)" is a syllable closed with ㄹ, then
# 게, at the end of a clause — "길게 설명했다" has the same two syllables with a
# word after them.
_WAIT_KO = re.compile(r"기다려|기다리[세시]|잠시만|잠깐만|조금만|금방\s|곧\s")
_DECLARE_KO = re.compile(
    r"(?:들어간다|들어갑니다|들어갈게|시작한다|시작합니다|진행한다|진행합니다|착수한다|착수합니다|해\s*볼\s*거야|할\s*거야|놓을\s*거야)")
_WILL_KO = re.compile(r"(?<!모르)(?<!좋)(?<!알)(?<![있없되])겠(?:습니다|어요|음)")
_CLAUSE_END = re.compile(r"^(요)?(?:[!.~…,:*]|\s*$|\s*[\U0001F000-\U0001FAFF☀-➿⏩-⏺])")


def _volitional(sentence: str) -> bool:
    for i, ch in enumerate(sentence[:-1]):
        if sentence[i + 1] != "게" or not ("가" <= ch <= "힣"):
            continue
        if (ord(ch) - 0xAC00) % 28 == 8 and _CLAUSE_END.match(sentence[i + 2:]):
            return True
    return False


def _declares(sentence: str) -> bool:
    """"명령 날린다!", "이번엔 성공시킨다!": the plain present, exclaimed, of
    something the speaker is about to do — a syllable closed with ㄴ, then 다,
    then "!". With a full stop it is a statement ("테스트가 통과한다.")."""
    for i, ch in enumerate(sentence[:-1]):
        if sentence[i + 1] != "다" or not ("가" <= ch <= "힣"):
            continue
        if (ord(ch) - 0xAC00) % 28 == 4 and re.match(r"\s*!", sentence[i + 2:]):
            return True
    return False


def _body(text: str) -> str:
    """The text without the list or code it trails off into. A
    text that is nothing but those is read as it is."""
    lines = (text or "").strip().splitlines()
    kept = list(lines)
    while kept and (not kept[-1].strip() or _TRAILER.match(kept[-1])):
        kept.pop()
    return "\n".join(kept if kept else lines)


def _sentences(text: str) -> list[str]:
    parts = [p.strip() for p in _SENTENCE_END.split(_body(text))]
    return [p for p in parts if _DECORATION.sub("", p)]


def _is_promise(sentence: str) -> bool:
    return bool(_PROMISE_EN.search(sentence) or _volitional(sentence) or _WAIT_KO.search(sentence)
                or _DECLARE_KO.search(sentence) or _WILL_KO.search(sentence) or _declares(sentence))


def promised(text: str) -> str | None:
    """The sentence the turn ended on, if it is a promise to do something or a
    request to wait for it; None if it is not, or if the turn ended by asking
    or by leaving the next move to the user."""
    sentences = _sentences(text)
    if not sentences:
        return None
    last = sentences[-TAIL_SENTENCES:]
    bare = _DECORATION.sub(" ", last[-1]).strip()
    if _QUESTION.search(bare) or _QUESTION.search(last[-1].rstrip("*_ ")):
        return None
    for sentence in reversed(last):
        if _WAITS_ON_USER.search(sentence):
            return None
    for sentence in reversed(last):
        if _is_promise(sentence):
            return sentence
    # The words before the list were not a promise — the list may be: a turn
    # that ends "1. find it again  2. then run it!" has said what it will do
    # in its last item. A list of results or of choices has no such item.
    lines = [line for line in (text or "").strip().splitlines() if line.strip()]
    if lines and _TRAILER.match(lines[-1]):
        item = _SENTENCE_END.split(lines[-1].strip())
        item = [part for part in item if _DECORATION.sub("", part)]
        if item and not _QUESTION.search(_DECORATION.sub(" ", item[-1]).strip()) \
                and not _WAITS_ON_USER.search(lines[-1]) and _is_promise(lines[-1]):
            return lines[-1].strip()
    return None
