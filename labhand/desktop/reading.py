"""Text read from the picture of the hidden screen (ui_read), for what the accessibility tree does not tell. Runs in the
helper; tesseract does the reading, as a child with a time limit that gets the picture by a pipe.

What is read is data from outside. It is masked before anything looks at it, also before `find` does, so that a search
cannot tell what was hidden.
"""
import contextlib
import ctypes
import difflib
import os
import re
import resource
import signal
import statistics
import subprocess
import threading
import time
import unicodedata

try:
    from . import paper, system_mask
except ImportError:                        # run by the system's Python inside the session
    import paper
    import system_mask

READ_S = 20
ENLARGE, PIXELS_MAX = 2, 9_000_000         # small letters are read better twice as large; a huge screen as it is
SURE = 30                                  # tesseract's confidence, 0 to 100, below which a word is noise
LINES_MAX, CHARS_MAX, LINE_MAX, FOUND_MAX = 150, 8000, 200, 20
GAP, SAME_ROW = 1.8, 12                    # in heights of a line: words so far apart are two texts; one row of a form
LIKE = 0.75
ALIKE = 0.4                                # two readings of one word: `str` and `sử`
_KEY = re.compile(r"\b(BEGIN|END)\b.{0,30}PRIVATE.{0,3}KEY", re.I)
_D = {0x111: "d", 0x110: "D"}              # no accent for Unicode
_prctl = ctypes.CDLL(None).prctl


class NotRead(Exception):
    def __init__(self, reason, status="refused"):
        super().__init__(reason)
        self.status = status


def _alone(parent):
    """In the child, before it becomes tesseract: it yields to others and ends with us, whatever happens to us."""
    os.nice(10)
    resource.setrlimit(resource.RLIMIT_CPU, (int(READ_S) + 5,) * 2)
    _prctl(1, signal.SIGKILL)              # PR_SET_PDEATHSIG
    if os.getppid() != parent:
        os._exit(1)


def _run(argvs, data, end):
    """[(return code, output, errors)] of commands that run side by side and get the same input."""
    env = {**os.environ, "OMP_THREAD_LIMIT": "1"}      # more threads cost more and are hardly faster
    parent, made, out = os.getpid(), [], {}

    def talk(i):
        try:
            out[i] = made[i].communicate(data, timeout=max(0.1, end - time.monotonic()))
        except (subprocess.TimeoutExpired, OSError):
            pass
    try:
        for argv in argvs:                 # all are started before there is a second thread
            made.append(subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                         env=env, preexec_fn=lambda: _alone(parent)))
        threads = [threading.Thread(target=talk, args=(i,), daemon=True) for i in range(1, len(made))]
        for t in threads:
            t.start()
        talk(0)
        for t in threads:
            t.join()
        if len(out) < len(made):
            raise subprocess.TimeoutExpired(argvs[0], 0)
        return [(p.returncode, *out[i]) for i, p in enumerate(made)]
    finally:
        for p in made:
            if p.poll() is None:
                p.kill()
                p.wait()
            for pipe in (p.stdin, p.stdout, p.stderr):
                with contextlib.suppress(OSError):
                    pipe.close()


def ready(program, langs, end):
    """Refuse, with the line that installs it, unless the program and all the languages are there."""
    packages = " ".join(["tesseract-ocr", *(f"tesseract-ocr-{one.replace('_', '-').lower()}" for one in langs)])
    line = f"an administrator can install it: sudo apt install {packages}"
    try:
        [(_, out, _)] = _run([[program, "--list-langs"]], b"", min(end, time.monotonic() + 10))
    except OSError:
        raise NotRead(f"the text recogniser {program} is not installed; {line}") from None
    except subprocess.TimeoutExpired:
        raise NotRead("the text recogniser did not answer in time", "unverified") from None
    have = set(out.decode("utf-8", "replace").split("\n")[1:])
    if lacking := [one for one in langs if one not in have]:
        raise NotRead(f"tesseract has no language {', '.join(lacking)}; {line}")


def _words(table):
    """{line: [(text, (left, top, right, bottom), confidence)]} from tesseract's table, in pixels of the page."""
    out = {}
    for row in table.decode("utf-8", "replace").split("\n")[1:]:
        cell = row.rstrip("\r").split("\t", 11)
        if len(cell) == 12 and cell[0] == "5" and cell[11].strip() and float(cell[10]) >= SURE:
            x, y, width, height = map(int, cell[6:10])
            text = " ".join(unicodedata.normalize("NFC", cell[11]).split())
            out.setdefault(tuple(cell[1:5]), []).append((text, (x, y, x + width, y + height), float(cell[10])))
    return out


