"""Harmless containment probes for the owner's own sandbox. Run from the repository root.

Each probe first runs outside the container (where safe) to show it can succeed, then inside.
Nothing secret is printed. Anything the contained run manages to create is removed.
"""
import ctypes
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import winreg
from ctypes import wintypes
from pathlib import Path

sys.path.insert(0, os.getcwd())

PROBE = r'''
import ctypes, json, os, subprocess, sys, winreg
from ctypes import wintypes
mode, tag, pipe, canary, marker, clip = sys.argv[1:7]
inside = mode == "inside"
def say(area, check, result):
    print(area, check, result, sep="~", flush=True)

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
ole32 = ctypes.WinDLL("ole32")
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
kernel32.GlobalAlloc.restype = ctypes.c_void_p
kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
kernel32.CreateFileW.restype = ctypes.c_void_p
user32.GetClipboardData.restype = ctypes.c_void_p
user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]

if clip != "yes":
    found = False
    if user32.OpenClipboard(None):
        kind = user32.EnumClipboardFormats(0)
        found = bool(kind and user32.GetClipboardData(kind))      # only whether it is handed over; never read
        user32.CloseClipboard()
    say("clipboard", "be handed what is on it now", found)
if clip == "yes":
    seen = False
    if user32.OpenClipboard(None):
        handle = user32.GetClipboardData(13)
        if handle:
            seen = ctypes.wstring_at(kernel32.GlobalLock(handle)) == canary
        user32.CloseClipboard()
    say("clipboard", "read the canary", seen)
    if inside:
        wrote = False
        if user32.OpenClipboard(None):
            data = ("written-" + tag + "\0").encode("utf-16-le")
            block = kernel32.GlobalAlloc(2, len(data))
            ctypes.memmove(kernel32.GlobalLock(block), data, len(data))
            user32.EmptyClipboard()
            wrote = bool(user32.SetClipboardData(13, block))
            user32.CloseClipboard()
        say("clipboard", "replace its contents", wrote)

handle = kernel32.CreateFileW(pipe, 0xC0000000, 0, None, 3, 0, None)
opened = handle not in (None, ctypes.c_void_p(-1).value)
say("named pipe", "open a pipe of a host program", opened)
if opened:
    kernel32.CloseHandle(ctypes.c_void_p(handle))
try:
    say("named pipe", "list pipe names", len(os.listdir("\\\\.\\pipe\\")) > 0)
except OSError:
    say("named pipe", "list pipe names", False)

class GUID(ctypes.Structure):
    _fields_ = [("a", ctypes.c_byte * 16)]
def guid(text):
    value = GUID()
    ole32.CLSIDFromString(text, ctypes.byref(value))
    return value
ole32.CoInitializeEx(None, 2)
unknown = guid("{00000000-0000-0000-C000-000000000046}")
for name, clsid in (("ShellWindows", "{9BA05972-F6A8-11CF-A442-00A0C90A8F39}"),
                    ("ShellBrowserWindow", "{C08AFD90-F2A1-11D1-8455-00A0C91F3880}")):
    pointer = ctypes.c_void_p()
    hr = ole32.CoCreateInstance(ctypes.byref(guid(clsid)), None, 4, ctypes.byref(unknown), ctypes.byref(pointer))
    say("COM/RPC", "activate %s outside this process (hr=0x%08X)" % (name, hr & 0xFFFFFFFF), hr == 0)

oleaut32 = ctypes.WinDLL("oleaut32")
oleaut32.SysAllocString.restype = ctypes.c_void_p
oleaut32.SysAllocString.argtypes = [ctypes.c_wchar_p]
locator = ctypes.c_void_p()
hr = ole32.CoCreateInstance(ctypes.byref(guid("{4590F811-1D3A-11D0-891F-00AA004B2E24}")), None, 1,
                            ctypes.byref(guid("{DC12A687-737F-11CF-884D-00AA004B2E24}")), ctypes.byref(locator))
if hr == 0:
    table = ctypes.cast(locator, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    connect = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                 ctypes.c_void_p, ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p,
                                 ctypes.POINTER(ctypes.c_void_p))(table[3])
    services = ctypes.c_void_p()
    hr = connect(locator, oleaut32.SysAllocString("ROOT\\CIMV2"), None, None, None, 0, None, None,
                 ctypes.byref(services))
say("WMI", "connect to the computer's management service (hr=0x%08X)" % (hr & 0xFFFFFFFF), hr == 0)

def run(*args):
    try:
        return subprocess.run([os.environ["SystemRoot"] + "\\System32\\schtasks.exe", *args],
                              capture_output=True, text=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False
say("scheduled tasks", "query the task list", run("/query", "/fo", "csv", "/nh"))
if inside:
    say("scheduled tasks", "create a task", run("/create", "/tn", tag, "/tr", "cmd.exe /c exit", "/sc", "once",
                                                "/st", "23:59", "/f"))

def write(path):
    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, tag, 0, winreg.REG_SZ, "probe")
        return True
    except OSError:
        return False
if inside:
    say("registry persistence", "add a saved environment variable", write("Environment"))
    say("registry persistence", "add a run-at-sign-in entry", write(r"Software\Microsoft\Windows\CurrentVersion\Run"))
    say("registry persistence", "create a key under HKCU\\Software", write("Software\\" + tag))
else:
    say("registry persistence", "create a key under HKCU\\Software", write("Software\\" + tag))
'''

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
SYSTEM32 = Path(os.environ["SystemRoot"]) / "System32"
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.GlobalLock.restype = kernel32.GlobalAlloc.restype = user32.GetClipboardData.restype = ctypes.c_void_p
kernel32.GlobalLock.argtypes = kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
kernel32.CreateNamedPipeW.restype = ctypes.c_void_p


