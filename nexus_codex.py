"""The supervisor model: the official Codex command line, signed in with ChatGPT.

Every call forces the OpenAI provider, ignores the user's Codex configuration (which may point at a
third-party gateway), carries no API key, and runs read-only in an empty folder with its shell, plugin and
web tools switched off. What the model is meant to see is what NEXUS puts in the prompt.
"""
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from supervisor_evidence import redact, scrubbed_env

# A read-only sandbox blocks writing, not reading, so the tools that could look around are switched off too.
FORCED = ["--ignore-user-config", "-c", 'model_provider="openai"', "-c", 'web_search="disabled"',
          "-c", "tools.view_image=false"]
for _feature in ("shell_tool", "unified_exec", "apps", "plugins", "remote_plugin"):
    FORCED += ["--disable", _feature]


def find_codex():
    """The native program inside the npm package; the .cmd shim cannot be run without a shell."""
    npm = shutil.which("npm")
    if npm:
        root = subprocess.run([npm, "root", "-g"], capture_output=True, text=True, timeout=60).stdout.strip()
        name = "codex.exe" if os.name == "nt" else "codex"
        found = sorted(Path(root).glob("@openai/codex/node_modules/@openai/codex-*/vendor/*/bin/" + name))
        if found:
            return str(found[0])
    direct = shutil.which("codex")
    if direct and not direct.lower().endswith((".cmd", ".bat", ".ps1")):
        return direct
    raise RuntimeError("Codex CLI not found. Install it and sign in with ChatGPT (codex login).")


def _environment():
    return {k: v for k, v in scrubbed_env().items() if not k.upper().startswith(("OPENAI_", "CODEX_API"))}


def _reason(events):
    for line in reversed(events.splitlines()):
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") in ("error", "turn.failed"):
            detail = event.get("error") or event
            return redact(str(detail.get("message") or detail))[:300]
    return "no reason reported"


class CodexSupervisor:
    name = "codex"

    def __init__(self, binary=None, timeout=600, run=subprocess.run):
        self.binary = binary
        self.timeout = timeout
        self.run = run

    def _call(self, argv, **options):
        try:
            return self.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                            env=_environment(), shell=False, **options)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("Codex timed out after %s seconds" % exc.timeout) from exc

    def check_sign_in(self):
        self.binary = self.binary or find_codex()
        status = self._call([self.binary, "login", "status"], timeout=60, stdin=subprocess.DEVNULL)
        if status.returncode or "chatgpt" not in (status.stdout + status.stderr).lower():
            raise RuntimeError("Codex is not signed in with ChatGPT, so nothing was sent. Run: codex login")

    def ask(self, prompt, schema):
        self.check_sign_in()
        with tempfile.TemporaryDirectory(prefix="nexus-codex-", ignore_cleanup_errors=True) as folder:
            work = Path(folder) / "empty"
            work.mkdir()
            shape, answer = Path(folder) / "schema.json", Path(folder) / "answer.json"
            shape.write_text(json.dumps(schema), encoding="utf-8")
            done = self._call([self.binary, "exec", *FORCED, "--json", "--ephemeral", "--sandbox", "read-only",
                               "--skip-git-repo-check", "--output-schema", str(shape),
                               "--output-last-message", str(answer), "-C", str(work), "-"],
                              input=redact(prompt), timeout=self.timeout)
            if done.returncode or not answer.is_file():
                raise RuntimeError("Codex failed (exit %s): %s" % (done.returncode, _reason(done.stdout)))
            try:
                parsed = json.loads(answer.read_text(encoding="utf-8"))
            except ValueError as exc:
                raise RuntimeError("Codex did not answer in the requested format") from exc
        if not isinstance(parsed, dict) or not set(schema.get("required", ())) <= set(parsed):
            raise RuntimeError("Codex did not answer in the requested format")
        return parsed
