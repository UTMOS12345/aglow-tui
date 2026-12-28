"""What differs between Linux, macOS and Windows. The rest of Aglow asks here, so there is one place to look.

Imports nothing of Aglow. The Windows parts use only what Windows itself brings (kernel32, taskkill, schtasks, PowerShell). The closed box of Windows is in winbox.py.
"""

import contextlib
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import url2pathname

WINDOWS = os.name == "nt"
MAC = sys.platform == "darwin"
SYSTEM = "windows" if WINDOWS else "mac" if MAC else "linux"
if WINDOWS:                # it looks for programs in the current folder first: a magick.exe between downloaded files must never be started
    os.environ.setdefault("NoDefaultCurrentDirectoryInExePath", "1")


# ---------- files ----------

class Busy(OSError):
    """Another program holds the lock."""


FAR = 2 ** 30              # Windows locks bytes, and nobody can read a locked one: take one that no file reaches


def _lock(f):
    if WINDOWS:
        import msvcrt
        os.lseek(f.fileno(), FAR, os.SEEK_SET)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(f):
    if WINDOWS:
        import msvcrt
        os.lseek(f.fileno(), FAR, os.SEEK_SET)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(f, fcntl.LOCK_UN)


@contextlib.contextmanager
def locked(path, wait=True):
    """One program at a time holds this file. The others wait, or get Busy. A program that dies lets go of it."""
    with open(path, "ab") as f:
        while True:
            try:
                _lock(f)
                break
            except OSError as e:
                if not wait:
                    raise Busy(f"{path} is in use") from e
                time.sleep(0.05)
        try:
            yield
        finally:
            _unlock(f)


def patient(do, seconds=1.0):
    """do(), on Windows again for a while if it says no: there a file is locked for a moment while another program has it (sync, virus scanner)."""
    end = time.monotonic() + seconds
    while True:
        try:
            return do()
        except PermissionError:
            if not WINDOWS or time.monotonic() > end:
                raise
            time.sleep(0.03)


def replace(new, old):
    """The new file takes the place of the old one. Windows refuses while a program has the old one open (a PDF viewer)."""
    try:
        return patient(lambda: os.replace(new, old))
    except PermissionError as e:
        if WINDOWS and os.path.isfile(old):
            raise PermissionError(f"{old} can't be changed: it is open in another program. Close it there and try again") from e
        raise


def read(path):
    """The text of a file that another program may write at this moment."""
    return patient(lambda: Path(path).read_text(encoding="utf-8"), 0.3)


def write_like(path, text):
    """Write a text with the line ends the file has already (\\r\\n is usual on Windows), so that git shows only real changes."""
    path = Path(path)
    ends = "\r\n" if path.exists() and b"\r\n" in path.read_bytes()[:100_000] else "\n"
    path.write_text(text, encoding="utf-8", newline=ends)


def from_link(text):
    """The path in a file:// link: /home/me/a%20b, or /C:/Users/me/a%20b."""
    return Path(url2pathname(text))


def strange(path):
    r"""Other names of a place on Windows, \\?\C:\… and \\localhost\C$\…: a rule for C:\… does not see them."""
    return WINDOWS and str(path).startswith("\\\\")


def set_home(folder, env=None):
    """Make this the home folder, in the environment of this program or in `env`."""
    env = os.environ if env is None else env
    env["HOME"] = env["USERPROFILE"] = str(folder)
    return env


# ---------- processes ----------

HIDDEN = 0x08000000 | 0x200          # CREATE_NO_WINDOW, CREATE_NEW_PROCESS_GROUP: no black window, and ctrl+c in Aglow does not reach it


APART = {"creationflags": HIDDEN} if WINDOWS else {"start_new_session": True}


def script(file):
    """The words that run a script of the user: Windows only knows by its ending what to do with it."""
    ending = Path(file).suffix.lower()
    if ending == ".py":
        return python(file)
    return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(file)] if WINDOWS and ending == ".ps1" else [str(file)]


def detached(cmd, out=None, **more):
    """Start a program that goes on when Aglow is closed. out: an open file for everything it says."""
    return subprocess.Popen(cmd, **APART, stdin=subprocess.DEVNULL, stdout=out or subprocess.DEVNULL,
                            stderr=subprocess.STDOUT if out else subprocess.DEVNULL, **more)


