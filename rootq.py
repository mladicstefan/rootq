#!/usr/bin/python3 -I
"""rootq: submission/completion queue for root commands.

Agents:  rootq submit --agent NAME --why TEXT [--fix] [--fresh] [--limit SEC] 'COMMAND'
         rootq wait ID [ID ...] [--timeout SEC]
You:     rootq run
Queue directory: --dir before the subcommand, default ./audit/queue
"""
import argparse, fcntl, json, os, re, shutil, subprocess, sys, textwrap, time, unicodedata

ID = re.compile(r"[0-9]{4,}\Z")


def lines(path):
    """Yield valid JSON objects from complete lines only."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if not line.endswith("\n"):
                    return
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if isinstance(obj, dict) and ID.match(str(obj.get("id", ""))):
                    yield obj
    except FileNotFoundError:
        return


class Queue:
    def __init__(self, d):
        self.dir = os.path.abspath(d)
        self.sq = os.path.join(self.dir, "sq.jsonl")
        self.cq = os.path.join(self.dir, "cq.jsonl")
        self.out = os.path.join(self.dir, "out")
        os.makedirs(self.out, exist_ok=True)

    def submissions(self):
        first = {}
        for e in lines(self.sq):
            if isinstance(e.get("cmd"), str):
                first.setdefault(e["id"], e)   # a reused ID can't replace an entry
        return first

    def completions(self):
        return {e["id"]: e for e in lines(self.cq)}

    def append(self, path, obj):
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(obj) + "\n")


def safe(text):
    """Escape control and invisible characters so the display can't lie."""
    return "".join(c if c.isprintable() and unicodedata.category(c)[0] != "M"
                   and c not in "\u115f\u1160\u3164\uffa0\u2800"   # blank, yet "printable"
                   else c.encode("unicode_escape").decode() for c in str(text))


def paint(code, text):
    on = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
    return f"\033[{code}m{text}\033[0m" if on else text


def wide(c):
    return unicodedata.east_asian_width(c) in "WF"


def columns():
    return max(shutil.get_terminal_size().columns, 30)


def prose(text, indent=""):
    """Word-wrap; indented deeper than the command gutter so it can't pass for one."""
    width = columns() - 1
    return textwrap.fill(text, width // 2 if any(map(wide, text)) else width,
                         subsequent_indent=indent)


def rows(line):
    """Split one command line into screen rows, losing nothing. The terminal must not
    wrap it itself: text restarting at column 0 could imitate another entry."""
    row, used, room = "", 0, columns() - 9
    for c in line:
        cell = safe(c)
        size = 2 if wide(c) else len(cell)
        if used + size > room:
            yield row
            row, used = "", 0
        row += cell if cell == c else paint("7", cell)
        used += size
    yield row


