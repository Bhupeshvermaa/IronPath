#!/bin/bash
# PreToolUse: blocks git push, rm -rf, commands that call a real model, and edits to .env files.
# A net for common forms, not a wall: a script that runs these from inside is not seen.
# Overrides are the founder's, in the "env" block of .claude/settings.local.json (never in a command):
#   IRONPATH_ALLOW_PUSH, IRONPATH_ALLOW_RM_RF, IRONPATH_ALLOW_LIVE_LLM = "1". Remove it afterwards.
root="${CLAUDE_PROJECT_DIR:-$(cd "$(dirname "$0")/../.." && pwd)}"
IFS= read -r -d '' code <<'PY'
import json, os, re, shlex, sys

root = sys.argv[1]
LOCAL = "settings.local.json"
READERS = {"grep", "egrep", "rg", "cat", "head", "tail", "sed", "awk", "less", "wc", "ls", "diff", "echo", "printf", "find", "stat", "shasum", "jq", "git", "test", "["}
WRAPPERS = {"sudo", "env", "command", "time", "nohup", "exec", "builtin", "nice", "if", "then", "else", "elif", "do", "while", "until", "!", "{", "}"}
SHELLS = {"sh", "bash", "zsh", "dash"}

def allowed(flag):
    try:
        with open(os.path.join(root, ".claude", LOCAL), encoding="utf-8") as f:
            return json.load(f)["env"][flag] == "1"
    except (OSError, ValueError, KeyError, TypeError):
        return False

def deny(why, flag=None):
    if flag and allowed(flag):
        return
    if flag:
        why += f' Only the founder may allow it: set "{flag}": "1" under "env" in .claude/{LOCAL}, and remove it afterwards. Do not try another way.'
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "Blocked by guardrails.sh: " + why}}))
    sys.exit(0)

PUSH = ("git push is the founder's own step. Give them the command instead.", "IRONPATH_ALLOW_PUSH")
RMRF = ("rm -rf. Look at what is there first, then use rm -r on the exact path, or ask.", "IRONPATH_ALLOW_RM_RF")
LIVE = ("this sends requests to a real model.", "IRONPATH_ALLOW_LIVE_LLM")
OWN = f".claude/{LOCAL} holds the founder's overrides; only they edit it."

def without_heredocs(text):
    """The text of a heredoc is data (a commit message, a file), unless a shell runs it."""
    out, lines, i = [], text.split("\n"), 0
    while i < len(lines):
        line = lines[i]
        out.append(line)
        i += 1
        for m in re.finditer(r"(?<!<)<<-?\s*(['\"]?)([A-Za-z_]\w*)\1", line):
            run = re.search(r"(?:^|[\s;|&(/])(?:ba|z|da)?sh\b(?!\.)", line)
            while i < len(lines) and lines[i].strip() != m[2]:
                if run:
                    out.append(lines[i])
                i += 1
            i += 1
    return "\n".join(out)

def check(text, depth=0):
    if depth > 4:
        return
    text = re.sub(r"(?m)^\s*#.*$", "", without_heredocs(text).replace("\\\n", " "))
    if re.search(rf">\s*[\"']?[^\s;|&]*{re.escape(LOCAL)}", text):
        deny(OWN)
    try:
        lex = shlex.shlex(text, posix=True, punctuation_chars=";&|()\n")
        lex.whitespace, lex.commenters, lex.whitespace_split = " \t\r", "", True
        tokens = list(lex)
    except ValueError:      # quotes that don't close: read it roughly, and rather block
        if re.search(r"\bgit\b[^\n;|&]*\spush\b", text): deny(*PUSH)
        if re.search(r"\brm\s+-\w*(?:r\w*f|f\w*r)", text, re.I): deny(*RMRF)
        if re.search(r"--live\b|probe_models\.py|live_hold_test", text): deny(*LIVE)
        return
    words = []
    for t in tokens + [";"]:
        if t and not t.strip(";&|()\n"):
            simple(words, depth)
            words = []
        else:
            words.append(t)
    for t in tokens:        # $(...) and `...` inside quotes
        for inner in re.findall(r"\$\((.*)\)", t, re.S) + re.findall(r"`([^`]*)`", t):
            check(inner, depth + 1)

def simple(words, depth):
    while words and (words[0] in WRAPPERS or re.match(r"[A-Za-z_]\w*=", words[0]) or words[0].startswith("-")):
        words = words[1:]
    if not words:
        return
    name, args = os.path.basename(words[0]), words[1:]
    if name in ("xargs", "find", "timeout"):       # they run what follows
        for i, a in enumerate(args):
            if os.path.basename(a) in {"rm", "git", "python", "python3"} | SHELLS:
                simple(args[i:], depth)
                break
    if name == "eval":
        check(" ".join(args), depth + 1)
    if name in SHELLS:
        for i, a in enumerate(args):
            if re.fullmatch(r"-\w*c", a) and i + 1 < len(args):
                check(args[i + 1], depth + 1)
    if name == "git":
        rest = list(args)
        while rest and rest[0].startswith("-"):
            rest = rest[2 if rest[0] in ("-C", "-c", "--git-dir", "--work-tree", "--namespace") else 1:]
        if rest and rest[0] == "push":
            deny(*PUSH)
    if name == "rm":
        short = "".join(a[1:] for a in args if re.match(r"-[^-]", a))
        if ("r" in short.lower() or "--recursive" in args) and ("f" in short or "--force" in args):
            deny(*RMRF)
    in_place = name == "sed" and any(re.match(r"-\w*i|--in-place", a) for a in args)
    if any(LOCAL in a for a in args) and (name not in READERS or in_place):
        deny(OWN)
    if name in READERS or "pyflakes" in args or "py_compile" in args:
        return
    ran = {os.path.basename(w) for w in words}
    if any(re.match(r"--live(=|$)", a) for a in args) or ran & {"probe_models.py", "live_hold_test.sh"} or ("compare_models.py" in ran and "--gemini" in args):
        deny(*LIVE)

try:
    call = json.load(sys.stdin)
    tool, data = call["tool_name"], call["tool_input"]
    if tool == "Bash":
        check(data["command"])
    elif tool in ("Edit", "Write"):
        path = data["file_path"]
        for p in {path, os.path.realpath(path)}:
            base = os.path.basename(p).lower()
            if (base == ".env" or base.startswith(".env.")) and base != ".env.example":
                deny(".env files hold secrets; only the founder edits them. .env.example is fine.")
            if base == LOCAL and os.path.basename(os.path.dirname(p)) == ".claude":
                deny(OWN)
except SystemExit:
    raise
except Exception as e:
    print(f"guardrails.sh could not read this call ({type(e).__name__}), so it is blocked.", file=sys.stderr)
    sys.exit(2)
PY
exec python3 -c "$code" "$root"
