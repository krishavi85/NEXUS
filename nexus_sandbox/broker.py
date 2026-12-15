"""NEXUS Secure Execution Broker (EXPERIMENTAL prototype; Windows only; no administrator rights needed).

Runs ONE command inside a Windows AppContainer with:
* explicit, revocable filesystem grants (DACL grant to the container SID; Low integrity label on writable grants);
* a private TEMP/HOME/tools directory OUTSIDE the workspace, and an explicit environment block;
* network none | internet (`internetClient`): "internet" is NOT destination-restricted and reaches the LAN too;
  loopback stays blocked for containers;
* a Job Object for process-tree containment, kill-on-close, process-count and memory limits, and a wall-clock timeout;
* stdio through inherited file handles restricted by a PROC_THREAD_ATTRIBUTE_HANDLE_LIST.
NOT covered: the container can still read HKCU\\Environment (the user's persistent environment variables) and whatever is
granted to ALL APPLICATION PACKAGES, and the tool inside can read any credential handed to it.
A Job Object alone is NOT a security boundary - the AppContainer is the isolation candidate; the job only manages the tree.
Nothing here changes system policy, installs components or needs elevation. ACLs are changed ONLY on paths the caller grants, and are removed afterwards.
"""
import contextlib
import ctypes
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path

if not __package__:                                     # started as the watchdog: make the package importable
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from nexus_sandbox import acl as see_acl

os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"          # never run a helper planted in the current directory
SYSDIR = os.path.join(os.environ.get("SystemRoot", "C:\\Windows"), "System32")
JOURNAL = Path(tempfile.gettempdir()) / "nexus-see-journal"     # what each run holds, so a killed broker can be cleaned up
QUARANTINE = Path(tempfile.gettempdir()) / "nexus-quarantine"  # host-executed configuration a run created, moved aside
OUTPUT_LIMIT = 2_000_000

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
adv = ctypes.WinDLL("advapi32", use_last_error=True)
userenv = ctypes.WinDLL("userenv", use_last_error=True)


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR),
                ("lpTitle", wintypes.LPWSTR), ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
                ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD), ("dwXCountChars", wintypes.DWORD),
                ("dwYCountChars", wintypes.DWORD), ("dwFillAttribute", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD), ("lpReserved2", ctypes.c_void_p),
                ("hStdInput", wintypes.HANDLE), ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE)]


class STARTUPINFOEXW(ctypes.Structure):
    _fields_ = [("StartupInfo", STARTUPINFOW), ("lpAttributeList", ctypes.c_void_p)]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE),
                ("dwProcessId", wintypes.DWORD), ("dwThreadId", wintypes.DWORD)]


class SID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]


class SECURITY_CAPABILITIES(ctypes.Structure):
    _fields_ = [("AppContainerSid", ctypes.c_void_p), ("Capabilities", ctypes.c_void_p),
                ("CapabilityCount", wintypes.DWORD), ("Reserved", wintypes.DWORD)]


class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", wintypes.BOOL)]


class _BASIC(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]


class _IO(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint64) for n in ("a", "b", "c", "d", "e", "f")]


class _EXT(ctypes.Structure):
    _fields_ = [("Basic", _BASIC), ("Io", _IO), ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcess", ctypes.c_size_t), ("PeakJob", ctypes.c_size_t)]


class _ACCT(ctypes.Structure):
    _fields_ = [("TotalUserTime", ctypes.c_int64), ("TotalKernelTime", ctypes.c_int64), ("ThisPeriodUser", ctypes.c_int64),
                ("ThisPeriodKernel", ctypes.c_int64), ("TotalPageFaultCount", wintypes.DWORD),
                ("TotalProcesses", wintypes.DWORD), ("ActiveProcesses", wintypes.DWORD), ("TotalTerminated", wintypes.DWORD)]


for fn, args in {
    (k32, "CreateProcessW"): [wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL, wintypes.DWORD,
                              ctypes.c_void_p, wintypes.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p],
    (k32, "ResumeThread"): [wintypes.HANDLE], (k32, "WaitForSingleObject"): [wintypes.HANDLE, wintypes.DWORD],
    (k32, "GetExitCodeProcess"): [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)],
    (k32, "AssignProcessToJobObject"): [wintypes.HANDLE, wintypes.HANDLE], (k32, "TerminateJobObject"): [wintypes.HANDLE, wintypes.UINT],
    (k32, "CloseHandle"): [wintypes.HANDLE],
    (k32, "SetInformationJobObject"): [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD],
    (k32, "QueryInformationJobObject"): [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p],
    (k32, "CreateFileW"): [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE],
    (adv, "ConvertStringSidToSidW"): [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)],
    (adv, "ConvertSidToStringSidW"): [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)],
    (k32, "TerminateProcess"): [wintypes.HANDLE, wintypes.UINT],
    (k32, "DefineDosDeviceW"): [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR],
    (k32, "QueryDosDeviceW"): [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD],
    (k32, "OpenProcess"): [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD],
    (k32, "CreateMutexW"): [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR],
    (k32, "ReleaseMutex"): [wintypes.HANDLE],
}.items():
    getattr(fn[0], fn[1]).argtypes = args