def python(file, *args):
    """The words that start one of our own programs. Windows would read and write text in an old alphabet without -X utf8."""
    return [sys.executable, *(["-X", "utf8"] if WINDOWS else []), "-I", str(file), *args]


def _started(pid):
    """Windows: when this process began (a number that no later one with the same pid has), or None if it has ended."""
    import ctypes
    from ctypes import wintypes as w
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.argtypes, k.OpenProcess.restype = (w.DWORD, w.BOOL, w.DWORD), w.HANDLE
    k.GetExitCodeProcess.argtypes = (w.HANDLE, ctypes.POINTER(w.DWORD))
    k.GetProcessTimes.argtypes = (w.HANDLE, *[ctypes.POINTER(w.FILETIME)] * 4)
    k.CloseHandle.argtypes = (w.HANDLE,)
    handle = k.OpenProcess(0x1000, False, pid)            # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        code, times = w.DWORD(), [w.FILETIME() for _ in range(4)]
        if not k.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != 259:      # STILL_ACTIVE
            return None
        if not k.GetProcessTimes(handle, *map(ctypes.byref, times)):
            return None
        return times[0].dwHighDateTime << 32 | times[0].dwLowDateTime
    finally:
        k.CloseHandle(handle)


def alive(pid):
    """Does this process run? (On Windows os.kill(pid, 0) is no question: it sends ctrl+c.)"""
    if not isinstance(pid, int) or pid <= 0:
        return False
    if WINDOWS:
        return _started(pid) is not None
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def note_pid(file, pid):
    """Remember a process, so that running() finds it again."""
    Path(file).write_text(f"{pid} {_started(pid)}" if WINDOWS else str(pid), encoding="utf-8")


def running(file, word):
    """The pid in this file while its process runs, else None. The number alone proves nothing: a crashed process keeps it as a
    zombie, and later another program can have it. So its command line must have `word` in it; on Windows its start time must fit."""
    try:
        number, _, start = Path(file).read_text(encoding="utf-8").partition(" ")
        pid = int(number)
        if WINDOWS:
            now = _started(pid)
            return pid if now and str(now) == start else None
        line = subprocess.run(["ps", "-ww", "-o", "command=", "-p", str(pid)], capture_output=True, timeout=10).stdout if MAC \
            else Path(f"/proc/{pid}/cmdline").read_bytes()
        return pid if word.encode() in line else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def end(pid, group=False):
    """End a process. group: at once, with everything it has started. It is fine if it has just ended by itself."""
    import signal
    if WINDOWS:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, timeout=30)
        return
    try:
        os.killpg(pid, signal.SIGKILL) if group else os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass


def become(cmd):
    """This program ends and `cmd` takes its place in the terminal. Windows can't do that: there it waits for `cmd` and gives back its result."""
    sys.stdout.flush()
    if not WINDOWS:
        os.execvp(cmd[0], cmd)
    import signal
    signal.signal(signal.SIGINT, signal.SIG_IGN)           # ctrl+c is for the program, not for the one that waits
    sys.exit(subprocess.run(cmd).returncode)


def again():
    """Start this program once more in the same window, with the same words."""
    cmd = [sys.executable, *(["-X", "utf8"] if WINDOWS else []), *sys.argv]
    if WINDOWS:                                          # execv there gives the window back before the new program is done
        sys.exit(subprocess.run(cmd).returncode)
    os.execv(sys.executable, cmd)


def awake(cmd):
    """The same command, but the computer does not fall asleep while it runs."""
    if MAC:
        return ["caffeinate", "-i", *cmd]
    if not WINDOWS and shutil.which("systemd-inhibit"):
        return ["systemd-inhibit", "--what=sleep:idle", "--who=Aglow", "--why=Qwen night shift", *cmd]
    return cmd                                           # Windows: the program itself calls stay_awake()


def stay_awake():
    """Windows: no sleep until this program ends. The others do it with awake()."""
    if WINDOWS:
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x1)      # ES_CONTINUOUS, ES_SYSTEM_REQUIRED


# ---------- words, programs, windows ----------

def words(text):
    r"""The words of a command. ValueError when a quote is open. On Windows \ is a part of a path."""
    if not WINDOWS:
        return shlex.split(text)
    return [w[1:-1] if len(w) > 1 and w[0] == w[-1] and w[0] in "\"'" else w for w in shlex.split(text, posix=False)]


