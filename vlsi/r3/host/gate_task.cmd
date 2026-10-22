@echo off
rem R3 benign gate, DETACHED: registered with Task Scheduler (schtasks), never run from Claude Code.
rem   gate_task.cmd            -> new gate file under results\r3
rem   gate_task.cmd FILE       -> resume FILE (append only)
cd /d "%~dp0..\..\.."
set PYTHONPATH=.
python -m vlsi.r3.host.r3_gate run %1 >> results\r3\gate_console.log 2>&1
