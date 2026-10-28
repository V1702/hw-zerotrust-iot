"""R3 held-out benign gate (config/r3_benign_gate.json). Run it DETACHED (Task Scheduler / own
terminal), never from a Claude Code tool call.

    python -m vlsi.r3.host.r3_gate run [FILE]     # new file, or resume FILE (append only)
    python -m vlsi.r3.host.r3_gate run --resume FILE   # the same: resume FILE
    python -m vlsi.r3.host.r3_gate validate FILE  # exit 0 iff the file is a valid gate record
    python -m vlsi.r3.host.r3_gate summary FILE   # validate, then the gate on the sum

FILE = results/r3/<prod sha16>_<utc>_gate.jsonl. Every line is a JSON record carrying its index
`n` and `prev` = SHA-256 of the previous line's bytes, so a dropped, reordered or replaced line
breaks the chain. A read is VERIFIED when the ID register answers, the 64-bit op counter reads
hi-lo-hi consistent and the chip's config digest equals the header's. Segments (1 h) chain:
a segment starts at the very read that ended the previous one. Interrupted: the segment counts
up to its last verified read; a restart appends `resume`, and either continues the same boot
(op counter, cycle counter and sticky counters all continuous, `resume_same_boot`: the open
segment continues, so the ops done while the harness was down count, and an ALARM in them counts
through the sticky counter) or logs a `boot` and starts a new segment. A resume STOPS (writes
nothing) if the gate config, bitstream, calibration or the chip's config digest changed.
After every record, FILE.checkpoint.json is rewritten atomically (temp, fsync, rename): pid,
segment, boot, op_start, last read, digest, calibration id, git sha, nonce.
Tier: MEASURED-HW, loaded dev host.
"""
from __future__ import annotations

import calendar
import hashlib
import json
import math
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
CFG_PATH = REPO / "config" / "r3_benign_gate.json"
GENESIS = "0" * 64
IDENTITY = ("gate_config_sha256", "bitstream_sha256", "calibration_sha256", "cfg_digest", "board_serial")


# --------------------------------------------------------------------------- log (append only)
class Log:
    def __init__(self, path: Path):
        self.path = path
        self.n, self.prev = 0, GENESIS
        if path.exists():
            lines = path.read_bytes().splitlines()
            errs = check_chain(lines)
            if errs:
                raise SystemExit(f"REFUSED to append to a broken gate file: {errs[:3]}")
            self.n, self.prev = len(lines), hashlib.sha256(lines[-1]).hexdigest() if lines else GENESIS

    def write(self, rec: dict) -> dict:
        rec = {"n": self.n, "prev": self.prev, "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
               "local_date": time.strftime("%Y-%m-%d"), **rec}
        raw = json.dumps(rec, sort_keys=True).encode()
        with open(self.path, "ab") as f:
            f.write(raw + b"\n")
            f.flush()
            os.fsync(f.fileno())
        self.n, self.prev = self.n + 1, hashlib.sha256(raw).hexdigest()
        return rec


def check_chain(lines: list[bytes]) -> list[str]:
    errs, prev = [], GENESIS
    for i, raw in enumerate(lines):
        try:
            r = json.loads(raw)
        except ValueError:
            return [f"line {i}: not JSON"]
        if r.get("n") != i or r.get("prev") != prev:
            errs.append(f"line {i}: chain broken (n {r.get('n')}, prev mismatch {r.get('prev') != prev})")
        prev = hashlib.sha256(raw).hexdigest()
    return errs


