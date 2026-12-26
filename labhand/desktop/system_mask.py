"""Hide what looks like a secret in command lines and log lines. A help, not a guarantee: a secret that no name
announces and that has no known form stays readable. Standard library only."""
import re
import unicodedata

HIDDEN = "***"
LIMIT = 50000                              # characters of one text that the rules look at
CUT = "\u2026 [cut, "                       # then the number of characters left out
_STRONG = (r"passw(?:or)?d|passphrase|passcode|pwd|token|secret|credential|authorization|cookie|"
           r"(?:api|access|private|secret|signing|encryption|license|ssh|master|account|auth)[-_. ]?key")
# weak words are also parts of plain ones (monkey, author, bypass): only as a word of their own
# every repeat has a bound, so that a very long word costs no more than a long text
_NAME = rf"(?:(?:{_STRONG})[\w.-]{{0,40}}|(?<![^\W_])(?:key|auth|pass)s?)"
_QUOTED = r"\\\"(?:(?!\\\").)*(?:\\\")?|\"(?:[^\"\\]|\\.)*\"?|'(?:[^'\\]|\\.)*'?"
_NO_OPTION = r"(?!--|-\w(?:\s|\Z))"         # behind a scheme (--auth basic --realm x) an option keeps its name
_SCHEME = rf"(?:(?:bearer|basic|digest|token|negotiate)[ \t]+{_NO_OPTION})?"
_VALUE = rf"{_SCHEME}(?:{_QUOTED}|[^\s\"']\S*)"
_PLAIN = (r"for|from|to|of|in|on|at|by|and|or|with|has|have|had|be|been|was|is|are|not|no|will|must|should|may|can|"
          r"authentication|auth|manager|service|storage|store|file|agent|prompt|expired|expires|expiry|changed|check|"
          r"accepted|rejected|required|refresh|refreshed|request|requested|update|updated|dialog|the|a|an|it|its")
_RULES = [(re.compile(p, re.I | re.S), r) for p, r in (
    (r"(-----BEGIN [A-Z ]*PRIVATE KEY-----).*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", rf"\1{HIDDEN}"),
    (r"([a-z][a-z0-9+.-]{0,20}://[^\s/:@]*:)[^\s/@]+@", rf"\1{HIDDEN}@"),
    (rf"({_NAME}\\?[\"']?[ \t]*(?:=>|:=|=|:)[ \t]*){_VALUE}", rf"\1{HIDDEN}"),
    # an option with such a name is not a value: the one before it is a switch (--ask-password --password x)
    (rf"((?<![\w.-])--?(?:[\w.-]{{0,60}}?){_NAME}[ \t]+)(?!--[\w.-]{{0,60}}?{_NAME}(?:[\s=:]|\Z)){_VALUE}",
     rf"\1{HIDDEN}"),
    (rf"(\b(?:password|passwd|passphrase|passcode|token|secret)[ \t]+(?:(?:is|was)[ \t]+)?)"
     rf"(?!(?:{_PLAIN})\b|\*\*\*)(?:{_QUOTED}|[\w$!#%&*+/@^~]\S*)", rf"\1{HIDDEN}"),
    (rf"(\bbearer[ \t]+)(?!\*\*\*){_NO_OPTION}[^\s\"',;]+", rf"\1{HIDDEN}"),
    (r"(\bbasic[ \t]+)[a-z0-9+/_-]{16,}=*", rf"\1{HIDDEN}"),
)]
_KNOWN = re.compile(r"\b(?:gh[pousr]_\w{16,}|github_pat_\w{16,}|glpat-[\w-]{16,}|sk-[\w-]{16,}|xox[abeprs]-[\w-]{8,}|"
                    r"A[KS]IA[0-9A-Z]{16}|eyJ[\w-]{8,800}\.[\w-]+(?:\.[\w-]*)?)")
_FLAG = re.compile(rf"-{{0,2}}[\w.-]{{0,60}}?{_NAME}:?", re.I)
_PAIR = re.compile(rf"(-{{0,2}}[\w.-]{{0,60}}?{_NAME}[=:]).+", re.I | re.S)

# What a terminal obeys and does not show (ECMA-48 and the older two-character codes, in 7 and 8 bit). The text of a
# title or another string ends at any control character, so nothing is looked at twice, however many begin.
_ESCAPES = re.compile(
    r"(?:\x1b[\]P_^Xk]|[\x90\x98\x9d-\x9f])[^\x00-\x07\x0e-\x1f\x7f-\x9f]*(?:\x07|\x1b\\|\x9c)|"   # strings
    r"(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]|"      # colours, movements
    r"\x1b[ -/]*[0-~]")                       # character sets, and all of two characters
# The control characters left after that go. Those that part words become a blank: a name begins behind them.
_CONTROLS = {c: None for c in (*range(32), *range(127, 160)) if c not in (9, 10)}
_CONTROLS.update(dict.fromkeys((0, 11, 12, 13, 28, 29, 30, 31, 0x85), " "))
_SCHEMES = ("bearer", "basic", "digest", "negotiate")
_OPTION = re.compile(r"--.*|-\w", re.S)


def _plain(text):
    """Without what nobody sees: between a name and its value it would keep the rules from seeing them together."""
    if not text.isascii():
        text = "".join(c for c in text if unicodedata.category(c) != "Cf")
    return _ESCAPES.sub("", text).replace("\r\n", "\n").translate(_CONTROLS)


def _cut(text):
    """(the text up to LIMIT, what to say about the rest)."""
    if len(text) <= LIMIT:
        return text, ""
    end = LIMIT
    while end and not text[end - 1].isspace():     # half a word can be a secret that no rule knows any more
        end -= 1
    end = end or LIMIT
    return text[:end], f"{CUT}{len(text) - end} more characters]"


def _rules(text):
    for pattern, put in _RULES:
        text = pattern.sub(put, text)
    return _KNOWN.sub(HIDDEN, text)


def mask(text):
    text, rest = _cut(_plain(text))
    return _rules(text) + rest


def mask_argv(argv):
    """A command line as one text. The arguments are looked at one by one first, since a value may hold blanks."""
    out, hide, behind_scheme, size, rest = [], False, False, 0, ""
    for n, one in enumerate(map(_plain, argv)):
        if size >= LIMIT:
            rest = f"{CUT}{len(argv) - n} more arguments]"
            break
        size += len(one) + 8                   # an argument costs time also when it is empty
        # a switch (--ask-password) takes no value: what follows it can be the option that has one
        if hide and not (_OPTION.fullmatch(one) if behind_scheme else
                         one.startswith("--") and (_FLAG.fullmatch(one) or _PAIR.fullmatch(one))):
            out.append(HIDDEN)
            hide = behind_scheme = one.lower() in _SCHEMES     # --auth Bearer x
            continue
        if pair := _PAIR.fullmatch(one):
            out.append(pair[1] + HIDDEN)
        else:
            out.append(mask(one))
        behind_scheme = one.lower() == "bearer"
        hide = behind_scheme or one.startswith("-") and bool(_FLAG.fullmatch(one))
    return mask(" ".join(out)) + rest