k32.CreateFileW.restype = wintypes.HANDLE
k32.CreateJobObjectW.restype = wintypes.HANDLE
k32.OpenProcess.restype = wintypes.HANDLE
k32.CreateMutexW.restype = wintypes.HANDLE
INVALID = wintypes.HANDLE(-1).value
EXTENDED_STARTUPINFO_PRESENT, CREATE_SUSPENDED, CREATE_NO_WINDOW, CREATE_UNICODE_ENVIRONMENT = 0x80000, 0x4, 0x8000000, 0x400
ATTR_SECURITY_CAPABILITIES, ATTR_HANDLE_LIST, ATTR_JOB_LIST = 0x20009, 0x20002, 0x2000D
STARTF_USESTDHANDLES = 0x100


class BrokerError(RuntimeError):
    pass


@dataclass(frozen=True)
class Grant:
    path: Path
    mode: str = "read"          # "read" (read+execute) or "modify"


@dataclass
class Policy:
    workspace: Path
    grants: list = field(default_factory=list)      # extra Grants (e.g. a read-only toolchain)
    network: str = "none"                           # "none" | "internet"
    env: dict = field(default_factory=dict)         # explicit extra environment variables
    timeout: float = 60.0
    max_processes: int = 16
    memory_mb: int = 1024
    home_files: dict = field(default_factory=dict)  # {source Path: "relative/dest"} copied into the PRIVATE home only
    home_text: dict = field(default_factory=dict)   # {"relative/dest": "generated text"} written into the PRIVATE home only
    mount: bool = False                             # present workspace and private dir to the container as two drive roots
    writable_roots: list = field(default_factory=list)   # allow-list for writable grants; empty = the temp directory only
    tools: dict = field(default_factory=dict)       # {name: source Path} copied into <private>/tools; use {TOOLS} in argv


@dataclass
class Result:
    exit_code: object
    stdout: str
    stderr: str
    duration: float
    timed_out: bool
    orphans_terminated: int
    acl_revoked: bool
    profile_deleted: bool
    private_dir_removed: bool
    sid: str
    cleanup_errors: list = field(default_factory=list)
    quarantined: list = field(default_factory=list)      # host-executed configuration moved out of writable grants
    output_exceeded: bool = False                        # stopped for writing far more output than is kept


def _forbidden(path):
    p = Path(path).resolve()
    home = Path.home().resolve()
    if p == p.parent:
        return "a drive root"
    if p == home or p in home.parents:
        return "the user profile or one of its parents"
    sensitive = [os.environ.get(k) for k in ("SystemRoot", "APPDATA", "ProgramData", "ProgramFiles", "ProgramFiles(x86)")]
    sensitive += [home / n for n in (".ssh", ".claude", ".codex", ".aws", ".azure", ".gnupg", ".config", ".claude-chatgpt-bridge")]
    for name, own in (("cleanup journal", JOURNAL), ("quarantine", QUARANTINE)):
        own = own.resolve()
        if p == own or p in own.parents or own in p.parents:
            return "overlapping the broker's %s" % name
    local = os.environ.get("LOCALAPPDATA")
    temp = Path(tempfile.gettempdir()).resolve()
    if local and _within(p, Path(local).resolve()) and not _within(p, temp):
        return "inside local application data"
    for bad in (Path(x).resolve() for x in sensitive if x):
        if p == bad or bad in p.parents:
            return "inside a system or credential directory (%s)" % bad.name
    return None


def _within(path, root):
    return path == root or root in path.parents


