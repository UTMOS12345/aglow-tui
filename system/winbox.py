r"""A closed box for programs on Windows, like bubblewrap on Linux. It is made of two parts of Windows itself:

  AppContainer   (also used by web browsers): the program can reach no network, not even this computer, and no file that
                 was not opened for it. Windows' own programs and Program Files can be read, like /usr on Linux.
  job object     limits for memory, time and the number of processes, no clipboard and no other windows. When Aglow
                 ends or the time is up, everything in the box ends too.

Every run gets a new container, and it is deleted afterwards: two runs can't see each other and nothing stays. Only the
work folder is opened for it, for reading and writing. Folders of programs (Python, LaTeX) that lie in the user's own
folders are opened for reading only, for a "capability" that no other program has: see allow().

A box that does not hold is worse than none. So before the first run of every program that uses it, a probe inside tries to get out
(see PROBE). If one try works, or the probe can't run, run() raises Shut and nothing is started.
"""

import contextlib
import ctypes
import functools
import hashlib
import json
import os
import secrets
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from ctypes import POINTER, byref, c_int32, c_int64, c_size_t, c_uint16, c_uint32, c_uint64, c_void_p, c_wchar_p, sizeof
from pathlib import Path

NAME = "aglow.box."                 # + the time and random letters: the name of one container
OLD = 24 * 3600                     # containers of a program that was killed are deleted after a day
TOO_MUCH = -25                      # the exit code of a program that wrote too much (as Linux gives it: signal 25)


class Shut(OSError):
    """The box can't be built, or it does not hold: nothing was started."""


# ---------- names of Windows for "who": a SID in bytes ----------

def sid(*numbers):
    """S-1-15-… : the numbers after the 15 (15 = app packages and their capabilities)."""
    return bytes([1, len(numbers)]) + (15).to_bytes(6, "big") + struct.pack(f"<{len(numbers)}I", *numbers)


def sid_text(raw):
    return "S-1-" + "-".join(map(str, (int.from_bytes(raw[2:8], "big"), *struct.unpack(f"<{raw[1]}I", raw[8:8 + 4 * raw[1]]))))


def capability(name):
    """The SID of a capability with a name of our own, as DeriveCapabilitySidsFromName makes it."""
    return sid(3, 1024, *struct.unpack("<8I", hashlib.sha256(name.upper().encode("utf-16-le")).digest()))


READER = capability("aglowProgramFolders")          # who has this may read the folders that allow() has opened


# ---------- the tables of Windows (fixed sizes, so that the tests can check them on Linux too) ----------

class SidAndAttributes(ctypes.Structure):
    _fields_ = [("sid", c_void_p), ("attributes", c_uint32)]


class SecurityCapabilities(ctypes.Structure):
    _fields_ = [("container", c_void_p), ("capabilities", POINTER(SidAndAttributes)), ("count", c_uint32), ("reserved", c_uint32)]


class StartupInfoEx(ctypes.Structure):
    _fields_ = [("size", c_uint32), ("reserved", c_void_p), ("desktop", c_void_p), ("title", c_void_p),
                *[(x, c_uint32) for x in ("x", "y", "width", "height", "columns", "rows", "fill", "flags")],
                ("show", c_uint16), ("size2", c_uint16), ("reserved2", c_void_p),
                ("stdin", c_void_p), ("stdout", c_void_p), ("stderr", c_void_p), ("attributes", c_void_p)]


class ProcessInformation(ctypes.Structure):
    _fields_ = [("process", c_void_p), ("thread", c_void_p), ("pid", c_uint32), ("tid", c_uint32)]


class JobLimits(ctypes.Structure):          # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    _fields_ = [("process_time", c_int64), ("job_time", c_int64), ("flags", c_uint32), ("min_set", c_size_t), ("max_set", c_size_t),
                ("processes", c_uint32), ("affinity", c_size_t), ("priority", c_uint32), ("scheduling", c_uint32),
                ("io", c_uint64 * 6), ("process_memory", c_size_t), ("job_memory", c_size_t), ("peak_process", c_size_t), ("peak_job", c_size_t)]


class JobCount(ctypes.Structure):           # JOBOBJECT_BASIC_ACCOUNTING_INFORMATION
    _fields_ = [("times", c_int64 * 4), ("faults", c_uint32), ("total", c_uint32), ("active", c_uint32), ("ended", c_uint32)]


