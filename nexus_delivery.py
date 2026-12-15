"""Owner-controlled delivery of an accepted mission into the original repository.

Three separate steps, each needing its own authorization: preview (changes nothing), commit (on the mission's
own branch) and merge (into a branch the owner picks). Nothing is ever pushed. The token returned by a preview
binds an authorization to exactly what was shown; anything that moved in between invalidates it.
"""
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import nexus_failures as failures
import supervisor_evidence as evidence
from nexus_evidence_view import accept_blockers
from supervisor_core import inspect, timestamp
from nexus_sandbox import mission as sandbox
from supervisor_engine import changed_since, check_report, latest_report, sandboxed, tree_base_for

DIFF_CHARS = 6000
IN_PROGRESS = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply")


def _git(root, *args, check=True, literal=True, data=None, errors=False):
    # Repository hooks never run for any delivery step, including the read-only preview, and replacement
    # refs are ignored so that what is checked is what is really there.
    options = ["--no-replace-objects", "-c", "core.fsmonitor=false", "-c", "core.quotepath=false",
               "-c", "core.hooksPath=/dev/null"] + (["--literal-pathspecs"] if literal else [])
    source = {"stdin": subprocess.DEVNULL} if data is None else {"input": data}
    done = subprocess.run(["git", "-C", str(root), *options, *args],
                          capture_output=True, timeout=120, env=evidence.scrubbed_env(), **source)
    out, err = (s.decode("utf-8", errors="replace") for s in (done.stdout, done.stderr))
    if check and done.returncode:
        raise ValueError("git %s failed: %s" % (args[0], evidence.redact(err.strip() or out.strip())[:300]))
    return (done.returncode, out + err if errors else out) if not check else out.strip("\n")


def _token(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode("utf-8")).hexdigest()[:32]


def _events(store, ident, kind):
    return [json.loads(e["message"]) for e in store.events(ident) if e["kind"] == kind]


def _context(store, ident, projects, reports, tree_base):
    """Everything delivery relies on, re-verified on every call."""
    task = store.task(ident)
    if task["state"] != "accepted":
        raise ValueError("Only an accepted mission can be delivered")
    project = projects.get(task["project"])
    if project is None:
        raise ValueError("Project is not registered")
    repo = Path(project["path"]).resolve()
    tree, base = Path(task["worktree"] or "").resolve(), tree_base_for(store, ident, tree_base).resolve()
    if base not in tree.parents or not tree.is_dir():
        raise ValueError("The task worktree is missing or outside the NEXUS-managed area")
    if sandboxed(store, ident) and sandbox.planted_repository(tree):
        raise ValueError("The mission worktree holds a repository of its own (%s). Git was not run on it."
                         % sandbox.planted_repository(tree))
    if sandboxed(store, ident) and sandbox.git_programs(tree):
        raise ValueError("Git settings for the mission worktree are not safe to use: "
                         + " ".join(sandbox.git_programs(tree)))

    def common(root):
        return (root / _git(root, "rev-parse", "--git-common-dir")).resolve()

    if common(tree) != common(repo):
        raise ValueError("Repository identity check failed: the worktree does not belong to the registered project")
    branch = task["branch"] or ""
    if not branch.startswith("claude-bridge/") or _git(tree, "rev-parse", "--abbrev-ref", "HEAD") != branch:
        raise ValueError("Repository identity check failed: the worktree is not on the mission branch")
    folder = Path(reports) / str(ident)
    report_path = latest_report(ident, task["round_number"], reports)
    baseline_file = folder / "baseline-inventory.json"
    if report_path is None or not baseline_file.is_file():
        raise ValueError("The verified evidence for this mission is missing")
    check_report(store, ident, report_path)
    report = json.loads(report_path.read_text(encoding="utf-8"))
    baseline = json.loads(baseline_file.read_text(encoding="utf-8"))
    violations = evidence.guard_verify(tree, baseline.get("guard") or {})
    if violations:
        raise ValueError("Worktree integrity check failed: " + "; ".join(violations))
    blockers = accept_blockers(report)
    if blockers:
        raise ValueError("Cannot deliver: " + " ".join(blockers))
    # The branch may hold only what NEXUS itself committed on top of where the mission started.
    start = baseline.get("base_commit") or _git(tree, "reflog", "show", "--format=%H",
                                                "refs/heads/" + branch).splitlines()[-1]
    ours = [record["commit"] for record in _events(store, ident, "delivery-commit")]
    above = _git(tree, "rev-list", start + "..HEAD").split()
    if _git(tree, "rev-parse", "HEAD") != (ours[-1] if ours else start) or sorted(above) != sorted(ours):
        raise ValueError("The mission branch has commits made outside NEXUS; they were never verified")
    changed = changed_since(report["evidence"], tree, baseline)
    if changed:
        raise ValueError("Files changed since verification (%s); they will not be delivered" % ", ".join(changed[:5]))
    return {"task": task, "project": project, "repo": repo, "tree": tree, "branch": branch,
            "contained": sandboxed(store, ident),
            "report": report, "report_path": report_path, "folder": folder, "start": start, "baseline": baseline}