def _checked_grant(grant, writable_roots=()):
    if str(grant.path).startswith(("\\\\", "//")):              # \\?\ and network forms slip past the folder comparisons
        raise BrokerError("refusing to grant %s: use a plain local path" % grant.path)
    raw = os.path.abspath(str(grant.path))
    if any(see_acl.is_reparse(p) for p in (Path(raw), *Path(raw).parents)):
        raise BrokerError("refusing to grant %s: its path goes through a junction or symbolic link" % raw)
    path = Path(raw).resolve(strict=True)
    why = _forbidden(path)
    if why:
        raise BrokerError("refusing to grant %s: that is %s" % (path, why))
    if grant.mode not in ("read", "modify"):
        raise BrokerError("grant mode must be read or modify")
    if grant.mode == "modify":                                  # hooks and tool configuration run on the HOST later
        roots = [Path(r).resolve() for r in writable_roots] or [Path(tempfile.gettempdir()).resolve()]
        if not any(_within(path, r) for r in roots):
            raise BrokerError("refusing a writable grant outside the allowed roots: %s" % path)
        for p, is_dir in see_acl.walk(path):
            if is_dir and see_acl.is_git_layout(p):
                raise BrokerError("refusing a writable grant holding a git repository: run on a staged copy of the files")
            if p.name.rstrip(". ").lower() in see_acl.HOST_CONFIG:
                raise BrokerError("refusing a writable grant holding %s: run on a staged copy of the files" % p.name)
    return Grant(path, grant.mode)


def _destination(base, rel):
    """Join a caller-supplied relative destination, refusing anything that could leave *base*."""
    r = Path(rel)
    if r.anchor or not r.parts or ".." in r.parts or ":" in str(rel):
        raise BrokerError("destination must be a plain relative path: %r" % str(rel))
    return base / r


def free_letters():
    return [c for c in "ZYXWVUTSRQPONMLKJIHGFED" if not os.path.exists(c + ":" + os.sep)]


def _mapping(letter):
    buf = ctypes.create_unicode_buffer(2048)
    return buf.value if k32.QueryDosDeviceW(letter + ":", buf, 2048) else ""


def _map_drive(path, intend, abandon):
    """Map a free drive letter to *path* (what `subst` does). A letter another program holds is left untouched.
    *intend* records the letter in the journal BEFORE it is defined."""
    target = "\\??\\" + str(path)
    with _mutex("nexus-see-drives", wait_ms=10000):
        for letter in free_letters():
            if _mapping(letter):
                continue
            intend(letter)
            if k32.DefineDosDeviceW(0, letter + ":", str(path)) and _mapping(letter).lower() == target.lower():
                return letter
            _unmap_drive(letter, path)
            abandon()
    raise BrokerError("no free drive letter for the mount")


def _unmap_drive(letter, path):
    k32.DefineDosDeviceW(0x2 | 0x4, letter + ":", str(path))     # REMOVE_DEFINITION | EXACT_MATCH_ON_REMOVE: only ours


@contextlib.contextmanager
def _mutex(name, wait_ms=0):
    handle = k32.CreateMutexW(None, False, "Local\\" + name)
    if not handle:
        raise BrokerError("cannot create lock %s" % name)
    try:
        if k32.WaitForSingleObject(handle, wait_ms) not in (0, 0x80):
            raise BrokerError("another execution holds the lock %s" % name)
        try:
            yield
        finally:
            k32.ReleaseMutex(handle)
    finally:
        k32.CloseHandle(handle)


_HELD = set()


@contextlib.contextmanager
def workspace_lock(path):
    key = hashlib.sha256(str(Path(path).resolve()).lower().encode()).hexdigest()[:32]
    if key in _HELD:                                            # a Windows mutex is re-entrant within one thread
        raise BrokerError("another execution is using this workspace")
    with _mutex("nexus-see-ws-" + key):
        _HELD.add(key)
        try:
            yield
        finally:
            _HELD.discard(key)


def _move_aside(path):
    """Rename out of the writable folder (reversible). A junction is only unlinked, never followed."""
    if see_acl.is_reparse(path):
        os.rmdir(path)
        return _record(path, "(junction removed)")
    name = "%s-%s" % (uuid.uuid4().hex[:8], path.name.lstrip("."))
    try:
        QUARANTINE.mkdir(exist_ok=True)
        dest = QUARANTINE / name
        os.replace(path, see_acl.long_path(dest))
    except OSError:                                   # another volume: neutralise it where it is instead
        dest = path.with_name("nexus-quarantined-" + name)
        os.replace(path, dest)
    return _record(path, str(dest).replace("\\\\?\\", ""))


