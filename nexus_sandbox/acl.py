"""In-process ACL grant/revoke for the secure-execution broker that NEVER follows reparse points.

`icacls /T` was found (by the junction-escape test) to follow a junction inside the workspace and grant the container
access to the junction's TARGET. This module walks with an explicit reparse-point check and applies/removes ACEs per object with
SetEntriesInAclW/SetNamedSecurityInfoW, so a junction or symbolic link is skipped, never traversed and never modified.
"""
import ctypes
import os
import stat
from ctypes import wintypes
from pathlib import Path

adv = ctypes.WinDLL("advapi32", use_last_error=True)
k32 = ctypes.WinDLL("kernel32", use_last_error=True)


class TRUSTEE_W(ctypes.Structure):
    _fields_ = [("pMultipleTrustee", ctypes.c_void_p), ("MultipleTrusteeOperation", ctypes.c_int), ("TrusteeForm", ctypes.c_int),
                ("TrusteeType", ctypes.c_int), ("ptstrName", ctypes.c_void_p)]


class EXPLICIT_ACCESS_W(ctypes.Structure):
    _fields_ = [("grfAccessPermissions", wintypes.DWORD), ("grfAccessMode", ctypes.c_int), ("grfInheritance", wintypes.DWORD),
                ("Trustee", TRUSTEE_W)]


adv.GetNamedSecurityInfoW.argtypes = [wintypes.LPWSTR, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p,
                                      ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
adv.SetEntriesInAclW.argtypes = [wintypes.ULONG, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
adv.SetNamedSecurityInfoW.argtypes = [wintypes.LPWSTR, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p,
                                      ctypes.c_void_p, ctypes.c_void_p]
adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
adv.GetSecurityDescriptorSacl.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.BOOL), ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.BOOL)]
k32.LocalFree.argtypes = [ctypes.c_void_p]

SE_FILE_OBJECT, DACL_INFO, LABEL_INFO = 1, 4, 0x10
GRANT_ACCESS, REVOKE_ACCESS = 1, 4
TRUSTEE_IS_SID, TRUSTEE_IS_UNKNOWN = 0, 0
OBJECT_INHERIT, CONTAINER_INHERIT = 1, 2
READ_MASK = 0x1200A9        # FILE_GENERIC_READ | FILE_GENERIC_EXECUTE
MODIFY_MASK = 0x1301BF      # same rights as icacls "M"
UNPROTECTED_DACL = 0x20000000
HOST_CONFIG = (".git", ".claude", ".codex", ".vscode")      # read and EXECUTED by host tools later
adv.InitializeAcl.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD]


def is_reparse(path):
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)


def long_path(path):
    """Extended-length form (\\\\?\\C:\\...): tools create paths beyond MAX_PATH, which would otherwise be skipped silently."""
    s = os.path.abspath(str(path))
    return s if s.startswith("\\\\?\\") else "\\\\?\\" + s


def walk(root, errors=None):
    """Yield (path, is_dir) for root and everything below it, never entering or yielding reparse points."""
    root = Path(long_path(root))
    if is_reparse(root):
        return
    yield root, True
    stack = [root]
    while stack:
        d = stack.pop()
        try:
            entries = list(os.scandir(d))
        except OSError:
            if errors is None:
                raise                          # never report success over a directory that could not be read
            errors.append(d)
            continue
        for e in entries:
            p = Path(e.path)
            if is_reparse(p):
                continue                      # junction / symlink: skipped entirely
            if e.is_dir(follow_symlinks=False):
                yield p, True
                stack.append(p)
            else:
                yield p, False


def _apply_access(path, sid, mode, mask, inherit):
    ea = EXPLICIT_ACCESS_W()
    ea.grfAccessPermissions = mask
    ea.grfAccessMode = mode
    ea.grfInheritance = inherit
    ea.Trustee.TrusteeForm = TRUSTEE_IS_SID
    ea.Trustee.TrusteeType = TRUSTEE_IS_UNKNOWN
    ea.Trustee.ptstrName = sid
    old, sd, new = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    if adv.GetNamedSecurityInfoW(str(path), SE_FILE_OBJECT, DACL_INFO, None, None, ctypes.byref(old), None, ctypes.byref(sd)):
        return False
    try:
        if adv.SetEntriesInAclW(1, ctypes.byref(ea), old, ctypes.byref(new)):
            return False
        try:
            return adv.SetNamedSecurityInfoW(str(path), SE_FILE_OBJECT, DACL_INFO, None, None, new, None) == 0
        finally:
            k32.LocalFree(new)
    finally:
        k32.LocalFree(sd)


def _set_label(path, sddl):
    psd = ctypes.c_void_p()
    if not adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(psd), None):
        return False
    try:
        present, defaulted, sacl = wintypes.BOOL(), wintypes.BOOL(), ctypes.c_void_p()
        adv.GetSecurityDescriptorSacl(psd, ctypes.byref(present), ctypes.byref(sacl), ctypes.byref(defaulted))
        return adv.SetNamedSecurityInfoW(str(path), SE_FILE_OBJECT, LABEL_INFO, None, None, None, sacl) == 0
    finally:
        k32.LocalFree(psd)


adv.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
                                                                    ctypes.POINTER(wintypes.LPWSTR), ctypes.c_void_p]