def _verified_files(ctx):
    changes = ctx["report"]["evidence"]["evidence"]["changes"]
    rows = []
    for kind in ("added", "modified", "deleted"):
        for item in changes.get(kind, []):
            rows.append({"path": item["path"], "kind": kind,
                         "sha256": item.get("sha256") or item.get("after_sha256") or ""})
    for item in changes.get("renamed", []):
        before = ctx["baseline"].get("files", {}).get(item["from"], {})          # a rename is matched by hash
        rows.append({"path": item["to"], "kind": "renamed", "from": item["from"],
                     "sha256": before.get("sha256") or ""})
    return sorted(rows, key=lambda r: r["path"])


def _pending(ctx):
    """Verified files that still differ from the branch tip."""
    out = _git(ctx["tree"], "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")
    dirty = {entry[3:] for entry in out.split("\0") if len(entry) > 3}
    rows = []
    for row in _verified_files(ctx):
        path = row["path"]
        ignored = (row["kind"] == "added" and path not in dirty and
                   _git(ctx["tree"], "check-ignore", "-q", "--", path, check=False, literal=False)[0] == 0)
        if path not in dirty and row.get("from") not in dirty and not ignored:
            continue
        secret = any(evidence.SECRET_NAME.search(part) for part in Path(path).parts)
        diff = "Not shown: this file name suggests a secret. It cannot be committed from NEXUS."
        if ignored:
            diff = "Not committed: .gitignore excludes this file."
        elif not secret:
            diff = _git(ctx["tree"], "diff", "--no-ext-diff", "--no-textconv", "HEAD", "--", path)
            if not diff and row["kind"] in ("added", "renamed"):
                raw = (ctx["tree"] / path).read_bytes()[:DIFF_CHARS]
                diff = "(binary file)" if b"\0" in raw else "".join(
                    "+" + line + "\n" for line in raw.decode("utf-8", errors="replace").splitlines())
            diff = evidence.redact(diff)[:DIFF_CHARS]
        rows.append(dict(row, secret=secret, ignored=ignored, selectable=not (secret or ignored), diff=diff))
    return rows


def _targets(ctx):
    names = _git(ctx["repo"], "for-each-ref", "--format=%(refname:short)", "refs/heads").splitlines()
    return [n for n in names if not n.startswith("claude-bridge/")]


def _checkout_of(repo, branch):
    path = None
    for line in _git(repo, "worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree "):
            path = line[9:]
        elif line == "branch refs/heads/" + branch:
            return Path(path)
    return None


def _busy(repo, target, checkout):
    """An operation of the owner's that a merge here would disturb."""
    for line in _git(repo, "worktree", "list", "--porcelain").splitlines():
        if not line.startswith("worktree ") or not Path(line[9:]).is_dir():
            continue
        root = Path(line[9:])
        for name in IN_PROGRESS:
            state = root / _git(root, "rev-parse", "--git-path", name)
            if not state.exists():
                continue
            head = state / "head-name"
            if root == checkout or (head.is_file() and
                                    head.read_text(encoding="utf-8").strip() == "refs/heads/" + target):
                return "A Git operation (%s) is in progress in %s. Finish or abort it first." % (name, root)
    return ""


