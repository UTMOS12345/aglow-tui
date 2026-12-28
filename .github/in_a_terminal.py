"""Open the demo in a real terminal, press keys, close it. This finds what the tests without a screen can't see:

    uv run .github/in_a_terminal.py                       Linux
    uv run --with pywinpty .github/in_a_terminal.py       Windows
"""

import os
import re
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CMD = [sys.executable, "-X", "utf8", str(ROOT / "demo.py"), *sys.argv[1:]]
STEPS = [("1:dash", ""), ("Robot arm", "2"), ("schedule // today", "c"), ("▔▔▔▔", "a servo ✓"), ("a servo ✓", "\r"), ("▄▀█", "7"), ("inbox //.* a servo ✓", "/"),
         ("brain search", "arm lift"), ("arm lift", "\r"), ("Torque.md", "\x1b"), ("▄▀█", "")]                      # (what must be on the screen, then this key)


def windows():
    from winpty import PtyProcess
    p = PtyProcess.spawn(CMD, cwd=str(ROOT), dimensions=(40, 140))
    return lambda: p.read(65536), p.write, p.wait, lambda: p.terminate(force=True)


def unix():
    import fcntl
    import pty
    import signal
    import struct
    import termios
    pid, fd = pty.fork()
    if not pid:
        os.chdir(ROOT)
        os.execve(CMD[0], CMD, {**os.environ, "TERM": "xterm-256color"})
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 140, 0, 0))
    return lambda: os.read(fd, 65536).decode("utf-8", "replace"), lambda s: os.write(fd, s.encode()), lambda: os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), lambda: os.kill(pid, signal.SIGTERM)


def main():
    read, write, wait, kill = windows() if sys.platform == "win32" else unix()
    seen, new = [], threading.Event()

    def listen():
        try:
            while text := read():
                seen.append(text)
                new.set()
        except (EOFError, OSError):
            pass
    threading.Thread(target=listen, daemon=True).start()

    def screen(since=0):
        return re.sub(r"\x1b\][^\x07\x1b]*(\x07|\x1b\\)|\x1b\[[0-?]*[ -/]*[@-~]|\x1b.", " ", "".join(seen[since:]))
    end, since = time.time() + 25, 0
    for want, keys in STEPS:
        while not re.search(want.replace(" ", r"\s+"), screen(since), re.S) or not seen:
            if time.time() > end or "Traceback" in screen():
                print(f"NOT SEEN: {want}\n{re.sub(r'  +', ' ', screen(since))[-3000:]}")
                kill()
                return 1
            new.wait(0.2)
            new.clear()
        print(f"seen: {want or 'something'}", flush=True)
        time.sleep(1)
        since = len(seen) if keys else since
        write(keys) if keys else None
    time.sleep(1)
    write("q")
    left = []
    t = threading.Thread(target=lambda: left.append(wait()), daemon=True)
    t.start()
    t.join(30)
    if not left:
        print(f"it does not close\n{screen()[-2000:]}")
        kill()
        return 1
    print(f"closed with {left[0]}", "" if "Traceback" not in screen() else screen()[-3000:])
    return int(bool(left[0]) or "Traceback" in screen())


if __name__ == "__main__":
    sys.exit(main())