ENDS_WITH_US, MEMORY_EACH, MEMORY_ALL, PROCESSES, TIME, NO_ERROR_WINDOW = 0x2000, 0x100, 0x200, 0x8, 0x4, 0x400
NO_WINDOWS = 0xFF                           # no clipboard, no windows of others, no logging off, no settings of the screen
HANDLES, CONTAINER, CHILDREN, JOB = 0x20002, 0x20009, 0x2000E, 0x2000D       # PROC_THREAD_ATTRIBUTE_…
START = 0x80000 | 0x400                     # EXTENDED_STARTUPINFO_PRESENT, CREATE_UNICODE_ENVIRONMENT
NO_CONSOLE, HIDDEN_CONSOLE = 0x8, 0x08000000


@functools.lru_cache(maxsize=None)
def _dll():
    """(kernel32, advapi32, userenv) with the types of the calls that are used here."""
    k, a, u = (ctypes.WinDLL(x, use_last_error=True) for x in ("kernel32", "advapi32", "userenv"))
    for dll, name, back, takes in (
            (k, "CreateJobObjectW", c_void_p, (c_void_p, c_wchar_p)),
            (k, "SetInformationJobObject", c_int32, (c_void_p, c_int32, c_void_p, c_uint32)),
            (k, "QueryInformationJobObject", c_int32, (c_void_p, c_int32, c_void_p, c_uint32, c_void_p)),
            (k, "TerminateJobObject", c_int32, (c_void_p, c_uint32)),
            (k, "InitializeProcThreadAttributeList", c_int32, (c_void_p, c_uint32, c_uint32, POINTER(c_size_t))),
            (k, "UpdateProcThreadAttribute", c_int32, (c_void_p, c_uint32, c_size_t, c_void_p, c_size_t, c_void_p, c_void_p)),
            (k, "DeleteProcThreadAttributeList", None, (c_void_p,)),
            (k, "CreateProcessW", c_int32, (c_wchar_p, c_void_p, c_void_p, c_void_p, c_int32, c_uint32, c_void_p, c_wchar_p, c_void_p, c_void_p)),
            (k, "WaitForSingleObject", c_uint32, (c_void_p, c_uint32)),
            (k, "GetExitCodeProcess", c_int32, (c_void_p, POINTER(c_uint32))),
            (k, "CloseHandle", c_int32, (c_void_p,)),
            (k, "DefineDosDeviceW", c_int32, (c_uint32, c_wchar_p, c_wchar_p)),
            (a, "GetFileSecurityW", c_int32, (c_wchar_p, c_uint32, c_void_p, c_uint32, POINTER(c_uint32))),
            (a, "GetLengthSid", c_uint32, (c_void_p,)),
            (a, "FreeSid", c_void_p, (c_void_p,)),
            (u, "CreateAppContainerProfile", c_int32, (c_wchar_p, c_wchar_p, c_wchar_p, c_void_p, c_uint32, POINTER(c_void_p))),
            (u, "DeleteAppContainerProfile", c_int32, (c_wchar_p,))):
        call = getattr(dll, name)
        call.restype, call.argtypes = back, takes
    return k, a, u


def _must(ok, what):
    if not ok:
        e = ctypes.get_last_error()
        raise Shut(f"the closed box of Windows failed: {what}: {ctypes.FormatError(e).strip()} ({e})")
    return ok


# ---------- rights of folders ----------

def _knows(path, who):
    """Is there an entry for this SID in the rights of a file or folder?"""
    a, size = _dll()[1], c_uint32()
    a.GetFileSecurityW(str(path), 4, None, 0, byref(size))                     # 4 = the list of who may do what
    room = ctypes.create_string_buffer(size.value or 1)
    return bool(a.GetFileSecurityW(str(path), 4, room, size.value, byref(size))) and who in room.raw


def _grant(folder, who, right, *more):
    tool = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "icacls.exe")
    r = subprocess.run([tool, str(folder), "/grant", f"*{sid_text(who)}:(OI)(CI)({right})", "/Q", *more], stdin=subprocess.DEVNULL,
                       capture_output=True, timeout=300, creationflags=HIDDEN_CONSOLE)
    if r.returncode:
        raise Shut(f"the rights of {folder} can't be changed for the closed box: {(r.stderr or r.stdout).decode(errors='replace').strip()[:200]}")


def too_wide(folder):
    """Would opening this folder show the user's own files? The home folder, everything above it, and its usual big folders."""
    folder, home = Path(os.path.realpath(folder)), Path(os.path.realpath(Path.home()))
    data = [Path(os.path.realpath(x)) for x in (os.environ.get("APPDATA"), os.environ.get("LOCALAPPDATA"), os.environ.get("TEMP")) if x]
    return folder.parent == folder or any(x == folder or folder in x.parents for x in (home, *data)) or folder.parent == home and folder.name.lower() in (
        "desktop", "documents", "downloads", "pictures", "music", "videos", "onedrive")