def _would_overwrite(repo, checkout, target_tip, tree):
    """Untracked or ignored files of the owner that the merge would replace."""
    added = _git(repo, "diff-tree", "-r", "--no-renames", "--name-only", "--diff-filter=A", target_tip, tree)
    tracked = set(_git(repo, "ls-tree", "-r", "--name-only", target_tip).splitlines())
    found = set()
    for path in added.splitlines():
        parts = path.split("/")
        for depth in range(1, len(parts)):
            parent = "/".join(parts[:depth])
            here = checkout / parent
            if os.path.lexists(here) and not here.is_dir() and parent not in tracked:
                found.add(parent)
        here = checkout / path
        if here.is_dir() and not here.is_symlink():         # a folder giving way to a file of the same name
            for root, folders, names in os.walk(here):
                for name in names + [d for d in folders if Path(root, d).is_symlink()]:
                    inside = Path(root, name).relative_to(checkout).as_posix()
                    if inside not in tracked:
                        found.add(inside)
        elif os.path.lexists(here):
            found.add(path)
    return sorted(found)


def _merge_plan(ctx, target, committed):
    if target not in _targets(ctx):
        raise ValueError("Choose an existing local branch as the merge target")
    repo = ctx["repo"]
    target_tip = _git(repo, "rev-parse", "refs/heads/" + target)
    tip = _git(repo, "rev-parse", "refs/heads/" + ctx["branch"])
    code, out = _git(repo, "merge-tree", "--write-tree", "--name-only", "--no-messages", target_tip, tip, check=False)
    if code not in (0, 1):
        raise ValueError("Conflict detection needs Git 2.38 or newer")
    lines = [line for line in out.splitlines() if line]
    tree = lines[0] if lines else ""
    conflicts = sorted(set(lines[1:])) if code else []
    checkout = _checkout_of(repo, target)
    dirty = _git(checkout, "status", "--porcelain").splitlines() if checkout else []
    ready = bool(committed) and tip == committed[-1]["commit"]
    already = ready and _git(repo, "merge-base", "--is-ancestor", tip, target_tip, check=False)[0] == 0
    based = _git(repo, "merge-base", "--is-ancestor", ctx["start"], target_tip, check=False)[0] == 0
    busy = _busy(repo, target, checkout)
    overwrite = _would_overwrite(repo, checkout, target_tip, tree) if checkout and not conflicts else []
    problem = (
        "These changes are already in %s." % target if already else
        busy if busy else
        "The mission started from commits that are not on %s; merging would bring them in unreviewed. Merge "
        "that history into %s yourself first, or choose the branch the mission started from." % (target, target)
        if not based else
        "Merge conflicts in: %s. Nothing was changed." % ", ".join(conflicts[:10]) if conflicts else
        "%s has uncommitted changes. Commit or stash them first; nothing was changed." % checkout if dirty else
        "The merge would overwrite untracked or ignored files: %s" % ", ".join(overwrite[:10]) if overwrite else
        "The mission branch does not match the commit NEXUS made." if not ready else "")
    return {"target": target, "target_commit": target_tip, "branch_commit": tip, "tree": tree,
            "conflicts": conflicts, "checked_out": str(checkout or ""), "dirty": dirty[:30], "ready": ready,
            "already": bool(already), "problem": problem,
            "token": _token("merge", ctx["task"]["id"], target, target_tip, tip)}


def preview(store, ident, projects, reports, tree_base, target=None):
    ctx = _context(store, ident, projects, reports, tree_base)
    files = _pending(ctx)
    committed = _events(store, ident, "delivery-commit")
    merged = _events(store, ident, "delivery-merge")
    head = _git(ctx["tree"], "rev-parse", "HEAD")
    _, current = _git(ctx["repo"], "symbolic-ref", "--short", "-q", "HEAD", check=False)
    result = {"task_id": ident, "repository": str(ctx["repo"]), "worktree": str(ctx["tree"]),
              "branch": ctx["branch"], "branch_commit": head, "current_branch": current.strip(),
              "target_branches": _targets(ctx), "files": files,
              "committed": committed[-1] if committed else None, "merged": merged[-1] if merged else None,
              "report": ctx["report_path"].name,
              "commit_token": _token("commit", ident, head, [(f["path"], f["kind"], f["sha256"]) for f in files])}
    if target:
        result["merge"] = _merge_plan(ctx, target, committed)
    return result