# --------------------------------------------------------------------------- validate + summary
def validate(lines: list[bytes]) -> tuple[list[str], list[dict]]:
    errs = check_chain(lines)
    recs = [json.loads(l) for l in lines] if not errs else []
    if errs:
        return errs, recs
    if not recs or recs[0].get("type") != "header":
        return ["first record is not the header"], recs
    ident = {k: recs[0].get(k) for k in IDENTITY}
    boot, last, seg, open_seg, expect_resume = None, None, -1, False, False

    def read_ok(rd: dict, where: str) -> None:
        nonlocal last
        if not rd.get("verified"):
            errs.append(f"{where}: unverified read used")
        if last is not None:
            for k in ("seq", "cyc", "alarm_cnt", "margin_cnt"):
                if rd[k] < last[k]:
                    errs.append(f"{where}: {k} went backwards without a logged boot")
        last = rd

    for r in recs[1:]:
        t, w = r["type"], f"line {r['n']} ({r['type']})"
        if t in ("resume", "header"):
            if t == "header":
                errs.append(f"{w}: second header")
            if {k: r.get(k) for k in IDENTITY} != ident:
                errs.append(f"{w}: digest / calibration id / config changed mid-run")
            expect_resume = True
        elif t == "resume_same_boot":
            if not expect_resume or r.get("boot_id") != boot:
                errs.append(f"{w}: same-boot continuation without a resume record or for another boot")
            read_ok(r["read"], w)
            expect_resume = False
        elif t == "boot":
            boot, last, open_seg, expect_resume = r["boot_id"], None, False, False
            read_ok(r["trusted"], w)
            if r["trusted"]["alarm_cnt"] or r["trusted"]["margin_cnt"] or r["trusted"]["state"] != "TRUSTED":
                errs.append(f"{w}: a boot must start TRUSTED with zero event counters")
        elif t in ("seg", "ckpt", "seg_end", "event"):
            if expect_resume:
                errs.append(f"{w}: after a resume, the next record must be resume_same_boot or boot")
            if r.get("boot_id") != boot or boot is None:
                errs.append(f"{w}: boot_id {r.get('boot_id')} is not the current boot {boot}")
            rd = r["start"] if t == "seg" else r["read"]
            if t == "seg":
                if r["seg"] != seg + 1:
                    errs.append(f"{w}: segment index {r['seg']} after {seg} (dropped or replaced)")
                if last is not None and rd != last:
                    errs.append(f"{w}: segment does not start at the previous verified read (op-counter gap)")
                seg, open_seg = r["seg"], True
                read_ok(rd, w)
            else:
                if not open_seg or r["seg"] != seg:
                    errs.append(f"{w}: no open segment {r.get('seg')}")
                read_ok(rd, w)
                if t == "seg_end":
                    open_seg = False
    return errs, recs


def summary(recs: list[dict], cfg: dict) -> dict:
    segs, boots, dates = {}, {}, set()
    for r in recs:
        if r["type"] == "boot":
            boots[r["boot_id"]] = {"alarm": 0, "margin": 0, "event": None}
        if r["type"] == "seg":
            segs[r["seg"]] = {"boot": r["boot_id"], "start": r["start"]["seq"], "end": r["start"]["seq"]}
            dates.add(r["local_date"])
        if r["type"] in ("ckpt", "seg_end", "event"):
            segs[r["seg"]]["end"] = r["read"]["seq"]
            dates.add(r["local_date"])
        if r["type"] == "event":
            boots[r["boot_id"]]["event"] = r.get("trusted_end_seq")
        for rd in (r.get("read"), r.get("start"), r.get("trusted")):
            if rd and r.get("boot_id") in boots:
                b = boots[r["boot_id"]]
                b["alarm"], b["margin"] = max(b["alarm"], rd["alarm_cnt"]), max(b["margin"], rd["margin_cnt"])
    ops = 0
    for s in segs.values():
        cut = boots[s["boot"]]["event"]          # exposure stops at the op that left TRUSTED
        end = s["end"] if cut is None else min(s["end"], cut)
        ops += max(0, end - s["start"])
    alarms = sum(b["alarm"] for b in boots.values())
    margins = sum(b["margin"] for b in boots.values())
    day = cfg["ops_per_24h"]
    # check C's rule (config/r3_cm_check_c.json acceptance.margin): k <= Poisson 95% quantile of the
    # model CM-off margin rate per W-window (fixed in the header from the committed calibration) x windows
    from vlsi.r3.host.cm_check_c import W as W_OPS, k_max
    rate = recs[0].get("margin_rate_per_window", 0.0) if recs else 0.0
    m_max = k_max(rate, ops // W_OPS)
    complete = ops >= day and len(boots) >= cfg["min_boots"] and len(dates) >= cfg["min_local_dates"]

    def ub(k: int) -> float:                     # exact Poisson 95 % upper bound, per op
        from scipy.stats import chi2
        return float(chi2.ppf(0.95, 2 * k + 2) / 2 / ops) if ops else math.inf

    return {"ops": ops, "days_equiv": ops / day, "boots": len(boots), "local_dates": sorted(dates),
            "segments": len(segs), "alarms": alarms, "degraded": margins,
            "alarm_ub95_per_op": ub(alarms), "alarm_ub95_per_24h": ub(alarms) * day,
            "degraded_ub95_per_op": ub(margins), "margin_rate_per_window": rate, "margin_k_max": m_max,
            "gate": "FAIL" if alarms or margins > m_max else ("PASS" if complete else "INCOMPLETE")}


# --------------------------------------------------------------------------- board
def _git() -> tuple[str, bool]:
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=REPO,
                           capture_output=True, text=True).stdout.strip() != ""
    return sha, dirty