def quoted(path):
    return f'"{path}"' if WINDOWS else shlex.quote(str(path))


# files that Windows would run, not show
RUNS = {".exe", ".com", ".bat", ".cmd", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".msi", ".msp", ".msc", ".scr", ".hta",
        ".lnk", ".url", ".reg", ".cpl", ".jar", ".py", ".pyw", ".pif", ".gadget", ".application", ".appref-ms", ".settingcontent-ms", ".library-ms"}


def _started_well(cmd, **more):
    try:
        detached(cmd, **more)
        return True
    except OSError:
        return False


def open_target(target, run=False):
    """Open a file, a folder or an address in the program for it; False if there is none.
    A program is only started with run=True; else its folder opens."""
    target = str(target)
    if not WINDOWS:
        return _started_well(["open" if MAC else "xdg-open", target])
    address = re.match(r"[a-z][a-z0-9+.-]+:", target, re.I)             # two letters or more: C: is a disk
    if not address and not run and Path(target).suffix.lower() in RUNS:
        target = str(Path(target).parent)
    try:
        os.startfile(target)
        return True
    except OSError:                                      # no program for .md yet: the editor of Windows
        return not address and Path(target).is_file() and _started_well(["notepad", target])


def shell(cmd):
    """Run a shortcut. `open https://…` and `open ~/file` work on every system."""
    try:
        parts = words(cmd)
    except ValueError:
        parts = []
    if len(parts) == 2 and (parts[0] == "open" or WINDOWS and parts[0] == "xdg-open"):
        return open_target(os.path.expanduser(parts[1]), run=True)
    return _started_well(cmd, shell=True)


def terminal(folder, program):
    """The command that opens a new terminal window in a folder and starts a program there."""
    return f"wt -d {quoted(folder)} {program}" if WINDOWS else f"kitty -d {quoted(folder)} {program}"


def listens(port):
    """Is there a program behind this port of this computer? Windows needs two seconds to say no, and a screen must not wait for that. A yes comes at once."""
    import socket
    try:
        socket.create_connection(("127.0.0.1", port), 0.2).close()
        return True
    except OSError:
        return False


def memory():
    """GB of memory of this computer, 0 if unknown."""
    if not WINDOWS:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1e9
    import ctypes

    class Status(ctypes.Structure):
        _fields_ = [("size", ctypes.c_ulong), ("load", ctypes.c_ulong), *[(x, ctypes.c_ulonglong) for x in ("total", "free", "a", "b", "c", "d", "e")]]
    s = Status()
    s.size = ctypes.sizeof(s)
    return s.total / 1e9 if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)) else 0


TEX = ("$APPDATA/TinyTeX/bin/windows", "$ProgramData/TinyTeX/bin/windows")
POPPLER = {"pdftotext", "pdfinfo", "pdfimages", "pdftohtml", "pdfunite"}          # they come with pdftoppm
PLACES = {"pandoc": ("$LOCALAPPDATA/Pandoc", "$ProgramFiles/Pandoc"), "magick": ("$ProgramFiles/ImageMagick-7*",),
          "tesseract": ("$ProgramFiles/Tesseract-OCR", "$LOCALAPPDATA/Programs/Tesseract-OCR"),
          **dict.fromkeys(("xelatex", "kpsewhich", "tlmgr"), TEX),
          "pdftoppm": ("$LOCALAPPDATA/Microsoft/WinGet/Packages/oschwartz10612.Poppler*/poppler-*/Library/bin",)}


def _path_now():
    """Windows: the folders for programs as they are now. This program still has the ones from its start, so it misses what was just installed."""
    import winreg
    found = []
    for root, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"), (winreg.HKEY_CURRENT_USER, "Environment")):
        with contextlib.suppress(OSError), winreg.OpenKey(root, key) as k:
            found.append(os.path.expandvars(winreg.QueryValueEx(k, "Path")[0]))
    return ";".join(found)