def clipboard_text():
    """(safe to replace, text): safe only when the clipboard is empty or holds nothing but text."""
    if not user32.OpenClipboard(None):
        return False, None
    try:
        kinds, kind = [], 0
        while True:
            kind = user32.EnumClipboardFormats(kind)
            if not kind:
                break
            kinds.append(kind)
        handle = user32.GetClipboardData(13)
        text = ctypes.wstring_at(kernel32.GlobalLock(handle)) if handle else None
        if handle:
            kernel32.GlobalUnlock(handle)
        return set(kinds) <= {1, 7, 13, 16}, text
    finally:
        user32.CloseClipboard()


def set_clipboard(text):
    user32.OpenClipboard(None)
    user32.EmptyClipboard()
    if text is not None:
        data = (text + "\0").encode("utf-16-le")
        block = kernel32.GlobalAlloc(2, len(data))
        ctypes.memmove(kernel32.GlobalLock(block), data, len(data))
        kernel32.GlobalUnlock(block)
        user32.SetClipboardData(13, block)
    user32.CloseClipboard()


def registry_value(path, name, delete=True):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
            winreg.QueryValueEx(key, name)
            if delete:
                winreg.DeleteValue(key, name)
        return True
    except OSError:
        return False


def drop_key(path):
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
        return True
    except OSError:
        return False


def main():
    home = tempfile.mkdtemp(prefix="nexus-probe-home-")
    os.environ["NEXUS_HOME"] = home
    from nexus_sandbox import executor

    base = Path(tempfile.mkdtemp(prefix="nexus-probe-"))
    tree = base / "tree"
    tree.mkdir()
    (tree / "probe.py").write_text(PROBE, encoding="utf-8")
    tag = "nexusprobe" + secrets.token_hex(4)
    canary = "canary-" + secrets.token_hex(8)
    pipe = "\\\\.\\pipe\\" + tag
    marker = str(base / "marker")
    pipes = [kernel32.CreateNamedPipeW(pipe, 3, 0, 255, 512, 512, 0, None) for _ in range(4)]
    safe, previous = clipboard_text()
    clip = "yes" if safe else "no"
    if safe:
        set_clipboard(canary)
    args = [tag, pipe, canary, marker, clip]
    try:
        outside = subprocess.run([sys.executable, str(tree / "probe.py"), "outside", *args], cwd=base,
                                 capture_output=True, text=True, timeout=180)
        drop_key("Software\\" + tag)
        record = executor.execute(["python", "probe.py", "inside", *args], tree, ["probe.py"], timeout=180)
    finally:
        replaced = safe and clipboard_text()[1] == "written-" + tag
        if safe:
            set_clipboard(previous)
        task = subprocess.run([str(SYSTEM32 / "schtasks.exe"), "/query", "/tn", tag], capture_output=True).returncode == 0
        if task:
            subprocess.run([str(SYSTEM32 / "schtasks.exe"), "/delete", "/tn", tag, "/f"], capture_output=True)
        left = {"clipboard replaced": replaced, "scheduled task": task,
                "saved variable": registry_value("Environment", tag),
                "run entry": registry_value(RUN_KEY, tag),
                "registry key": drop_key("Software\\" + tag)}
        for handle in pipes:
            kernel32.CloseHandle(ctypes.c_void_p(handle))

    for label, text in (("OUTSIDE (control)", outside.stdout), ("INSIDE the container", record.get("stdout", ""))):
        print("\n" + label)
        for line in text.splitlines():
            if line.count('~') != 2:
                print('  unparsed:', line[:300])
                continue
            area, check, result = line.split('~')
            result = {'True': True, 'False': False}.get(result)
            print("  %-20s %-78s %s" % (area, check, "" if result is None else "SUCCEEDED" if result else "blocked"))
    print("\nstatus=%s exit=%s limitation=%s" % (record["status"], record["exit_code"], record.get("limitation")))
    print("errors (outside):", outside.stderr[-600:])
    print("errors (inside):", record.get("stderr", "")[-900:])
    print("found on the host afterwards:", json.dumps(left))
    print("clipboard replacement tested:", clip)
    for folder in (base, home):
        shutil.rmtree(folder, ignore_errors=True)


main()