def _authorized(data):
    if data.get("authorize") is not True:
        raise ValueError("Explicit owner authorization is required")


def _committed_as_verified(tree, present, expected):
    """Each committed blob must be the content that was verified, not whatever was on disk at that instant."""
    for path in present:
        data = (tree / path).read_bytes()
        entry = _git(tree, "ls-tree", "HEAD", "--", path).split()
        if hashlib.sha256(data).hexdigest() != expected.get(path) or len(entry) < 3:
            return False
        converted = _git(tree, "hash-object", "--stdin", "--path=" + path, data=data)
        if entry[2] not in (converted, _git(tree, "hash-object", "--stdin", "--no-filters", data=data)):
            return False
    return True


def commit(store, ident, projects, reports, tree_base, data):
    _authorized(data)
    shown = preview(store, ident, projects, reports, tree_base)
    if data.get("token") != shown["commit_token"]:
        raise ValueError("The changes moved since the preview; open the preview again")
    message = str(data.get("message") or "").strip()
    if not 1 <= len(message) <= 2000:
        raise ValueError("Enter a commit message")
    files = {f["path"]: f for f in shown["files"]}
    chosen = data.get("files")
    if not isinstance(chosen, list) or not chosen or any(path not in files for path in chosen):
        raise ValueError("Select at least one of the previewed files")
    if any(files[path]["secret"] for path in chosen):
        raise ValueError("Files that look like secrets cannot be committed from NEXUS")
    if any(files[path]["ignored"] for path in chosen):
        raise ValueError("Files excluded by .gitignore cannot be committed from NEXUS")
    ctx = _context(store, ident, projects, reports, tree_base)
    tree = ctx["tree"]
    paths = sorted({p for path in chosen for p in (path, files[path].get("from")) if p})
    present = [p for p in paths if (tree / p).is_file() and not (tree / p).is_symlink()]
    gone = [p for p in paths if p not in present]
    if any(files[p]["kind"] != "deleted" for p in chosen if p in gone):
        raise ValueError("A selected file is no longer a regular file; open the preview again")
    _git(tree, "reset", "-q")                               # nothing staged by anyone else slips in
    if gone:
        _git(tree, "rm", "--cached", "-q", "--ignore-unmatch", "--", *gone)   # never walks a new directory
    if present:
        _git(tree, "add", "-f", "--", *present)          # exact files only; a tracked one may sit in an ignored folder
    before = _git(tree, "rev-parse", "HEAD")
    _git(tree, "commit", "-q", "--no-verify", "-m", message)
    made = set(_git(tree, "diff-tree", "-r", "--no-renames", "--no-commit-id", "--name-only", "HEAD").splitlines())
    expected = {p: files[p]["sha256"] for p in chosen}
    if not made or made - set(paths) or not _committed_as_verified(tree, present, expected):
        _git(tree, "reset", "-q", before)
        raise ValueError("The commit did not match the previewed files, so it was undone")
    record = {"commit": _git(tree, "rev-parse", "HEAD"), "files": paths,
              "left_out": sorted(set(files) - set(chosen)), "report": ctx["report_path"].name, "time": timestamp()}
    store.log(ident, "delivery-commit", json.dumps(record, ensure_ascii=False))
    return record