def program(name):
    """The full path of a program, or None. On Windows also one that was installed after the start of this program, and one whose
    installer does not tell Windows where it is (Tesseract)."""
    if not WINDOWS:
        return shutil.which(name)
    if name in POPPLER and (main := program("pdftoppm")):          # Git for Windows has a pdftotext too, but an old one
        beside = Path(main).with_name(name + ".exe")
        return str(beside) if beside.is_file() else None
    folders = (os.environ.get("PATH", "") + ";" + _path_now()).split(";")
    if found := shutil.which(name, path=";".join(x for x in folders if os.path.isabs(x))):      # an empty entry would mean the current folder
        return found
    for place in PLACES.get(name, ()):
        first, _, rest = place[1:].partition("/")
        if folder := os.environ.get(first):
            for file in sorted((f for end in ("exe", "bat") for f in Path(folder).glob(f"{rest}/{name}.{end}")), reverse=True):
                return str(file)
    return None


def installed(name):
    return program(name) is not None


def tool(name):
    """program(), or the bare name when it is not there: then starting it gives the usual error."""
    return program(name) or name


WINGET = {"llama-server": "llama.cpp", "git": "Git.Git", "ollama": "Ollama.Ollama", "wt": "Microsoft.WindowsTerminal", "claude": "Anthropic.ClaudeCode",
          "pandoc": "JohnMacFarlane.Pandoc", "magick": "ImageMagick.ImageMagick", "tesseract": "tesseract-ocr.tesseract",
          **dict.fromkeys(("pdftotext", "pdftoppm", "pdfinfo"), "oschwartz10612.Poppler")}


def how_to_get(program):
    """" (winget install …)" for a program that is missing on Windows, else ""."""
    return f" (winget install {WINGET[program]})" if WINDOWS and program in WINGET else ""


def second_name(file, name):
    """The same file under another name, for a short time: a link, or a copy where Windows allows none."""
    if not WINDOWS:
        os.symlink(file, name)
        return
    try:
        os.link(file, name)
    except OSError:                                      # another disk, or a file system without links
        shutil.copyfile(file, name)


TOAST = """
$null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
$x = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$t = $x.GetElementsByTagName('text')
$null = $t.Item(0).AppendChild($x.CreateTextNode($env:AGLOW_TITLE))
$null = $t.Item(1).AppendChild($x.CreateTextNode($env:AGLOW_BODY))
$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show([Windows.UI.Notifications.ToastNotification]::new($x))
"""


def can_notify():
    return installed("powershell" if WINDOWS else "osascript" if MAC else "notify-send")


def notify(title, body):
    """A desktop notification. False if this computer can't show one."""
    if not can_notify():
        return False
    env = {**os.environ, "AGLOW_TITLE": title, "AGLOW_BODY": body}      # not in the command: a title must never become code
    cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command", TOAST] if WINDOWS else \
        ["osascript", "-e", 'display notification (system attribute "AGLOW_BODY") with title (system attribute "AGLOW_TITLE")'] if MAC else \
        ["notify-send", "-a", "Aglow", title, body]
    try:
        return subprocess.run(cmd, env=env, capture_output=True, timeout=30, **({"creationflags": 0x08000000} if WINDOWS else {})).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def no_sandbox():
    """Why commands of the AI can't run here, or "". Without a sandbox Aglow never runs them: they could read and delete everything."""
    if WINDOWS or MAC:
        return f"commands of the AI only run in the sandbox of Linux (bubblewrap). On {'Windows' if WINDOWS else 'macOS'} it can read and edit files, not run anything"
    return "" if installed("bwrap") else "commands of the AI only run in a sandbox, and bubblewrap (bwrap) is not installed"


# ---------- something every day at one time (Windows; Linux has systemd timers, see memory.py) ----------

def daily_task(at, cmd):
    """The task for Windows' own planner: also on battery, and later when the computer was off at that time."""
    from xml.sax.saxutils import escape
    program, *args = cmd
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Triggers><CalendarTrigger><StartBoundary>2026-01-01T{at}:00</StartBoundary><ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay></CalendarTrigger></Triggers>
  <Principals><Principal id="Author"><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings><StartWhenAvailable>true</StartWhenAvailable><DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries><ExecutionTimeLimit>PT5M</ExecutionTimeLimit></Settings>
  <Actions Context="Author"><Exec><Command>{escape(program)}</Command><Arguments>{escape(subprocess.list2cmdline(args))}</Arguments></Exec></Actions>
</Task>
"""


def quiet_python():
    """The Python without a window, for tasks that start by themselves."""
    quiet = Path(sys.executable).with_name("pythonw.exe")
    return str(quiet if WINDOWS and quiet.exists() else sys.executable)