def get_label(path):
    """The object's own integrity label as SDDL, or "" when it has none (inherited labels count as none)."""
    sacl, sd, text = ctypes.c_void_p(), ctypes.c_void_p(), wintypes.LPWSTR()
    if adv.GetNamedSecurityInfoW(str(path), SE_FILE_OBJECT, LABEL_INFO, None, None, None, ctypes.byref(sacl), ctypes.byref(sd)):
        raise OSError("cannot read the integrity label of %s" % path)
    try:
        if not adv.ConvertSecurityDescriptorToStringSecurityDescriptorW(sd, 1, LABEL_INFO, ctypes.byref(text), None):
            raise OSError("cannot convert the integrity label of %s" % path)
        sddl = text.value or ""
        k32.LocalFree(ctypes.cast(text, ctypes.c_void_p))
    finally:
        k32.LocalFree(sd)
    ace = sddl[sddl.find("("):] if "(ML;" in sddl else ""
    return "" if not ace or "ID;" in ace.split(";")[1] + ";" else "S:" + ace


def _file_id(path):
    try:
        return os.lstat(path).st_ino or None
    except OSError:
        return None


def _has_null_dacl(path):
    dacl, sd = ctypes.c_void_p(), ctypes.c_void_p()
    if adv.GetNamedSecurityInfoW(str(path), SE_FILE_OBJECT, DACL_INFO, None, None, ctypes.byref(dacl), None, ctypes.byref(sd)):
        raise OSError("cannot read the permissions of %s" % path)
    k32.LocalFree(sd)
    return not dacl.value


def snapshot(root):
    """({path: original explicit label}, [file ids]) for every object under root, taken BEFORE anything is changed.
    Refuses hard links (an ACE or a write on one reaches the same file outside the granted folder) and objects with a
    NULL DACL (adding an entry to one would replace "everyone" with only that entry)."""
    labels, ids = {}, []
    for p, is_dir in walk(root):
        if not is_dir and os.lstat(p).st_nlink > 1:
            raise OSError("hard-linked file cannot be granted safely: %s" % p)
        if _has_null_dacl(p):
            raise OSError("object without any access list cannot be granted safely: %s" % p)
        labels[str(p)] = get_label(p)
        ids.append(_file_id(p))
        if is_dir:                                  # the owner's own junctions, so they are never taken for new ones
            with os.scandir(p) as entries:
                labels.update({str(Path(e.path)): "" for e in entries if is_reparse(e.path)})
    return labels, ids


def snapshot_labels(root):
    return snapshot(root)[0]


def grant_tree(root, sid, mode):
    """Grant the container SID read ("read") or modify ("modify", plus a Low integrity label) on root and its existing contents.
    Returns the list of paths touched (reparse points are never touched)."""
    mask = READ_MASK if mode == "read" else MODIFY_MASK
    touched, failed = [], []
    for p, is_dir in walk(root):
        ok = _apply_access(p, sid, GRANT_ACCESS, mask, (OBJECT_INHERIT | CONTAINER_INHERIT) if is_dir else 0)
        if ok and mode == "modify":
            ok = _set_label(p, "S:(ML;OICI;NW;;;LW)" if is_dir else "S:(ML;;NW;;;LW)")
        (touched if ok else failed).append(p)
    return touched, failed


def inherit_only(path):
    """Drop whatever permissions the creator chose: the object inherits from its folder again."""
    acl = ctypes.create_string_buffer(8)
    if not adv.InitializeAcl(acl, 8, 2):
        return False
    return adv.SetNamedSecurityInfoW(str(path), SE_FILE_OBJECT, DACL_INFO | UNPROTECTED_DACL, None, None,
                                     ctypes.cast(acl, ctypes.c_void_p), None) == 0


def is_git_layout(folder):
    """git treats a folder holding HEAD plus commondir, or HEAD plus objects/ and refs/, as a repository of its own."""
    has = lambda name: os.path.lexists(os.path.join(str(folder), name))
    return has("HEAD") and (has("commondir") or (has("objects") and has("refs")))


def revoke_tree(root, sid, labels, ids=None, planted=None):
    """Remove every ACE for the SID on root's non-reparse contents; returns the objects that could not be restored.
    When *labels* is given (writable grant), restore each object's original label; objects that had none end up with none.
    When *ids* is given, objects that did not exist before the run also lose any permissions their creator chose.
    When *planted* is a list, host-executed configuration that appeared during the run is appended to it (not touched
    here: the caller moves it aside)."""
    failed = []
    known = None if ids is None else set(ids)

    def restore(p):
        ok = _apply_access(p, sid, REVOKE_ACCESS, 0, 0)
        if labels is not None:
            ok = _set_label(p, labels.get(str(p)) or "S:") and ok
        if not ok:
            failed.append(p)

    root = Path(long_path(root))
    if is_reparse(root):
        return failed
    restore(root)
    stack = [root]
    while stack:
        d = stack.pop()
        try:
            entries = list(os.scandir(d))
        except OSError:
            failed.append(d)
            continue
        for e in entries:
            p = Path(e.path)
            link = is_reparse(p)
            if not link and known is not None and _file_id(p) not in known and not inherit_only(p):
                failed.append(p)                    # done first: it may be what stops us listing or restoring it
            if planted is not None:
                name = p.name.rstrip(". ").lower()
                # a writable grant never starts with a repository layout, so any HEAD that completes one is new
                if (name in HOST_CONFIG and str(p) not in (labels or {})) or (name == "head" and is_git_layout(d)):
                    planted.append(p)
            if link:
                continue
            restore(p)
            if e.is_dir(follow_symlinks=False):
                stack.append(p)
    return failed