def _record(source, dest):
    """A lasting note of what was moved, for cleanups that no caller is waiting on."""
    with contextlib.suppress(OSError):
        QUARANTINE.mkdir(exist_ok=True)
        with open(QUARANTINE / "moved.log", "a", encoding="utf-8") as log:
            log.write("%s <- %s\n" % (dest, str(source).replace("\\\\?\\", "")))
    return dest


def _claim(journal, state):
    """Journal what this run will write to, unless a live run already writes to the same, a parent or a child folder."""
    with _mutex("nexus-see-claims", wait_ms=10000):
        mine = [Path(c) for c in state["claims"]]
        for other in JOURNAL.glob("*.json"):
            try:
                if not _alive(int(other.stem.rsplit("-", 1)[1])):
                    continue
                theirs = [Path(c) for c in json.loads(other.read_text(encoding="utf-8")).get("claims", [])]
            except (OSError, ValueError, IndexError, AttributeError, TypeError):
                continue
            if any(_within(a, b) or _within(b, a) for a in mine for b in theirs):
                raise BrokerError("another execution is using an overlapping folder")
        _save(journal, state)


def _cleanup(state):
    """Undo everything a run holds. Each step is guarded on its own, secrets go first; returns the errors."""
    errors = []

    def step(what, fn):
        try:
            if fn() is False:
                errors.append(what + " failed")
        except Exception as exc:                                 # one failure must never skip the remaining steps
            errors.append("%s failed: %s" % (what, type(exc).__name__))
    private = state.get("private")
    if private:
        step("remove private directory", lambda: remove_tree(private))
    for letter, path in state.get("drives", []):
        step("remove drive mapping " + letter, lambda: _unmap_drive(letter, path))
    for entry in state.get("grants", []):
        path, mode, labels = entry[:3]
        ids = entry[3] if len(entry) > 3 else None
        if os.path.exists(path):
            write = mode == "modify"
            first = not state.get("retry")   # a retry only takes access back: the owner may have worked here since
            owners = not (private and _within(Path(path), Path(private)))      # never move anything out of the private dir
            planted = [] if first and write and owners and labels else None
            step("revoke grant on " + path,
                 lambda: not see_acl.revoke_tree(path, state["sid_ptr"], labels if write else None,
                                                 ids if write and first else None, planted))
            for found in sorted(planted or [], key=lambda p: len(p.parts), reverse=True):      # innermost first
                step("quarantine %s" % str(found).replace("\\\\?\\", ""),
                     lambda: state.setdefault("quarantined", []).append(_move_aside(found)))
    if state.get("profile"):
        step("delete AppContainer profile", lambda: userenv.DeleteAppContainerProfile(state["profile"]) == 0)
    return errors


def _sid_ptr(sid_s):
    sid = ctypes.c_void_p()
    if not adv.ConvertStringSidToSidW(sid_s, ctypes.byref(sid)):
        raise BrokerError("invalid SID in journal")
    return sid.value


def _save(journal, state):
    """Persisted BEFORE each resource is created. Holds paths, labels and names only, never secrets."""
    data = {k: v for k, v in state.items() if k != "sid_ptr"}
    tmp = journal.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, journal)


PROFILE_NAME = re.compile(r"nexus\.see\.([0-9a-f]{12})")


def _container_sid(name):
    sid = ctypes.c_void_p()
    userenv.DeriveAppContainerSidFromAppContainerName(name, ctypes.byref(sid))
    return _sid_str(sid)


def _validated(state):
    """A journal is data on disk: act only on what this broker could itself have written."""
    match = PROFILE_NAME.fullmatch(state["profile"])
    if not match or state["sid"] != _container_sid(state["profile"]):
        raise ValueError("journal does not describe a broker run")
    private = Path(tempfile.gettempdir()).resolve() / ("nexus-see-" + match[1])
    if state["private"] not in (None, str(private)):
        raise ValueError("journal names a directory this broker does not own")
    for entry in state.get("grants", []):
        if not _within(Path(entry[0]).resolve(), private) and _forbidden(entry[0]):
            raise ValueError("journal names a folder no run could have been granted")
    return state


