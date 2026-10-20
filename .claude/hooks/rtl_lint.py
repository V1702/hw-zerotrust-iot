"""PostToolUse: verilator lint-only on an edited .sv/.v.
Uses host verilator if on PATH, else the ztiot-vlsi Docker image (Verilator 5.020). Silent if neither works."""
import json, os, shutil, subprocess, sys

IMAGE = "ztiot-vlsi:v9-r3"
p = json.load(sys.stdin).get("tool_input", {}).get("file_path", "")
if not p.endswith((".sv", ".v")):
    sys.exit(0)
root = os.environ.get("CLAUDE_PROJECT_DIR", os.getcwd())
rel = os.path.relpath(p, root).replace("\\", "/")
if rel.startswith(".."):
    sys.exit(0)
args = ["--lint-only", "-Wno-MULTITOP", "-Wno-DECLFILENAME", "-Ivlsi/rtl", "-I" + os.path.dirname(rel), rel]
if shutil.which("verilator"):
    cmd = ["verilator"] + args
elif shutil.which("docker"):
    cmd = ["docker", "run", "--rm", "-v", f"{root}:/repo", "-w", "/repo", IMAGE, "verilator"] + args
else:
    sys.exit(0)
try:
    r = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=80)
except (OSError, subprocess.TimeoutExpired):
    sys.exit(0)
errs = [l for l in r.stderr.splitlines() if l.startswith("%Error")]
if errs and not any("docker" in l.lower() for l in r.stderr.splitlines()[:1]):
    print("verilator lint errors:\n" + "\n".join(errs[:15]), file=sys.stderr)
    sys.exit(2)  # feeds errors back to Claude