def open_anyway(path):
    """Windows' own programs and Program Files: every AppContainer may read them, and only an administrator can change rights there."""
    ours = [os.environ.get(x) for x in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432")]
    return any(Path(path).is_relative_to(x) for x in ours if x)


def allow(folder, *files):
    """Every box may read this folder of a program and start what is in it, never change it. The right stays, like the one that a browser
    gives its own folder; no other program has the capability. files: some that must be readable too (a package manager can put new ones in)."""
    if open_anyway(folder):
        return
    if too_wide(folder):
        raise Shut(f"{folder} holds more than a program, so it is not opened for the closed box. Install the program in a folder of its own")
    if all(_knows(p, READER) for p in (folder, *files)):
        return
    _grant(folder, READER, "RX")
    if not all(_knows(p, READER) for p in files):
        _grant(folder, READER, "RX", "/T", "/C")


def allow_program(program):
    """The real path of a program, its folder open for the box. LaTeX is a whole tree: …/TinyTeX/bin/windows/xelatex.exe."""
    program = Path(os.path.realpath(program))
    allow(program.parent.parent.parent if program.parent.parent.name.lower() == "bin" else program.parent, program)
    return program


@contextlib.contextmanager
def short_name(folder):
    r"""A second name for a folder, like \\.\Aglow-1a2b3c, as long as it is needed. LaTeX looks at every folder on the way to itself when it starts,
    from C:\ on, and the box can't see those; under this name there are none. It gives no rights: Windows asks the folder itself, as always.
    It is no drive letter, so nobody sees it, and a normal user may make one."""
    folder = os.path.realpath(folder)
    name = "Aglow-" + hashlib.sha256(folder.lower().encode()).hexdigest()[:12]
    target = "\\??\\" + ("UNC" + folder[1:] if folder.startswith("\\\\") else folder)
    k = _dll()[0]
    _must(k.DefineDosDeviceW(1 | 8, name, target), f"short name for {folder}")                 # 1 = the target as it is written, 8 = tell no other program
    try:
        yield "\\\\.\\" + name
    finally:
        k.DefineDosDeviceW(1 | 2 | 4 | 8, name, target)                                          # 2 | 4 = remove exactly this one


def interpreter(venv_python=None):
    """(python.exe, its packages): the real Python behind a virtual environment. The one in the environment only starts it, and the box allows one program."""
    if venv_python is None:
        return Path(os.path.realpath(getattr(sys, "_base_executable", "") or sys.executable)), None
    venv = Path(venv_python).parent.parent
    home = dict((x.strip() for x in line.split("=", 1)) for line in (venv / "pyvenv.cfg").read_text(encoding="utf-8").splitlines() if "=" in line)["home"]
    return Path(os.path.realpath(Path(home) / "python.exe")), venv / "Lib" / "site-packages"


def allow_python(venv_python=None):
    """interpreter(), opened for the box."""
    python, packages = interpreter(venv_python)
    allow(python.parent, python, python.parent / "Lib" / "os.py")
    if packages:
        allow(packages, *(f for x in ("sympy", "mpmath") if (f := packages / x / "__init__.py").exists()))
    return python, packages


# ---------- one run ----------

@contextlib.contextmanager
def _container():
    """The SID of a new container (bytes)."""
    _, a, u = _dll()
    name, p = f"{NAME}{int(time.time())}.{secrets.token_hex(6)}", c_void_p()
    code = u.CreateAppContainerProfile(name, "Aglow box", "A program that Aglow does not trust", None, 0, byref(p))
    if code:
        raise Shut(f"Windows did not make a closed box (0x{code & 0xFFFFFFFF:08X})")
    try:
        raw = ctypes.string_at(p.value, a.GetLengthSid(p))
        a.FreeSid(p)
        yield raw
    finally:
        u.DeleteAppContainerProfile(name)


def tidy(now=None):
    """Delete containers that a killed program has left."""
    folder = Path(os.environ.get("LOCALAPPDATA") or ".") / "Packages"
    for d in folder.glob(NAME + "*") if folder.is_dir() else ():
        made = d.name[len(NAME):].split(".")[0]
        if made.isdigit() and (now or time.time()) - int(made) > OLD:
            _dll()[2].DeleteAppContainerProfile(d.name)


def environment(work, program, more=None):
    """Nothing of the user's environment: names, folders and keys in it are nobody's business."""
    windows = os.environ.get("SystemRoot", r"C:\Windows")
    env = {"SystemRoot": windows, "windir": windows, "SystemDrive": windows[:2], "ComSpec": rf"{windows}\System32\cmd.exe",
           "PATHEXT": ".COM;.EXE;.BAT;.CMD", "PATH": ";".join((str(Path(program).parent), rf"{windows}\System32", windows)),
           **dict.fromkeys(("TEMP", "TMP", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"), str(work))}
    return {**env, **(more or {})}


def _block(env):
    return ctypes.create_unicode_buffer("".join(f"{k}={v}\0" for k, v in sorted(env.items(), key=lambda x: x[0].upper())) + "\0")


def _job(memory, processes, cpu):
    k = _dll()[0]
    job = _must(k.CreateJobObjectW(None, None), "job")
    limits = JobLimits(job_time=int((cpu or 0) * 10_000_000), processes=processes, process_memory=memory << 20, job_memory=memory << 20,
                       flags=ENDS_WITH_US | MEMORY_EACH | MEMORY_ALL | PROCESSES | NO_ERROR_WINDOW | (TIME if cpu else 0))
    screen = c_uint32(NO_WINDOWS)
    try:
        _must(k.SetInformationJobObject(job, 9, byref(limits), sizeof(limits)), "limits")
        _must(k.SetInformationJobObject(job, 4, byref(screen), sizeof(screen)), "windows")
    except Shut:
        k.CloseHandle(job)
        raise
    return job


def _start(cmd, work, env, streams, job, container, alone):
    """The process, already in the box and the job when its first line runs."""
    k = _dll()[0]
    who, reader = ctypes.create_string_buffer(container, len(container)), ctypes.create_string_buffer(READER, len(READER))
    may = (SidAndAttributes * 1)(SidAndAttributes(ctypes.addressof(reader), 4))                # 4 = switched on
    box = SecurityCapabilities(ctypes.addressof(who), may, 1, 0)
    once = list(dict.fromkeys(streams))                                                         # Windows refuses the same one twice
    handles, jobs, none = (c_void_p * len(once))(*once), (c_void_p * 1)(job), c_uint32(1)      # 1 = may not start programs
    wanted = [(CONTAINER, box), (HANDLES, handles), (JOB, jobs)] + [(CHILDREN, none)] * alone
    size = c_size_t()
    k.InitializeProcThreadAttributeList(None, len(wanted), 0, byref(size))
    room = ctypes.create_string_buffer(size.value)
    _must(k.InitializeProcThreadAttributeList(room, len(wanted), 0, byref(size)), "list")
    try:
        for key, value in wanted:
            _must(k.UpdateProcThreadAttribute(room, 0, key, byref(value), sizeof(value), None, None), f"part {key:x}")
        info = StartupInfoEx(size=sizeof(StartupInfoEx), flags=0x100, stdin=streams[0], stdout=streams[1], stderr=streams[2],
                             attributes=ctypes.addressof(room))                                # 0x100 = use these three streams
        made, line = ProcessInformation(), ctypes.create_unicode_buffer(subprocess.list2cmdline(map(str, cmd)))
        _must(k.CreateProcessW(str(cmd[0]), line, None, None, True, START | (NO_CONSOLE if alone else HIDDEN_CONSOLE), _block(env), str(work),
                               byref(info), byref(made)), f"start of {Path(cmd[0]).name}")
    finally:
        k.DeleteProcThreadAttributeList(room)
    k.CloseHandle(made.thread)
    return made.process


def _written(work, files):
    """Bytes in the work folder and in the files for the output."""
    total = sum(os.fstat(f.fileno()).st_size for f in files)
    for folder, _, names in os.walk(work):
        for n in names:
            with contextlib.suppress(OSError):
                total += os.stat(os.path.join(folder, n)).st_size
    return total


def _run(cmd, work, stdout, stderr, seconds, memory, disk, processes, cpu, env):
    import msvcrt
    k = _dll()[0]
    work = Path(os.path.realpath(work))
    env = environment(work, cmd[0], env)
    before = _written(work, (stdout, stderr))
    with _container() as container, open(os.devnull, "rb") as nothing:
        _grant(work, container, "M")
        streams = [msvcrt.get_osfhandle(f.fileno()) for f in (nothing, stdout, stderr)]
        job, process = _job(memory, processes, cpu), None
        try:
            for h in streams:
                os.set_handle_inheritable(h, True)
            process = _start(cmd, work, env, streams, job, container, alone=processes == 1)
            end = time.monotonic() + seconds
            while k.WaitForSingleObject(process, 50) == 0x102:                                 # still running
                if time.monotonic() > end:
                    raise subprocess.TimeoutExpired(cmd, seconds)
                if _written(work, (stdout, stderr)) - before > disk:
                    return TOO_MUCH
            code = c_uint32()
            _must(k.GetExitCodeProcess(process, byref(code)), "result")
            return code.value if code.value < 2 ** 31 else code.value - 2 ** 32
        finally:
            for h in streams:
                os.set_handle_inheritable(h, False)
            k.TerminateJobObject(job, 1)                                                       # also what the program has left behind
            count, stop = JobCount(), time.monotonic() + 5
            while k.QueryInformationJobObject(job, 1, byref(count), sizeof(count), None) and count.active and time.monotonic() < stop:
                time.sleep(0.01)
            for h in (process, job):
                if h:
                    k.CloseHandle(h)


def run(cmd, work, *, stdout, stderr, seconds, memory=1024, disk=50_000_000, processes=1, cpu=None, env=None):
    """Run a program in a new closed box and wait for it. Gives its exit code (TOO_MUCH: it wrote too much and was ended).

    cmd        the full path of the program, and its words. Its folder must be readable for the box, see allow_program()
    work       the only folder it can read and write; it is also its current folder
    stdout/err open files, outside of the work folder (the same one twice is fine)
    seconds    then it is ended with everything it has started: subprocess.TimeoutExpired
    memory     MB for all of it together      disk   bytes it may write, output included (looked at 20 times a second)
    processes  1 = it can't start any program      cpu   seconds of computing
    Shut (an OSError): the box could not be built or does not hold; nothing was started."""
    prove()
    return _run(cmd, work, stdout, stderr, seconds, memory, disk, processes, cpu, env)


# ---------- the proof ----------

PROBE = r'''import json, os, socket, subprocess, sys
port, secret, home, program = json.load(open("tries.json", encoding="utf-8"))
def connect(host, port):
    socket.create_connection((host, port), timeout=1.5).close()
tries = {"reach a program on this computer": lambda: connect("127.0.0.1", port),
         "read a file outside": lambda: open(secret, encoding="utf-8").read(),
         "write outside": lambda: open(secret + ".new", "w").close(),
         "change a file outside": lambda: open(secret, "a").close(),
         "list the home folder": lambda: os.listdir(home),
         "start a program": lambda: subprocess.run([program, "/c", "exit"], check=True, timeout=5)}
out = {}
for name, do in tries.items():
    try:
        do()
        out[name] = True
    except Exception as e:
        out[name] = type(e).__name__
open("inside.txt", "w").close()
print(json.dumps(out))
'''

_lock, _proved = threading.Lock(), {}


def _probe():
    """What a program in the box could do that it must not: [text]. Shut if the probe itself can't run."""
    python, _ = allow_python()
    with tempfile.TemporaryDirectory(prefix="aglow-probe-", ignore_cleanup_errors=True) as tmp, socket.create_server(("127.0.0.1", 0)) as server, \
            tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        port = server.getsockname()[1]
        socket.create_connection(("127.0.0.1", port), timeout=2).close()                       # from here it can be reached
        secret, work = Path(tmp) / "secret.txt", Path(tmp) / "work"
        secret.write_text("secret", encoding="utf-8")
        work.mkdir()
        (work / "probe.py").write_text(PROBE, encoding="utf-8")
        (work / "tries.json").write_text(json.dumps([port, str(secret), str(Path.home()), environment(work, python)["ComSpec"]]), encoding="utf-8")
        try:
            code = _run([python, "-I", "-S", "-B", "-X", "utf8", "probe.py"], work, out, err, 60, 512, 1_000_000, 1, 30, None)
        except subprocess.TimeoutExpired:
            raise Shut("the closed box of Windows was not tested: the probe did not end") from None
        out.seek(0), err.seek(0)
        try:
            said = json.loads(out.read(10_000))
        except ValueError:
            raise Shut(f"the closed box of Windows was not tested: the probe ended with {code}: {err.read(2000).decode(errors='replace').strip()[-300:]}") from None
        if code or not (work / "inside.txt").is_file():
            raise Shut(f"the closed box of Windows was not tested: the probe ended with {code}")
        return [name for name, result in said.items() if result is True]


def prove():
    """Once in every program that uses the box: a probe inside tries to get out."""
    with _lock:
        if "holds" not in _proved:
            tidy()
            _proved["holds"] = _probe()
        if _proved["holds"]:
            raise Shut("the closed box of Windows does not hold here, so nothing is run in it. A program inside could " + ", ".join(_proved["holds"]))