def reap(journal):
    """Clean up after a run whose broker process is gone. A damaged or forged journal is set aside, never obeyed."""
    with _mutex("nexus-see-reap", wait_ms=60000):
        try:
            text = Path(journal).read_text(encoding="utf-8")
        except OSError:
            return []
        try:
            state = _validated(json.loads(text))
            state["sid_ptr"] = _sid_ptr(state["sid"])
            errors = _cleanup(state)
        except (ValueError, KeyError, TypeError, AttributeError, BrokerError) as exc:
            os.replace(journal, Path(journal).with_suffix(".bad"))
            return ["journal quarantined: %s" % type(exc).__name__]
        if not errors:
            Path(journal).unlink(missing_ok=True)
        else:
            state["retry"] = True
            _save(Path(journal), state)
        return errors


def _alive(pid):
    handle = k32.OpenProcess(0x00100000, False, pid)             # SYNCHRONIZE
    alive = bool(handle) and k32.WaitForSingleObject(handle, 0) == 0x102
    if handle:
        k32.CloseHandle(handle)
    return alive


def reap_stale():
    """Run at every start: covers power loss, a killed watchdog, and private directories left with no journal."""
    for journal in JOURNAL.glob("*.json"):
        try:
            pid = int(journal.stem.rsplit("-", 1)[1])
        except (IndexError, ValueError):
            continue
        if not _alive(pid):
            reap(journal)
    for private in Path(tempfile.gettempdir()).glob("nexus-see-*"):
        suffix = private.name[len("nexus-see-"):]
        if re.fullmatch(r"[0-9a-f]{12}", suffix) and not any(JOURNAL.glob("nexus.see.%s-*.json" % suffix)):
            remove_tree(private)


def _watch(pid, journal):
    """Detached watchdog: cleans up at once if the broker is killed or its console closes."""
    handle = k32.OpenProcess(0x00100000, False, pid)
    if handle:
        while k32.WaitForSingleObject(handle, 500) == 0x102:
            if not os.path.exists(journal):
                return
    time.sleep(0.5)                                              # let kill-on-close finish the contained processes
    for _ in range(5):
        if not reap(journal):
            return
        time.sleep(1)


def remove_tree(path, attempts=5):
    """Delete a private directory, including read-only files and paths beyond MAX_PATH. True only if it is really gone."""
    target = see_acl.long_path(path)

    def writable(fn, p, _exc):
        try:
            os.chmod(p, stat.S_IWRITE)
            fn(p)
        except OSError:
            pass
    for _ in range(attempts):
        shutil.rmtree(target, onexc=writable)          # rmtree removes a junction itself, never its target
        if not os.path.exists(target):
            return True
        # a tool may have locked down something it created in its own home: take the permissions back, then retry.
        # (Not `icacls /T`: it can reach through a junction and rewrite permissions outside this folder.)
        for p, is_dir in see_acl.walk(path, []):                 # each folder is reset before it is listed
            with contextlib.suppress(OSError):
                if is_dir or os.lstat(p).st_nlink == 1:
                    see_acl.inherit_only(p)
        time.sleep(0.3)
    return False


def _sid_str(sid):
    s = wintypes.LPWSTR()
    adv.ConvertSidToStringSidW(sid, ctypes.byref(s))
    return s.value


def _env_block(env):
    s = "".join("%s=%s\0" % (k, v) for k, v in sorted(env.items())) + "\0"
    return ctypes.create_unicode_buffer(s, len(s))


def _open_inheritable(path, write):
    sa = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), None, True)
    h = k32.CreateFileW(str(path), 0x40000000 if write else 0x80000000, 3, ctypes.byref(sa), 2 if write else 3, 0x80, None)
    if h == INVALID:
        raise BrokerError("CreateFileW(%s) failed: %d" % (path, ctypes.get_last_error()))
    return h