def merge(store, ident, projects, reports, tree_base, data):
    _authorized(data)
    ctx = _context(store, ident, projects, reports, tree_base)
    committed = _events(store, ident, "delivery-commit")
    if not committed:
        raise ValueError("Commit the accepted changes before merging")
    if _git(ctx["repo"], "rev-parse", "refs/heads/" + ctx["branch"]) != committed[-1]["commit"]:
        raise ValueError("The mission branch has commits made outside NEXUS; they were never verified")
    plan = _merge_plan(ctx, str(data.get("target") or ""), committed)
    if data.get("token") != plan["token"]:
        raise ValueError("The branches moved since the preview; open the preview again")
    if plan["problem"]:
        raise ValueError(plan["problem"])
    target, tip, before = plan["target"], plan["branch_commit"], plan["target_commit"]
    message = "Merge %s (NEXUS mission %d)" % (ctx["branch"], ident)
    checkout = plan["checked_out"]
    if checkout:
        if _git(checkout, "symbolic-ref", "HEAD") != "refs/heads/" + target:
            raise ValueError("The checkout changed branch; open the preview again")
        code, out = _git(checkout, "merge", "--no-ff", "--no-verify", "-m", message, tip, check=False, errors=True)
        if code:
            started = _git(checkout, "rev-parse", "-q", "--verify", "MERGE_HEAD", check=False)[1].strip()
            if started == tip:                              # only ever abort the merge started here
                _git(checkout, "merge", "--abort", check=False)
            raise ValueError("Git refused the merge; nothing was merged: " + evidence.redact(out)[:300])
        result = _git(ctx["repo"], "rev-parse", "refs/heads/" + target)
        if _git(ctx["repo"], "rev-list", "--parents", "-n", "1", result).split()[1:] != [before, tip]:
            now = _git(checkout, "symbolic-ref", "--short", "-q", "HEAD", check=False)[1].strip()
            problem = ("The merge did not land on %s: the checkout had moved to %s. Check %s before going on." %
                       (target, now or "a detached commit", now or checkout))
            store.log(ident, "delivery-problem", problem)
            raise ValueError(problem)
    else:
        result = _git(ctx["repo"], "commit-tree", plan["tree"], "-p", before, "-p", tip, "-m", message)
        _git(ctx["repo"], "update-ref", "refs/heads/" + target, result, before)
    record = {"target": target, "commit": result, "previous": before, "merged": tip, "time": timestamp()}
    # recorded first: a crash during verification must not leave an unrecorded merge
    store.log(ident, "delivery-merge", json.dumps(dict(record, verification="not-finished")))
    record.update(_verify_merged(ctx, result, tree_base))
    number = 1 + len(list(ctx["folder"].glob("delivery-*.json")))
    with open(ctx["folder"] / ("delivery-%d.json" % number), "x", encoding="utf-8") as handle:
        handle.write(json.dumps(record, indent=2, ensure_ascii=False))
    store.log(ident, "delivery-merge", json.dumps(
        {k: record[k] for k in ("target", "commit", "previous", "merged", "verification", "time")}))
    return record


def _verify_merged(ctx, commit_id, tree_base):
    """Run the project's tests on exactly the merged commit, in a throw-away worktree."""
    commands = ctx["project"].get("tests") or []
    if not commands:
        return {"verification": "not-configured", "tests": []}
    scratch = Path(tree_base) / ("verify-%d-%s" % (ctx["task"]["id"], commit_id[:12]))
    try:
        _git(ctx["repo"], "worktree", "add", "-q", "--detach", str(scratch), commit_id)
        problems = sandbox.readiness(ctx["project"]) if ctx["contained"] else []
        if problems:
            return {"verification": "not-run", "tests": [], "error": " ".join(problems)[:600]}
        report = inspect(scratch, commands, runner=sandbox.run_test if ctx["contained"] else None)
        tests = [{"argv": t["argv"], "code": t["code"], "output": evidence.redact(t["output"])[-3000:],
                  "executor": t.get("executor", "owner-account")}
                 for t in report["tests"]]
        blocked = any(t.get("category") == failures.SANDBOX for t in report["tests"])
        return {"verification": "not-run" if blocked else report["tests_state"], "tests": tests}
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return {"verification": "not-run", "tests": [], "error": evidence.redact(str(exc))[:300]}
    finally:
        if scratch.is_dir():
            _git(ctx["repo"], "worktree", "remove", "--force", str(scratch), check=False)
            shutil.rmtree(scratch, ignore_errors=True)
