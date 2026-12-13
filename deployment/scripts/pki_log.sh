#!/usr/bin/env bash
# pki_log.sh -- sourced by the manual PKI tools so a hand-run renewal is on the record.
#
#   source "$(dirname "${BASH_SOURCE[0]}")/pki_log.sh"      # reissue_leaf.sh
#   pki_log_begin "reissue_leaf.sh ${1:-}"
#
# WHY (C-07, #28): the 2026-11-02 and 2026-11-03 manual renewals left 0 new lines in
# logs/pki_lifecycle.log, so the log said nothing happened. This appends one START
# line now and one END line, with the exit code, when the tool exits for ANY reason
# (EXIT trap), so a tool that fails closed at once (Docker down, rc 4) is recorded too.
#
# Line format. It deliberately contains neither `mode=` nor `exit=`: the scheduled
# wrapper's lines are `--- <ts>  mode=Renew  START` / `=== <ts>  mode=..  exit=..`, and
# deployment/r2/followups_r5_summary.py decides "the renewal task ran and succeeded"
# from those tokens. A hand-run tool must never satisfy that check.
#   --- <UTC ts>  src=<manual|task>  tool=<label>  START
#   === <UTC ts>  src=<manual|task>  tool=<label>  rc=<n>  END
#
# ZT_PKI_LOG         log file (default <repo>/logs/pki_lifecycle.log). The test suite
#                    points it at a temp file; tests/conftest.py sets it by default.
# ZT_PKI_LOG_SOURCE  `task` when the scheduled wrapper is the caller; default `manual`.
#
# BEST EFFORT: an unwritable log must never abort a renewal running under
# `set -euo pipefail`, so every write swallows its own failure. Nothing here prints.
# Secrets: the label is a tool name and its arguments (leaf names, subcommands). Never
# pass a PIN or a key path through it.
_PKI_LOG_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

_pki_log_write() {
    { mkdir -p "$(dirname "${_PKI_LOG_FILE}")" && printf '%s\n' "$1" >> "${_PKI_LOG_FILE}"; } 2>/dev/null || true
}

_pki_log_end() {
    local rc="$1"
    trap - EXIT
    _pki_log_write "=== $(date -u +%Y-%m-%dT%H:%M:%SZ)  src=${_PKI_LOG_SRC}  tool=${_PKI_LOG_LABEL}  rc=${rc}  END"
}

pki_log_begin() {
    _PKI_LOG_FILE="${ZT_PKI_LOG:-${_PKI_LOG_ROOT}/logs/pki_lifecycle.log}"
    # Git Bash: a native Windows ZT_PKI_LOG (C:\x\l.log) has no `/`, so dirname/redirect
    # wrote nothing. Convert it; fall back to the value as given.
    if command -v cygpath >/dev/null 2>&1; then
        _PKI_LOG_FILE="$(cygpath -u "${_PKI_LOG_FILE}" 2>/dev/null || printf '%s' "${_PKI_LOG_FILE}")"
    fi
    _PKI_LOG_SRC="${ZT_PKI_LOG_SOURCE:-manual}"
    # Allowlist, not "printable": no `=` and no newline, so a label can never carry the
    # scheduled wrapper's `mode=Renew` / `exit=0` tokens or start a second log line.
    _PKI_LOG_LABEL="${1//[^A-Za-z0-9 ._:\/-]/?}"
    _pki_log_write "--- $(date -u +%Y-%m-%dT%H:%M:%SZ)  src=${_PKI_LOG_SRC}  tool=${_PKI_LOG_LABEL}  START"
    # The handler must not call `exit`: the tool's own status is what the caller sees.
    trap '_pki_log_end $?' EXIT
}