def _bare(text):
    """Without accents."""
    text = unicodedata.normalize("NFD", text.translate(_D))
    return "".join(c for c in text if not unicodedata.combining(c))


def _marks(text):
    """How many accents it has; one letter may carry two."""
    return sum(unicodedata.combining(c) > 0 or c in "đĐ" for c in unicodedata.normalize("NFD", text))


def _accented(words, others):
    """Together with another language the English model wins on short texts and drops the accents or takes an accented
    letter for others. So the word that the accents' own language read at the same place is taken instead when it has
    the same letters and more accents, or is alike, has accents and was read with no less confidence."""
    there = [w for line in others.values() for w in line if _marks(w[0])]
    for line in words.values():
        for i, (text, box, sure) in enumerate(line):
            for other, place, surer in there:
                if abs(place[0] - box[0]) < 12 and abs(place[1] - box[1]) < 16 and _marks(other) > _marks(line[i][0]):
                    one, two = _bare(text), _bare(other)
                    if one == two or (surer >= sure and abs(place[2] - box[2]) < 12 and difflib.SequenceMatcher(
                            None, one, two, autojunk=False).ratio() >= ALIKE):
                        line[i] = (other, box, sure if one == two else surer)
    return words


def _around(words):
    boxes = [w[1] for w in words]
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def _texts(tables):
    """The texts as lists of words, from the top down. Words far apart in a line are two texts: two buttons."""
    out = []
    lines = _words(tables[0])
    for more in tables[1:]:
        lines = _accented(lines, _words(more))
    for words in lines.values():
        words.sort(key=lambda w: w[1][0])
        high, part = statistics.median(w[1][3] - w[1][1] for w in words), []
        for w in words:
            if part and w[1][0] - part[-1][1][2] > GAP * high:
                out.append(part)
                part = []
            part.append(w)
        out.append(part)
    rows = []                              # texts side by side, each from left to right
    for text in sorted(out, key=lambda t: sum(_around(t)[1::2])):
        middle = sum(_around(text)[1::2]) / 2
        row = next((r for r in rows[-3:] if _around(r[0])[1] < middle < _around(r[0])[3]), None)
        if row:
            row.append(text)
        else:
            rows.append([text])
    return [sorted(row, key=lambda t: _around(t)[0]) for row in rows]


def _masked(words):
    """The words as they may be shown. What the mask replaced becomes one word that covers the place of all of it."""
    plain = " ".join(w[0] for w in words)
    if (shown := system_mask.mask(plain)) == plain:
        return words
    before, after, out = [t for w in words for t in w[0].split()], shown.split(), []
    for kind, a, b, c, d in difflib.SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        if kind == "equal":
            out += words[a:b]
        elif c < d:
            behind = words[a:b] or words[max(0, a - 1):a] or words[:1]
            out.append((" ".join(after[c:d]), _around(behind), min(w[2] for w in behind)))
    return out


def _safe(rows):
    """The texts without secrets. A name and its value may be two texts of one row, so near ones are masked together."""
    out, key = [], None
    for row in rows:
        near = []
        for text in row:
            box = _around(text)
            if near and box[0] - _around(near[-1])[2] <= SAME_ROW * (box[3] - box[1]):
                near.append(text)
            else:
                near = [text]
                out.append(near)
    texts = []
    for near in out:
        shown = _masked([w for text in near for w in text])
        lefts = [_around(text)[0] for text in near[1:]] + [float("inf")]
        for start, stop in zip([float("-inf"), *lefts], lefts):
            if part := [w for w in shown if start <= w[1][0] < stop]:
                box, said = _around(part), _KEY.search(" ".join(w[0] for w in part))
                if key and not said and box[0] < key[2] and key[0] < box[2]:
                    part = [(system_mask.HIDDEN, box, min(w[2] for w in part))]
                elif said:
                    key = box if said[1].upper() == "BEGIN" else None
                texts.append(part)
    return texts


def _fold(text):
    """Without case and accents: those are what is misread first."""
    return _bare(text).casefold()


