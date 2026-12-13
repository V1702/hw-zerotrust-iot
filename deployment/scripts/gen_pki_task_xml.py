#!/usr/bin/env python3
"""gen_pki_task_xml.py -- the ZTIOT-PKI-Renewal scheduled task, as a Task Scheduler XML.

    python deployment/scripts/gen_pki_task_xml.py --repo-root "C:\\path\\to\\repo" \\
        --user "HOST\\name" --out %TEMP%\\ztiot-pki-renewal.xml
    schtasks /Create /TN ZTIOT-PKI-Renewal /XML %TEMP%\\ztiot-pki-renewal.xml /F

The committed ``ZTIOT-PKI-Renewal.task.xml`` is the TEMPLATE (``@REPO_ROOT@`` and
``@USER@`` placeholders, no personal path or SID); a test pins it to this
generator's output. Installing it on the host is L-02, not this repo's job.

WHAT CHANGED FROM install_pki_schedule.ps1 (C-07, #28; cause of the 2026-12-03 CRL lapse)
-----------------------------------------------------------------------------------------
* A LOGON trigger (5 min delay) next to the daily 13:00 one. The task runs as the
  interactive user, so a 13:00 spent logged off or shut down used to wait for the next
  13:00 (the CRL window gave it 12 daily chances and the laptop used them all).
  ``StartWhenAvailable`` catches a missed run once the machine is back; the logon trigger
  catches the case where it is back but nobody has logged on yet to a Docker Desktop.
* Battery: a laptop on battery still renews.
* The action is ``-File run_pki_renewal.ps1 -Mode Renew``. NEVER an inline ``-Command``:
  the repo path contains a space and the nested quoting lost a level (P4.9 history).

DELIBERATELY NOT DONE: S4U / stored-password / SYSTEM logon. Docker Desktop, Git Bash
and ``certs/`` are all per-user, so a session-less run would still fail at Docker, and a
stored password puts a credential in the task. The dependency on the user's session is
therefore kept and STATED (the runner logs, alerts and waits for Docker; see
``pki_lifecycle.ensure_docker``); it is not hidden.

The daily trigger carries no threshold: ``pki_lifecycle.DEFAULT_THRESHOLD_DAYS`` is the
only place the renewal boundary lives.
"""
from __future__ import annotations

import argparse
import re
import sys
from xml.sax.saxutils import escape

REPO_PLACEHOLDER = "@REPO_ROOT@"
USER_PLACEHOLDER = "@USER@"
RUNNER = "deployment\\scripts\\run_pki_renewal.ps1"
_ABS_WINDOWS = re.compile(r"^[A-Za-z]:\\")   # no UNC: the task runs a script under -ExecutionPolicy Bypass

_TEMPLATE = """\
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Daily ZTIOT PKI renewal (P4.8 7.1; C-07 #28). Also runs at logon and when a missed run becomes possible.</Description>
  </RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>2026-12-05T13:00:00</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByDay>
        <DaysInterval>1</DaysInterval>
      </ScheduleByDay>
    </CalendarTrigger>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>{user}</UserId>
      <Delay>PT5M</Delay>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{user}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT3H</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>powershell.exe</Command>
      <Arguments>-NoProfile -ExecutionPolicy Bypass -File "{root}\\{runner}" -Mode Renew</Arguments>
      <WorkingDirectory>{root}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


_BAD_CHARS = re.compile(r'["<>|\x00-\x1f]')    # they land in the task's command line
_BLANK = re.compile(r"^\s*$")


def input_problems(repo_root: str, user: str) -> list[str]:
    """Why these CLI values must not become a task definition ([] = fine)."""
    out = []
    if _BAD_CHARS.search(repo_root + user):
        out.append("--repo-root/--user contain a quote, <, >, | or a control character")
    if _BLANK.match(user):
        out.append("--user is blank")
    if not _ABS_WINDOWS.match(repo_root) or REPO_PLACEHOLDER in repo_root:
        out.append("--repo-root must be a local absolute Windows path "
                   "(relative resolves against the task's start directory; UNC is refused)")
    if USER_PLACEHOLDER in user:
        out.append("--user is still the template placeholder")
    return out


def render(repo_root: str, user: str) -> str:
    """The task XML (no XML declaration), values XML-escaped."""
    return _TEMPLATE.format(root=escape(repo_root), user=escape(user),
                            runner=RUNNER)


def render_template() -> str:
    return render(REPO_PLACEHOLDER, USER_PLACEHOLDER)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo-root", required=True,
                    help="absolute Windows path of the repo checkout the task runs from")
    ap.add_argument("--user", required=True, help="DOMAIN\\name the task runs as")
    ap.add_argument("--out", required=True, help="file to write (UTF-16, as schtasks /XML wants)")
    args = ap.parse_args(argv)
    problems = input_problems(args.repo_root, args.user)
    if problems:
        ap.error("; ".join(problems))
    text = '<?xml version="1.0" encoding="UTF-16"?>\n' + render(args.repo_root, args.user)
    with open(args.out, "w", encoding="utf-16", newline="\r\n") as fh:
        fh.write(text)
    print(f"wrote {args.out}; install (L-02): schtasks /Create /TN ZTIOT-PKI-Renewal "
          f"/XML \"{args.out}\" /F")
    return 0


if __name__ == "__main__":                                # pragma: no cover
    sys.exit(main())