def run(argv, policy):
    """Run argv (list) in a fresh AppContainer under *policy*; always revoke/cleanup. Returns Result."""
    if not argv or not isinstance(argv, (list, str)):
        raise BrokerError("argv must be a non-empty list (or a raw command-line string)")
    reap_stale()
    workspace = _checked_grant(Grant(Path(policy.workspace), "modify"), policy.writable_roots)
    ws = workspace.path
    extra = [_checked_grant(g, policy.writable_roots) for g in policy.grants]
    if policy.network not in ("none", "internet"):
        raise BrokerError("network must be none or internet")
    probe = Path("P:\\home")
    for rel in [*policy.home_files.values(), *policy.home_text]:
        _destination(probe, rel)
    for name in policy.tools:
        if len(Path(name).parts) != 1:
            raise BrokerError("tool name must be a file name: %r" % name)
        _destination(probe, name)
    with workspace_lock(ws):
        return _run_locked(argv, policy, ws, [workspace] + extra)


def watchdog_command(journal):
    """How to start the cleanup watchdog. The installed app has no script to run: it is its own helper."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--sandbox-watch", str(os.getpid()), str(journal)]
    return [sys.executable, str(Path(__file__).resolve()), "watch", str(os.getpid()), str(journal)]


def _run_locked(argv, policy, ws, grants):
    name = "nexus.see." + uuid.uuid4().hex[:12]
    sid = ctypes.c_void_p()
    userenv.DeriveAppContainerSidFromAppContainerName(name, ctypes.byref(sid))
    sid_s = _sid_str(sid)
    JOURNAL.mkdir(exist_ok=True)
    journal = JOURNAL / ("%s-%d.json" % (name, os.getpid()))
    state = {"profile": name, "sid": sid_s, "sid_ptr": sid.value, "private": None, "drives": [], "grants": [],
             "claims": [str(g.path) for g in grants if g.mode == "modify"]}
    _claim(journal, state)
    job = None
    handles = []
    pi = PROCESS_INFORMATION()
    res = dict(exit_code=None, timed_out=False, orphans_terminated=0, output_exceeded=False)
    out = err = ""
    t0 = time.time()
    try:
        watch = watchdog_command(journal)
        quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:    # break away from the parent's job where it allows, so a tree kill does not take the watchdog too
            subprocess.Popen(watch, creationflags=0x00000008 | 0x00000200 | 0x01000000, **quiet)
        except OSError:
            subprocess.Popen(watch, creationflags=0x00000008 | 0x00000200, **quiet)
        sid = ctypes.c_void_p()
        hr = userenv.CreateAppContainerProfile(name, name, "NEXUS secure execution", None, 0, ctypes.byref(sid))
        if hr != 0:
            raise BrokerError("CreateAppContainerProfile failed hr=0x%x" % (hr & 0xFFFFFFFF))
        private = Path(tempfile.gettempdir()).resolve() / ("nexus-see-" + name.rsplit(".", 1)[1])
        state["private"] = str(private)
        _save(journal, state)
        # fresh (fails if anything is already there) and owner-private: Windows then refuses objects created inside with
        # permissions of the creator's choosing, which the owner might not be able to undo
        private.mkdir(mode=0o700)
        tmp, home, io, tools_dir = private / "tmp", private / "home", private / "io", private / "tools"
        for d in (tmp, home, io, tools_dir):
            d.mkdir()
        if policy.mount:
            # AppContainers cannot lstat the drive root (EPERM on C:\\), which breaks tools that walk their path chain.
            # So the workspace and the private directory are each presented as the ROOT of a drive letter.
            roots = []
            for target in (ws, private):
                def intend(letter, target=target):
                    state["drives"].append([letter, str(target)])
                    _save(journal, state)
                letter = _map_drive(target, intend, state["drives"].pop)
                roots.append(Path(letter + ":" + os.sep))
            ws_view, private_view = roots
            vp = lambda p: str(private_view / Path(p).relative_to(private))
            cwd = str(ws_view)
        else:
            vp = str
            cwd = str(ws)
        for g in grants + [Grant(private, "read"), Grant(tmp, "modify"), Grant(home, "modify")]:
            try:
                labels, ids = see_acl.snapshot(g.path)
            except OSError as exc:
                raise BrokerError(str(exc))
            state["grants"].append([str(g.path), g.mode, labels, ids])   # recorded first so a partial grant is still revoked
            _save(journal, state)
            _touched, failed = see_acl.grant_tree(g.path, sid.value, g.mode)   # never follows junctions/symlinks
            if failed:
                raise BrokerError("could not grant %d object(s) under %s (first: %s)" % (len(failed), g.path, failed[0]))
        for src, rel in policy.home_files.items():          # credentials etc.: ONLY these files enter the private home
            dest = _destination(home, rel)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dest)
        for rel, text in policy.home_text.items():
            dest = _destination(home, rel)
            dest.parent.mkdir(parents=True, exist_ok=True)
            text = text.replace("{WS_JSON}", cwd.replace(os.sep, os.sep * 2)).replace("{WS_FWD}", cwd.replace(os.sep, "/"))
            dest.write_text(text, encoding="utf-8")
        sysdir = os.environ["SystemRoot"] + "\\System32"
        for tname, tsrc in policy.tools.items():
            shutil.copy2(tsrc, tools_dir / tname)
        extra_path = [vp(tools_dir)] if policy.tools else []
        env = {"SystemRoot": os.environ["SystemRoot"], "windir": os.environ["windir"], "SystemDrive": os.environ["SystemDrive"],
               "PATH": ";".join([sysdir] + extra_path + [str(g.path) for g in grants[1:] if g.mode == "read"]), "COMSPEC": sysdir + "\\cmd.exe",
               "TEMP": vp(tmp), "TMP": vp(tmp), "HOME": vp(home), "USERPROFILE": vp(home), "APPDATA": vp(home),
               "LOCALAPPDATA": vp(home), "ProgramData": os.environ.get("ProgramData", "")}
        env.update({k: str(v).replace("{HOME}", vp(home)) for k, v in policy.env.items()})
        # ---- process attributes: AppContainer security capabilities + an explicit inheritable-handle list
        caps_ptr, ncaps, capsa = None, 0, None
        if policy.network == "internet":
            inet = ctypes.c_void_p()
            adv.ConvertStringSidToSidW("S-1-15-3-1", ctypes.byref(inet))      # internetClient
            capsa = (SID_AND_ATTRIBUTES * 1)(SID_AND_ATTRIBUTES(inet, 4))
            caps_ptr, ncaps = ctypes.cast(capsa, ctypes.c_void_p), 1
        sec = SECURITY_CAPABILITIES(sid, caps_ptr, ncaps, 0)
        for target, write in (("NUL", False), (io / "stdout.txt", True), (io / "stderr.txt", True)):
            handles.append(_open_inheritable(target, write))
        h_in, h_out, h_err = handles
        # ---- Job Object: tree containment + limits (NOT a security boundary by itself). The process is created INSIDE it,
        # so there is no moment at which a killed broker would leave a suspended process behind.
        job = k32.CreateJobObjectW(None, None)
        ext = _EXT()
        ext.Basic.LimitFlags = 0x2000 | 0x8 | 0x100 | 0x200  # KILL_ON_JOB_CLOSE | ACTIVE_PROCESS | PROCESS_ and JOB_MEMORY
        ext.Basic.ActiveProcessLimit = policy.max_processes
        ext.ProcessMemoryLimit = ext.JobMemoryLimit = policy.memory_mb * 1024 * 1024
        ui = wintypes.DWORD(0xFF)                              # no desktop/clipboard/global-atom/handle/sysparam abuse
        if not (job and k32.SetInformationJobObject(job, 9, ctypes.byref(ext), ctypes.sizeof(ext))
                and k32.SetInformationJobObject(job, 4, ctypes.byref(ui), ctypes.sizeof(ui))):
            raise BrokerError("Job Object setup failed %d" % ctypes.get_last_error())
        size = ctypes.c_size_t()
        k32.InitializeProcThreadAttributeList(None, 3, 0, ctypes.byref(size))
        attrs = ctypes.create_string_buffer(size.value)
        if not k32.InitializeProcThreadAttributeList(attrs, 3, 0, ctypes.byref(size)):
            raise BrokerError("InitializeProcThreadAttributeList failed")
        if not k32.UpdateProcThreadAttribute(attrs, 0, ATTR_SECURITY_CAPABILITIES, ctypes.byref(sec), ctypes.sizeof(sec), None, None):
            raise BrokerError("UpdateProcThreadAttribute(capabilities) failed %d" % ctypes.get_last_error())
        hl = (wintypes.HANDLE * 3)(h_in, h_out, h_err)
        if not k32.UpdateProcThreadAttribute(attrs, 0, ATTR_HANDLE_LIST, ctypes.byref(hl), ctypes.sizeof(hl), None, None):
            raise BrokerError("UpdateProcThreadAttribute(handle list) failed %d" % ctypes.get_last_error())
        jobs = (wintypes.HANDLE * 1)(job)
        if not k32.UpdateProcThreadAttribute(attrs, 0, ATTR_JOB_LIST, ctypes.byref(jobs), ctypes.sizeof(jobs), None, None):
            raise BrokerError("UpdateProcThreadAttribute(job) failed %d" % ctypes.get_last_error())
        si = STARTUPINFOEXW()
        si.StartupInfo.cb = ctypes.sizeof(STARTUPINFOEXW)
        si.StartupInfo.dwFlags = STARTF_USESTDHANDLES
        si.StartupInfo.hStdInput, si.StartupInfo.hStdOutput, si.StartupInfo.hStdError = h_in, h_out, h_err
        si.lpAttributeList = ctypes.cast(attrs, ctypes.c_void_p)
        pi = PROCESS_INFORMATION()
        sub = lambda t: str(t).replace("{TOOLS}", vp(tools_dir)).replace("{WS}", cwd)
        cmdline = sub(argv) if isinstance(argv, str) else subprocess.list2cmdline([sub(a) for a in argv])
        ok = k32.CreateProcessW(None, ctypes.create_unicode_buffer(cmdline), None, None, True,
                                EXTENDED_STARTUPINFO_PRESENT | CREATE_SUSPENDED | CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT,
                                _env_block(env), cwd, ctypes.byref(si), ctypes.byref(pi))
        if not ok:
            raise BrokerError("CreateProcessW failed: %d" % ctypes.get_last_error())
        k32.ResumeThread(pi.hThread)
        deadline = time.monotonic() + policy.timeout
        while k32.WaitForSingleObject(pi.hProcess, 200) == 0x102:          # short slices so Ctrl-C is honoured
            written = [private / "io" / n for n in ("stdout.txt", "stderr.txt")]
            res["output_exceeded"] = any(os.path.getsize(p) > OUTPUT_LIMIT * 4 for p in written)
            if res["output_exceeded"] or time.monotonic() >= deadline:
                res["timed_out"] = not res["output_exceeded"]
                k32.TerminateJobObject(job, 124)
                k32.WaitForSingleObject(pi.hProcess, 5000)
                break
        code = wintypes.DWORD()
        k32.GetExitCodeProcess(pi.hProcess, ctypes.byref(code))
        res["exit_code"] = code.value
        acct = _ACCT()
        k32.QueryInformationJobObject(job, 1, ctypes.byref(acct), ctypes.sizeof(acct), None)
        if acct.ActiveProcesses:                                # grandchildren outliving the main process
            res["orphans_terminated"] = acct.ActiveProcesses
            k32.TerminateJobObject(job, 125)
    finally:
        if pi.hProcess:
            k32.TerminateProcess(pi.hProcess, 126)              # no-op after a normal exit; kills a never-resumed child
        if job:
            k32.TerminateJobObject(job, 126)
            k32.CloseHandle(job)
        if pi.hProcess:
            k32.WaitForSingleObject(pi.hProcess, 5000)
            k32.CloseHandle(pi.hProcess)
            k32.CloseHandle(pi.hThread)
        for h in handles:
            k32.CloseHandle(h)
        for which in ("stdout", "stderr"):
            try:
                with open(Path(state["private"] or "") / "io" / (which + ".txt"), "rb") as f:
                    text = f.read(OUTPUT_LIMIT).decode("utf-8", "replace").replace("\r\n", "\n")
            except OSError:
                text = ""
            out, err = (text, err) if which == "stdout" else (out, text)
        errors = _cleanup(state)
        if not errors:
            journal.unlink(missing_ok=True)                     # otherwise the watchdog or the next run retries
        else:
            state["retry"] = True
            _save(journal, state)
    private_gone = not state["private"] or not os.path.exists(state["private"])
    return Result(res["exit_code"], out, err, round(time.time() - t0, 2), res["timed_out"], res["orphans_terminated"],
                  not any(e.startswith(("revoke", "quarantine")) for e in errors), "delete AppContainer profile failed" not in errors,
                  private_gone, sid_s, errors, state.get("quarantined", []), res["output_exceeded"])


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "watch":
        _watch(int(sys.argv[2]), sys.argv[3])
    elif sys.argv[1:] == ["reap"]:
        reap_stale()