def snap(b, cfg_hex: str) -> dict:
    from vlsi.r3.host import r3_hw
    ok = b.rd(r3_hw.R_ID) == r3_hw.ID_VAL
    rd = {"seq": b.seq64(), "alarm_cnt": b.rd(r3_hw.R_ALARM_CNT), "margin_cnt": b.rd(r3_hw.R_MARGIN_CNT),
          "cyc": b.cycles(), "state": b.status().state}
    rd["verified"] = ok and b.rd_bytes(r3_hw.R_CFG, 32).hex() == cfg_hex
    return rd


def run(argv: list[str]) -> int:
    from vlsi.r3.host import gen_r3_consts, hw_stages, r3_hw, r3_ref
    from vlsi.r3.host.freeze_runs import frozen_window
    cfg = json.loads(CFG_PATH.read_text())
    from vlsi.r3.host.cm_check_c import LOCK
    if LOCK.exists() and json.loads(LOCK.read_text()).get("owner") != os.environ.get("ZT_BOARD_LOCK_OWNER"):
        raise SystemExit(f"REFUSED: {LOCK} is held by another owner: no board access")
    git_sha, dirty = _git()
    if dirty:
        raise SystemExit("REFUSED: tracked files modified; the gate runs from a committed tree")
    prod = REPO / cfg["bitstream"]
    bsha = hashlib.sha256(prod.read_bytes()).hexdigest()
    cal_path = Path(hw_stages.lookup_calibration(hw_stages.BOARD_SERIAL, bsha, section="r3_detector"))
    c = json.loads(cal_path.read_text())
    assert c.get("rule") == "v2", f"{cal_path} is not a rule-v2 calibration"
    assert {"se2_q", "sr2_q"} <= c.keys(), f"{cal_path} has no A-R3-3b CM scale (se2_q / sr2_q)"
    assert c.get("con_q"), f"{cal_path} has no A-R3-5 CM-on centre (con_q)"
    cal = r3_ref.Calib.from_json(c)
    cfg_hex = r3_ref.config_digest(gen_r3_consts.rtl_hash(), cal).hex()
    ident = {"gate_config_sha256": hashlib.sha256(CFG_PATH.read_bytes()).hexdigest(), "bitstream_sha256": bsha,
             "calibration_sha256": hashlib.sha256(cal_path.read_bytes()).hexdigest(), "cfg_digest": cfg_hex,
             "board_serial": hw_stages.BOARD_SERIAL}
    nonce = secrets.token_hex(16)
    from vlsi.r3.host import cm_check_c
    margin_rate = cm_check_c.rates(c["se2_q"] / 256, c["sr2_q"] / 256, c["k1"] * c["mad"])["off"]["margin_rate_per_window"]
    out_dir = REPO / "results" / "r3"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = Path(argv[0]) if argv else out_dir / f"{bsha[:16]}_{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}_gate.jsonl"
    log = Log(path)
    common = {**ident, "batch_nonce": nonce, "git_sha": git_sha, "calibration": cal_path.relative_to(REPO).as_posix(),
              "bitstream": cfg["bitstream"], "tier": "MEASURED-HW, loaded dev host"}
    stamp = {k: common[k] for k in ("cfg_digest", "calibration_sha256", "bitstream_sha256", "git_sha", "batch_nonce")}
    R = hw_stages.Run(REPO / "vlsi" / "reports" / "r3_gate_raw")
    R.raw.mkdir(parents=True, exist_ok=True)
    state = {"boot": None, "seg": -1, "keys": False, "op_start": None, "seg_t0": None}

    def put(rec: dict) -> None:
        """Append (stamped, fsync) and rewrite the checkpoint atomically (temp, fsync, rename)."""
        if rec["type"] == "seg":
            state["op_start"], state["seg_t0"] = rec["start"]["seq"], time.time()
        if rec["type"] in ("seg", "ckpt", "seg_end", "event", "boot", "resume_same_boot"):
            rec = {**rec, **stamp, "op_start": state["op_start"]}
        w = log.write(rec)
        ck = path.with_name(path.name + ".checkpoint.json")
        tmp = ck.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"file": str(path), "pid": os.getpid(), "n": log.n, "prev": log.prev, "utc": w["utc"],
                       "seg": state["seg"], "boot_id": state["boot"], "op_start": state["op_start"],
                       "last": w.get("read") or w.get("start") or w.get("trusted"), **stamp}, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, ck)

    if log.n == 0:
        put({"type": "header", **common, "margin_rate_per_window": margin_rate})
    else:
        recs = [json.loads(l) for l in path.read_bytes().splitlines()]
        if {k: recs[0].get(k) for k in IDENTITY} != ident:   # STOP: never resume across a digest / calibration change
            raise SystemExit(f"REFUSED to resume: digest / calibration / config changed since the header of {path}")
        state["seg"] = max([r["seg"] for r in recs if r["type"] == "seg"], default=-1)
        last_boot = next((r["boot_id"] for r in reversed(recs) if r["type"] == "boot"), None)
        last_rd = next((r.get("read") or r.get("start") or r.get("trusted") for r in reversed(recs)
                        if r["type"] in ("boot", "seg", "ckpt", "seg_end", "resume_same_boot")), None)
        seg_rec = next((r for r in reversed(recs) if r["type"] in ("seg", "seg_end", "boot")), None)
        rd = None
        try:                                      # same boot? read only: no programming, no keys
            R.board = r3_hw.R3Board.open()
            if R.board.rd(r3_hw.R_ID) == r3_hw.ID_VAL and R.board.rd(r3_hw.R_STATUS) & 0xF:
                chip = R.board.rd_bytes(r3_hw.R_CFG, 32).hex()
                if chip != cfg_hex and any(chip.strip("0")):
                    raise SystemExit(f"REFUSED to resume: the chip's config digest {chip[:16]} is not this run's")
            rd = snap(R.board, cfg_hex)
        except SystemExit:
            raise
        except Exception:                         # noqa: BLE001 -- then it is a new boot
            rd = None
        same = bool(last_rd and rd and rd["verified"]
                    and all(rd[k] >= last_rd[k] for k in ("seq", "cyc", "alarm_cnt", "margin_cnt")))
        put({"type": "resume", **common})
        if same:
            state["boot"] = last_boot
            put({"type": "resume_same_boot", "boot_id": last_boot, "read": rd})
            if seg_rec and seg_rec["type"] == "seg":  # the open segment continues: ops done while down count
                state["op_start"] = seg_rec["start"]["seq"]
                state["seg_t0"] = calendar.timegm(time.strptime(seg_rec["utc"], "%Y-%m-%dT%H:%M:%SZ"))
            else:
                state["seg"] += 1
                put({"type": "seg", "seg": state["seg"], "boot_id": last_boot, "start": rd})

    def new_boot(reason: str) -> dict:
        if not state["keys"]:
            hw_stages.enrolment(R)                # programs the enrolment bitstream: a reboot
            state["keys"] = True
        info = R.boot(prod, R.helper)
        b = R.board
        ack = b.ctl(r3_ref.CTL_CALIB, cal.arg())
        assert ack["status"] == r3_ref.ACK_EXECUTED and ack["ack_mac_ok"], ack
        b.wait_state("TRUSTED", 2.0)
        b.set_workload(True, stim=False)
        rd = snap(b, cfg_hex)
        state["boot"] = secrets.token_hex(8)
        put({"type": "boot", "boot_id": state["boot"], "reason": reason,
             "program_s": info["program"]["elapsed_s"], "trusted": rd})
        state["seg"] += 1
        put({"type": "seg", "seg": state["seg"], "boot_id": state["boot"], "start": rd})
        return rd

    if state["boot"] is None:
        new_boot("start" if log.n <= 1 else "restart: board not continuous")
    else:
        R.board.set_workload(True, stim=False)   # the workload runs on: re-assert after the reconnect
    t_boot = t_ck = time.time()
    t_seg = state["seg_t0"] or t_boot
    while True:
        b = R.board
        time.sleep(cfg["poll_s"])
        rd = snap(b, cfg_hex)
        now = time.time()
        left = rd["state"] != "TRUSTED" or rd["alarm_cnt"] or rd["margin_cnt"]
        if left:
            ev = {"type": "event", "seg": state["seg"], "boot_id": state["boot"], "read": rd, "kind": rd["state"]}
            if state["keys"]:                     # the frozen window needs an authenticated DIAG frame
                b.set_workload(False)
                b.diag(True)
                fz = frozen_window(b)
                lastrec = fz["window"][-1] if fz["window"] else None
                if lastrec:                       # 64-bit seq of the frozen op from its low 32 bits
                    ev["trusted_end_seq"] = rd["seq"] - ((rd["seq"] - lastrec["seq"]) & 0xFFFFFFFF)
                ev["freeze"] = {k: fz[k] for k in ("status", "frozen", "by_margin_q", "records_written")}
                ev["window"] = fz["window"]
            put(ev)
            print("EVENT", rd, flush=True)
        if left or now - t_seg >= cfg["segment_s"]:
            if not left:
                put({"type": "seg_end", "seg": state["seg"], "boot_id": state["boot"], "read": rd})
            errs, recs = validate(path.read_bytes().splitlines())
            s = summary(recs, cfg)
            print(time.strftime("%H:%M:%S"), {k: s[k] for k in ("ops", "days_equiv", "boots", "alarms", "degraded", "gate")}, flush=True)
            if errs:
                raise SystemExit(f"gate file invalid: {errs[:3]}")
            if s["ops"] >= cfg["ops_per_24h"] * cfg["stop_at_days_equiv"] and s["boots"] >= cfg["min_boots"] \
                    and len(s["local_dates"]) >= cfg["min_local_dates"]:
                break
            if left or now - t_boot >= cfg["reboot_every_s"]:
                new_boot("after event" if left else "planned")
                t_boot = time.time()
            else:
                state["seg"] += 1
                put({"type": "seg", "seg": state["seg"], "boot_id": state["boot"], "start": rd})
            t_seg = t_ck = time.time()
        elif now - t_ck >= cfg["checkpoint_s"]:
            put({"type": "ckpt", "seg": state["seg"], "boot_id": state["boot"], "read": rd})
            t_ck = now
    R.board.set_workload(False)
    R.board.close()
    print("DONE", path)
    return 0


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else ""
    if cmd == "run":
        return run([a for a in argv[1:] if a != "--resume"])
    if cmd in ("validate", "summary"):
        errs, recs = validate(Path(argv[1]).read_bytes().splitlines())
        out = {"valid": not errs, "errors": errs[:20]}
        if cmd == "summary" and not errs:
            out |= summary(recs, json.loads(CFG_PATH.read_text()))
        print(json.dumps(out, indent=1))
        return 0 if not errs and (cmd == "validate" or out.get("gate") == "PASS") else 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