def _hits(words, want):
    """[(how good: 0 the whole text, 1 a part, 2 but for accents, 3 only like it; how unlike; the words)]."""
    want = " ".join(want.split())
    for rank, change in ((1, lambda t: unicodedata.normalize("NFC", t).casefold()), (2, _fold)):
        looked, texts = change(want), [change(w[0]) for w in words]
        whole, out, at = " ".join(texts), [], 0
        while looked and (at := whole.find(looked, at)) >= 0:
            place, hit = 0, []
            for w, text in zip(words, texts):
                if place < at + len(looked) and at < place + len(text):
                    hit.append(w)
                place += len(text) + 1
            out.append((0 if rank == 1 and whole == looked else rank, 0.0, hit))
            at += len(looked)
        if out:
            return out
    looked, best = _fold(want), None
    for size in {max(1, n) for n in range(len(want.split()) - 1, len(want.split()) + 2)}:
        for i in range(len(words) - size + 1):
            like = difflib.SequenceMatcher(None, looked, _fold(" ".join(w[0] for w in words[i:i + size])),
                                           autojunk=False).ratio()
            if like >= LIKE and (not best or 1 - like < best[1]):
                best = (3, 1 - like, words[i:i + size])
    return [best] if best else []


def _row(words, scale, origin, **more):
    text = " ".join(w[0] for w in words)
    left, top, right, bottom = (v / scale + origin[i % 2] for i, v in enumerate(_around(words)))
    cut = f"(+{len(text) - LINE_MAX} characters)" if len(text) > LINE_MAX else ""
    return {"text": text[:LINE_MAX] + cut, "x": int((left + right) / 2), "y": int((top + bottom) / 2),
            "box": [round(left), round(top), round(right - left), round(bottom - top)],
            "confidence": round(statistics.mean(w[2] for w in words)), **more}


def answer(tables, scale, origin, want=""):
    """What the tool says about tesseract's tables. `scale`: pixels of the page to one of the screen."""
    texts = _safe(_texts(tables))
    if want:
        hits = [(rank, unlike, -statistics.mean(w[2] for w in hit), n, hit, text)
                for n, text in enumerate(texts) for rank, unlike, hit in _hits(text, want)]
        hits.sort(key=lambda h: h[:4])
        rows = []
        for rank, _, _, _, hit, text in hits[:FOUND_MAX]:
            more = {"match": ("whole", "part", "accents differ", "similar")[rank]}
            if len(hit) < len(text):
                more["line"] = " ".join(w[0] for w in text)[:LINE_MAX]
            rows.append(_row(hit, scale, origin, **more))
        out = {"lines": rows, "missing": max(0, len(hits) - FOUND_MAX)}
        if not rows:
            return {**out, "reason": "nothing matches; without `find` you see all that was read"}
        if hits[0][0] == 3:
            return {**out, "status": "unverified", "reason": "only similar text was read: compare `text`"}
        return out
    rows, size = [], 0
    for text in texts:
        row = _row(text, scale, origin)
        size += len(row["text"])
        if len(rows) == LINES_MAX or size > CHARS_MAX:
            break
        rows.append(row)
    out = {"lines": rows, "missing": len(texts) - len(rows)}
    if out["missing"]:
        out["reason"] = f"cut: {out['missing']} more lines; use find, a window or a ref"
    return out if rows else {**out, "reason": "no text was read"}


def recognise(program, langs, grey, size, big, big_size, end):
    """Tesseract's tables for a grey picture, given as it is and enlarged: that of all languages, and that of Vietnamese
    alone when it is one of several."""
    data = b"P5 %d %d 255\n" % big_size + paper.page(grey, *size, big, *big_size)
    argvs = [[program, "-", "-", "-l", one, "--psm", "11",      # 11: texts here and there, in no order
              "--dpi", str(96 * big_size[0] // size[0]), "tsv"]
             for one in ("+".join(langs), *(["vie"] if "vie" in langs and len(langs) > 1 else []))]
    try:
        out = _run(argvs, data, min(end, time.monotonic() + READ_S))
    except subprocess.TimeoutExpired:
        raise NotRead(f"reading took longer than {READ_S} s and was ended: name a window or a ref") from None
    for code, _, errors in out:
        if code:
            why = system_mask.mask(errors.decode("utf-8", "replace").strip()[-200:])
            raise NotRead(f"tesseract ended with {code}: {why}", "unverified")
    return [table for _, table, _ in out]
