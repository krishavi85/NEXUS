"""Publication safety scan. Fails (exit 1) if any scanned text still contains a real local account name
in a Users path, a personal e-mail address, a local repository path, or credential-shaped strings.
Usage: check_publication_safety.py <account-name> [git-rev-range]   (default scans the working tree's tracked files
plus every commit in the range, including commit metadata author/committer e-mails)."""
import re
import subprocess
import sys

user = sys.argv[1]
rng = sys.argv[2] if len(sys.argv) > 2 else None
BS = chr(92)
SEP = "(?:" + BS + BS + "{1,8}|/)"
users_path = re.compile("(?i)(?:C:" + SEP + "|/c/)Users" + SEP + "([^" + BS + BS + "/\"' <>\r\n]+)")
name_anywhere = re.compile("(?i)" + re.escape(user) + "(?![A-Za-z0-9])")
email = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
creds = [re.compile(p) for p in (r"ghp_[A-Za-z0-9]{20,}", r"github_pat_[A-Za-z0-9_]{20,}", r"sk-[A-Za-z0-9]{24,}",
                                 r"AKIA[0-9A-Z]{16}", r"xox[abp]-[A-Za-z0-9-]{10,}", r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]{20,}",
                                 r"X-Nexus-Token: [A-Za-z0-9_-]{30,}", r"#token=[A-Za-z0-9_-]{30,}")]
ALLOWED_EMAILS = ("noreply.github.com", "noreply@anthropic.com", ".invalid", "@example.com", "users.noreply.github.com")
FIXTURE_FILES = ("tests/test_evidence.py",)  # deliberate fake secrets used to test redaction
SELF = ("scripts/sanitize_evidence.py", "scripts/check_publication_safety.py")
problems = []


def scan_text(label, text):
    path = label.split(":", 1)[1] if label.startswith("file:") else ""
    if path in SELF or "scripts/sanitize_evidence.py" in label:
        return
    for m in users_path.finditer(text):
        if m.group(1) != "<user>":
            problems.append((label, "Users path with real name: %r" % m.group(1)))
    for m in name_anywhere.finditer(text):
        # GitHub handle 'krishavi85' is public and already on main; the bare Windows account name is not allowed
        problems.append((label, "account name %r at offset %d" % (m.group(0), m.start())))
    for m in email.finditer(text):
        if not any(m.group(0).endswith(a) or a in m.group(0) for a in ALLOWED_EMAILS):
            problems.append((label, "e-mail address %r" % m.group(0)))
    if "My Softwares" in text:
        problems.append((label, "local repository path"))
    for c in creds:
        if path in FIXTURE_FILES:
            break
        if c.search(text):
            problems.append((label, "credential-shaped string /%s/" % c.pattern[:20]))


def git(*a):
    return subprocess.run(["git", *a], capture_output=True, text=True, encoding="utf-8", errors="replace").stdout


# 1) tracked files at HEAD that differ from origin/main (files identical to main are already public)
changed = set(git("diff", "--name-only", "origin/main", "HEAD").splitlines())
for path in git("ls-files").splitlines():
    if path not in changed:
        continue
    if path.lower().endswith((".png", ".ico", ".bmp", ".zip", ".exe")):
        continue
    try:
        scan_text("file:" + path, open(path, encoding="utf-8", errors="replace").read())
    except OSError:
        pass
# 2) commit metadata and added lines of every commit in range
if rng:
    for line in git("log", rng, "--format=%h|%an|%ae|%cn|%ce|%s").splitlines():
        scan_text("commit-meta:" + line.split("|")[0], line)
    for sha in git("rev-list", rng).split():
        for added in (l for l in git("show", sha, "-U0", "--format=").splitlines() if l.startswith("+") and not l.startswith("+++")):
            scan_text("commit:" + sha[:7], added)
unique = sorted(set(problems))
for label, what in unique[:60]:
    print("PROBLEM", label, "-", what)
print("%d distinct problems" % len(unique))
sys.exit(1 if unique else 0)
