"""PreToolUse guard: blocks the project's known-destructive commands (exit 2 = block)."""
import json, os, re, subprocess, sys

d = json.load(sys.stdin)
ti = d.get("tool_input", {})
cmd = ti.get("command", "")
tool = d.get("tool_name", "")

def block(why):
    print(f"BLOCKED by .claude/hooks/guard.py: {why}", file=sys.stderr)
    sys.exit(2)

if tool in ("Bash", "PowerShell"):
    if "--stage clean" in cmd:
        block("`--stage clean` clobbers the deployed v5 model. Never time/probe through the driver.")
    if re.search(r"\bgit\s+push\b", cmd):
        block("project is local-only; push only when the user explicitly says so (they can run `! git push`).")
    if tool == "PowerShell" and re.search(r"(Set|Add)-Content\b[^|;]*\.md\b", cmd, re.I):
        block("Set-Content/Add-Content mojibakes repo Markdown. Use the Write/Edit tools.")
    if ti.get("run_in_background") and re.search(r"(?<!&)&(?!&)", cmd) and re.search(r"calib|adv", cmd):
        block("never pair `&` with run_in_background on calib/adv: it silently kills the EXIT trap that restores the deployed h5.")
    if re.search(r"\bgit\s+commit\b", cmd):
        url = os.environ.get("ZT_ALERT_WEBHOOK_URL", "")
        topic = url.rstrip("/").rsplit("/", 1)[-1] if url else ""
        if topic and len(topic) > 6:
            diff = subprocess.run(["git", "diff", "--cached"], capture_output=True, text=True, errors="ignore").stdout
            if topic in diff or topic in cmd:
                block("the ntfy topic (a secret) is in the staged diff / message.")

if tool in ("Edit", "Write"):
    p = ti.get("file_path", "").replace("\\", "/")
    if re.search(r"/models/.*\.(h5|tflite)$", p):
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "ask",
              "permissionDecisionReason": "Deployed model artefact: md5s are the evidence nothing moved."}}))
sys.exit(0)
