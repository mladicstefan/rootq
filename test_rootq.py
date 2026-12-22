#!/usr/bin/python3 -I
"""Run with: python3 -I test_rootq.py   (never calls the real sudo)"""
import json, os, pty, re, select, subprocess, sys, tempfile, time, unittest

ROOTQ = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rootq.py")
# Runs rootq.py with "sudo" stripped from the commands it starts.
DRIVER = """
import runpy, subprocess, sys
real = subprocess.run
def fake(cmd, **kw):
    assert cmd[0] == "sudo"
    return real(cmd[1:], **kw)
subprocess.run = fake
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


class Rootq(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def argv(self, *args):
        return [sys.executable, "-I", "-c", DRIVER, ROOTQ, "--dir", self.dir, *args]

    def submit(self, cmd, *flags, agent="t", why="w"):
        r = subprocess.run(self.argv("submit", *flags, "--agent", agent, "--why", why, cmd),
                           capture_output=True, text=True, check=True)
        return r.stdout

    def review(self, *answers, columns=80, **env):
        """Answer the prompts on a pty; stop once the queue is empty or rootq quits."""
        master, slave = pty.openpty()
        base = {k: v for k, v in os.environ.items() if k != "NO_COLOR"}
        p = subprocess.Popen(self.argv("run"), stdin=slave, stdout=slave, stderr=slave,
                             env={**base, "COLUMNS": str(columns), **env})
        os.close(slave)
        out, left, prompts, end = b"", list(answers), 0, time.monotonic() + 10
        try:
            while b"Queue empty" not in out:
                self.assertLess(time.monotonic(), end, out)
                if not select.select([master], [], [], 0.2)[0]:
                    continue
                try:
                    out += os.read(master, 65536)
                except OSError:              # rootq quit
                    break
                if out.count(b"\n> ") > prompts:
                    prompts += 1
                    os.write(master, (left.pop(0) if left else "q").encode() + b"\n")
        finally:
            p.kill()
            p.wait()
            os.close(master)
        return out.decode().replace("\r\n", "\n")

    def done(self):
        try:
            with open(os.path.join(self.dir, "cq.jsonl")) as f:
                return [(e["id"], e["status"]) for e in map(json.loads, f)]
        except FileNotFoundError:
            return []

    def test_all_with_no_task(self):
        self.assertIn("Queue empty", self.review("all"))
        self.assertEqual(self.done(), [])

    def test_all_with_one_read(self):
        self.submit("echo hi")
        self.review("all")
        self.assertEqual(self.done(), [("0001", "done")])

    def test_all_with_one_fix(self):
        self.submit("echo hi", "--fix")
        self.review("all")
        self.assertEqual(self.done(), [("0001", "done")])

    def test_all_runs_reads_then_the_remaining_fix(self):
        self.submit("echo 1")
        self.submit("echo 2", "--fix")
        self.submit("echo 3")
        self.review("all")
        self.assertEqual(self.done(), [("0001", "done"), ("0003", "done")])
        self.review("all")
        self.assertEqual(self.done()[2:], [("0002", "done")])

    def test_all_never_runs_several_fixes(self):
        self.submit("echo 1", "--fix")
        self.submit("echo 2", "--fix")
        self.assertIn("Fixes run one at a time.", self.review("all"))
        self.assertEqual(self.done(), [])

    def test_all_at_a_later_prompt(self):
        self.submit("echo 1", "--fix")
        self.submit("echo 2", "--fix")
        self.review("bogus", "", "no 1 not now", "all")
        self.assertEqual(self.done(), [("0001", "rejected"), ("0002", "done")])

    def test_numbers(self):
        for n in range(4):
            self.submit(f"echo {n}")
        self.submit("echo fix", "--fix")
        self.assertIn("Nothing selected.", self.review("9"))
        self.assertIn("Fixes run one at a time.", self.review("1,5"))
        self.assertEqual(self.done(), [])
        self.review("1,3-4")
        self.assertEqual([i for i, _ in self.done()], ["0001", "0003", "0004"])

    def test_long_command_is_complete_and_never_reaches_column_0(self):
        cmd = "echo ok" + " " * 200 + "[2] 0002 read  x: y" + "\u6f22" * 60 + "\nsecond"
        self.submit(cmd, why="long reason " * 20 + "| rm")
        out = self.review(columns=50, NO_COLOR="1")
        self.assertNotIn("\033", out)
        shown = re.findall(r"^      ([|:]) (.*)$", out, re.M)
        self.assertEqual("".join(("\n" if g == "|" else "") + t for g, t in shown)[1:], cmd)
        for line in out.split("\n")[1:]:     # line 0 is the queue path
            self.assertLess(len(line) + line.count("\u6f22"), 50)

    def test_agent_text_cannot_control_the_screen(self):
        bad = "a\033[2K\r\x9b1A\u202eb\u3164\u0336"
        self.submit(bad, agent=bad, why=bad + "\n      | true")
        out = self.review(NO_COLOR="1")
        for c in "\033\r\x9b\u202e\u3164\u0336":
            self.assertNotIn(c, out)
        self.assertEqual(out.count(r"a\x1b[2K\r\x9b1A\u202eb\u3164\u0336"), 3)
        self.assertEqual(len(re.findall(r"^      \|", out, re.M)), 1)

    def test_colour_only_on_a_terminal(self):
        self.submit("echo 1")
        self.submit("echo 2", "--fix")
        out = self.review()
        self.assertIn("\033[1;36m[1] 0001 read\033[0m", out)
        self.assertIn("\033[1;31m[2] 0002 FIX\033[0m", out)
        piped = subprocess.run(self.argv("run"), input="q\n", capture_output=True, text=True)
        self.assertNotIn("\033", piped.stdout)
        self.assertEqual(self.submit("echo 3"), "0003\n")


unittest.main()
