"""workflow_run: checks a workflow file, then does its steps by the tools' own functions.

Before each step what it acts on is looked for by its name (naming.py) until it is there or the time of the step is
over. It must be there exactly once; else the replay ends, with the part of the tree where it should have been.
"""
import os
import threading
import time

from . import workflow_file as form
from .session import BUSY, No, result, whole
from .workflow import brief
from .workflow_file import FOCUS, NODE, PAIRS, POINT, STEPS, SYSTEM, WAIT_S, WINDOW, Bad

TOTAL_S = 600                              # the whole replay
AGAIN_S = 0.15


class _Stop(Exception):
    """The step was not done."""


class Replays:
    def __init__(self, session, functions, recorder):
        self.session, self.functions, self.recorder = session, functions, recorder
        self.halted, self.running = None, threading.Lock()

    def halt(self, why):
        """The replay that runs, if one does, ends before its next step."""
        if self.running.locked():
            self.halted = why

    def run(self, path, params, from_step, dry_run):
        try:
            steps, values = form.check(document := form.read(path), params, self.functions, os.path.expanduser("~"))
            whole("from_step", from_step, 1, len(steps))
        except (Bad, No) as e:
            return result(False, "refused", str(e))
        rows = [{"step": n, "does": brief(s)} for n, s in enumerate(steps, 1)][from_step - 1:]
        if dry_run:
            return result(reason="only checked: nothing was done", title=document["title"], steps=rows)
        session = self.session()
        first = steps[from_step - 1]["tool"]
        if not session.watcher and first != "desktop_start" and STEPS.get(first, ("", ""))[1] != SYSTEM:
            return result(False, "refused", session.over)
        if not self.running.acquire(blocking=False):
            return result(False, "refused", "another workflow is still running")
        try:
            self.halted = None
            with session.hold() as free:
                if not free:
                    return result(False, "refused", BUSY)
                return self._steps(session, steps[from_step - 1:], rows, values, document.get("screen"))
        except Exception as e:  # noqa: BLE001 - steps may have been done
            return result(False, "unverified", f"{type(e).__name__}: {e}", steps=[r for r in rows if "status" in r])
        finally:
            self.running.release()

    def _steps(self, session, steps, rows, values, screen):
        began, open_ends = time.monotonic(), []
        end = began + TOTAL_S
        for i, (step, row) in enumerate(zip(steps, rows)):
            filled, done = step, False
            try:
                if session.state:
                    values = {**values, "session": session.state["base"]}
                elif "session" in set().union(*map(form.names_in, form.strings(step))):
                    raise _Stop(session.over)
                filled = form.mapped(step, lambda text: form.fill(text, values))  # noqa: B023 - used at once
                arguments = self._found(session, filled, screen, end)
                self._go_on(end)
                if arguments is None:      # a step that only looks
                    row["status"] = "confirmed"
                    continue
                before = session.look("name_focus") if step["tool"] in ("ui_type", "ui_key") else {}
                done = True
                answer = self.functions[step["tool"]](**arguments)
                if answer["status"] != "refused" and answer.get("started", True):
                    self.recorder.replayed()
                self.recorder.withhold(step["tool"], arguments, filled, before, answer)
            except _Stop as e:
                answer = result(False, "refused", str(e))
            row["status"] = answer["status"]
            if answer["ok"] and (answer["status"] == "confirmed" or step.get("expect") == "unverified"):
                if answer["status"] != "confirmed":
                    open_ends.append(str(row["step"]))
                continue
            did = i or done and answer["status"] != "refused"
            why = f"stopped at step {row['step']}, {answer['status']}: {answer['reason']}"
            return result(False, "unverified" if did else "refused", why, steps=rows[:i + 1], stopped_at=row["step"],
                          **{k: answer[k] for k in ("exit", "output") if k in answer}, **self._around(session, filled))
        why = f"all steps were done; nothing confirms step {', '.join(open_ends)}, as when it was saved" \
            if open_ends else ""
        return result(True, "unverified" if open_ends else "confirmed", why, steps=rows,
                      seconds=round(time.monotonic() - began, 1))

    def _go_on(self, end):
        if self.halted:
            raise _Stop(f"the replay was ended: {self.halted}")
        if time.monotonic() >= end:
            raise _Stop(f"the {TOTAL_S} s for a whole replay are over")

    def _until(self, session, step, end, op, good=lambda answer: True, **fields):
        """Ask until it is there. What is there but not ready at the end is left to the tool, which says why."""
        until = min(end, time.monotonic() + step.get("wait_s", WAIT_S))
        while True:
            self._go_on(end)
            answer = session.look(op, **fields)
            if answer["ok"] and good(answer):
                return answer
            if not session.watcher:
                raise _Stop(answer["reason"])
            if time.monotonic() >= until:
                if answer["ok"]:
                    return answer
                raise _Stop(answer["reason"])
            time.sleep(AGAIN_S)

    def _found(self, session, step, screen, end):
        """The arguments for the tool, with the ref, window or points of now; None for a step that only looks."""
        tool, arguments = step["tool"], dict(step.get("args", {}))
        if tool in form.OWN:
            if tool == "wait_for":
                if not self._until(session, step, end, "find_node", lambda a: a["shown"], want=step["node"])["shown"]:
                    raise _Stop("the node is there and not in view")
            else:
                self._until(session, step, end, "see_text", want=step.get("node") or step.get("window"),
                            text=arguments["text"])
            return None
        on = STEPS[tool][1]
        if on == POINT or on == NODE and "node" not in step:
            size = [session.state["width"], session.state["height"]] if session.state else None
            if step["window"] == "none" and size != screen:
                raise _Stop(f"a point of the screen, saved on one of {screen} and not of {size}")
            pairs = PAIRS[tool]
            found = self._until(session, step, end, "find_point", want=step["window"],
                                points=[[arguments[k] for k in pair] for pair in pairs])
            arguments.update((k, v) for pair, point in zip(pairs, found["points"]) for k, v in zip(pair, point))
        elif on == NODE:
            arguments["ref"] = self._until(session, step, end, "find_node", lambda a: a["ready"],
                                           want=step["node"])["ref"]
        elif on == FOCUS:
            self._until(session, step, end, "find_focus", want=step["focus"])
        elif on == WINDOW:
            arguments["window"] = self._until(session, step, end, "find_window", want=step["window"])["window"]
        if tool == "app_open":
            wait = arguments.get("wait_s", 10)
            arguments["wait_s"] = max(0, min(wait, int(end - time.monotonic())))
        return arguments

    @staticmethod
    def _around(session, step):
        if not session.watcher or STEPS.get(step["tool"], ("", ""))[1] == SYSTEM:
            return {}
        want = next((step[k] for k in ("node", "focus", "window") if step.get(k)), None)
        seen = session.look("around", want=want)
        return {"tree": seen["tree"]} if seen["ok"] else {}