def submit(q, a):
    if not a.cmd.strip() or "\0" in a.cmd:
        sys.exit("rootq: empty or invalid command")
    kind = "fix" if a.fix else "read"
    with open(os.path.join(q.dir, ".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        subs = q.submissions()
        if kind == "read" and not a.fresh:     # same read twice: share the result,
            last_fix = max((int(i) for i, e in subs.items()   # unless a fix came between
                            if e.get("kind") != "read"), default=0)
            for e in subs.values():
                if e["cmd"] == a.cmd and int(e["id"]) > last_fix:
                    print(e["id"])
                    return
        new = "%04d" % (max(map(int, subs), default=0) + 1)
        q.append(q.sq, {"id": new, "kind": kind, "agent": a.agent, "why": a.why,
                        "limit": a.limit, "cmd": a.cmd})
    print(new)


def wait(q, a):
    end = time.monotonic() + a.timeout
    while True:
        done = q.completions()
        left = [i for i in a.ids if i not in done]
        if not left or time.monotonic() >= end:
            break
        time.sleep(0.5)
    for i in a.ids:
        if i in done:
            print(json.dumps(done[i]))
    if left:
        print("rootq: still pending: " + " ".join(left), file=sys.stderr)
        sys.exit(3)


def execute(q, e):
    limit = e.get("limit")
    limit = limit if type(limit) is int and 0 < limit <= 7200 else 120
    path = os.path.join(q.out, e["id"] + ".out")
    print(f"--> {e['id']} running", flush=True)
    t = time.monotonic()
    with open(path, "wb") as f:                # opened as you, so agents can read it
        rc = subprocess.run(
            ["sudo", "timeout", "-k", "5", str(limit),
             "bash", "--noprofile", "--norc", "-c", e["cmd"]],
            stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT,
            cwd="/").returncode
    size = os.path.getsize(path)
    # Written last: an entry in cq.jsonl means the output file is complete.
    q.append(q.cq, {"id": e["id"], "status": "done", "exit": rc,
                    "timed_out": rc == 124, "seconds": round(time.monotonic() - t, 2),
                    "bytes": size, "output": path})
    print(paint("31" if rc else "32", f"    {e['id']} exit {rc}, {size} bytes"), flush=True)


def show(n, e):
    kind, colour = ("read", "1;36") if e.get("kind") == "read" else ("FIX", "1;31")
    head = f"[{n}] {e['id']} {kind}"
    text = prose(f"{head}  {safe(e.get('agent', '?'))}: {safe(e.get('why', ''))}", " " * 10)
    print("\n" + paint(colour, head) + text[len(head):])
    for line in e["cmd"].split("\n"):
        for i, row in enumerate(rows(line)):
            print(paint(colour, "      : " if i else "      | ") + row)


def numbers(text, top):
    got = []
    for part in text.replace(",", " ").split():
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if not m:
            return None
        lo, hi = int(m[1]), int(m[2] or m[1])
        if not 1 <= lo <= hi <= top:
            return None
        got += [n for n in range(lo, hi + 1) if n not in got]
    return got


HELP = "all = run every read, or the only entry | 1,3-5 = run those | no 2 [reason] = reject | Enter = refresh | q"


def run(q, a):
    if os.geteuid() == 0:
        sys.exit("rootq: run this as your normal user; it calls sudo itself")
    print(f"Watching {q.sq} (Ctrl-C to quit)")
    waiting = False
    while True:
        done = q.completions()
        batch = [e for i, e in sorted(q.submissions().items(), key=lambda x: int(x[0]))
                 if i not in done]
        if not batch:
            if not waiting:
                print("\nQueue empty, waiting...")
                waiting = True
            time.sleep(0.5)
            continue
        waiting = False
        for n, e in enumerate(batch, 1):
            show(n, e)
        # Only entries in `batch`, as displayed, can run. The file isn't re-read.
        while True:
            print("\n" + paint("2", prose(HELP)))
            ans = input("> ").strip()
            if ans == "q":
                return
            if ans == "":
                break
            no = re.fullmatch(r"no\s+(\d+)(?:\s+(.*))?", ans)
            if no and 1 <= int(no[1]) <= len(batch):
                q.append(q.cq, {"id": batch[int(no[1]) - 1]["id"], "status": "rejected",
                                "reason": no[2] or ""})
                break
            if ans == "all":
                pick = [e for e in batch if e.get("kind") == "read"] or batch
            else:
                pick = [batch[n - 1] for n in numbers(ans, len(batch)) or []]
            if len(pick) > 1 and any(e.get("kind") != "read" for e in pick):
                print("Fixes run one at a time.")
                continue
            if not pick:
                print("Nothing selected.")
                continue
            for e in pick:
                execute(q, e)
            break


p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
p.add_argument("--dir", default="audit/queue")
s = p.add_subparsers(dest="op", required=True)
x = s.add_parser("submit")
x.add_argument("--agent", required=True)
x.add_argument("--why", required=True)
x.add_argument("--fix", action="store_true")
x.add_argument("--fresh", action="store_true", help="don't reuse an earlier result")
x.add_argument("--limit", type=int, default=120)
x.add_argument("cmd")
x = s.add_parser("wait")
x.add_argument("ids", nargs="+")
x.add_argument("--timeout", type=float, default=100)
s.add_parser("run")
a = p.parse_args()
try:
    {"submit": submit, "wait": wait, "run": run}[a.op](Queue(a.dir), a)
except (KeyboardInterrupt, EOFError):
    print()
