# Per-board bring-up: adding a board to the calibration registry

Workstream D6.

---

## Why a registry exists, and why it refuses to guess

`ZT_RAW_FRONTEND` is a **per-board** affine calibration (gain and offset)
derived from one physical board's benign substrate. It is not a global
correction and it does not transfer.

Applying the wrong board's calibration does not degrade gently. Measured on
this host, running the raw regime with a mismatched front-end took the benign
false-positive rate from **0.02 to 1.00** — every one of 50 benign traces
classified as `UNKNOWN`. A silent fallback to "some other board's numbers"
would therefore produce a system that looks configured and detects nothing but
false alarms.

So the resolution rule is: **resolve exactly, or refuse.**

| order | source | result |
|---|---|---|
| 1 | `ZT_RAW_FRONTEND` set | that path is used, `source: "explicit"` |
| 2 | `ZT_BOARD_SERIAL` set | looked up in `config/boards.yaml`, `source: "registry"` |
| 3 | neither set | front-end OFF, `source: "none"` — today's behaviour |

An explicit path always wins, so a one-off override never requires editing the
registry. A serial with **no registry entry** is a readiness failure with a
named `UnknownBoardError` — the same rule that already applied to a calibration
file that cannot be loaded, and for the same measured reason.

With neither flag set, `describe()` is byte-identical to the pre-D baseline:
the `raw_frontend_serial` and `raw_frontend_source` keys are emitted only when
something is actually configured.

**Both flags stay unset on the development host.** On synthetic traces the
front-end inverts the defect it fixes.

---

## The one board with real evidence

`config/boards.yaml` ships a single entry: the Nexys A7-50T
(`xc7a50t-1csg324`, confirmed by JTAG IDCODE) that produced every real-silicon
measurement in this project.

Its primary key is the **real hardware serial `210292B578F2A`** (vendor
Digilent), with the logical name `nexys-a7-50t-dev` kept as an alias for hosts
already configured that way. Both keys point at the same calibration artefact;
if they ever diverge, the hardware serial is authoritative.

> **Corrected 2026-08-09.** This section previously claimed *"No hardware
> serial is recorded anywhere in this repository."* That was false: the serial
> is recorded in `vlsi/sca/v5rs_bridge.py:104` (the JTAG target URL
> `localhost:3121/xilinx_tcf/Digilent/210292B578F2A`), in
> `vlsi/sca/calibrate_frontend.py:89`, and in
> `models/robustness/reports/triage_band_live_run.json:4`. The registry was
> re-keyed on the real serial on 2026-08-06, and that stale sentence is the one
> that let a mis-pointed calibration sit unnoticed for a month — see
> `vlsi/BUGS_FIXED.md`. Nothing was invented; the serial was read off JTAG
> sessions that actually connected. It has since been exercised live: the
> 2026-08-09 live-traffic run armed the RAW front-end through
> `ZT_BOARD_SERIAL=210292B578F2A` → registry (see `LIVE_TRAFFIC_RESULT.md`).

Reading the serial (for a **new** board — this one is already recorded):

- **Vivado Hardware Manager** — open target, the device row shows the FTDI
  serial (e.g. `210292…`).
- **Windows** — `Get-PnpDevice -Class USB | Format-List FriendlyName,InstanceId`;
  the serial is the last segment of the instance id.
- **Linux** — `lsusb -v -d 0403: | grep iSerial`.

---

## Adding a board

1. **Capture that board's own benign substrate.** Do not reuse another board's
   captures — that is the failure this whole mechanism exists to prevent.
   Run the `power_proxy_sensor` design with `SIM_MODE=0` and collect the
   held-out benign runs over JTAG/ILA.

2. **Generate the calibration JSON** with the same procedure that produced
   `vlsi/reports/v5rs_raw_frontend_zerotrust_ai_v6.json` (see
   `vlsi/sca/raw_frontend.py` and the V5-RS notes in `vlsi/ENG_NOTES.md`).
   The calibration must be derived against the model version you intend to
   serve; record which one.

3. **Add the entry**, keyed by the board's serial:

   ```yaml
   boards:
     210292A1B2C3:
       calibration: vlsi/reports/raw_frontend_<board>.json
       part: xc7a50t-1csg324
       evidence: >-
         REAL silicon. Benign substrate captured from this board on
         <date>; measured benign FP <before> -> <after>.
       model: zerotrust_ai_v6
   ```

   The `evidence` field is required by a test. An entry with no stated
   evidence is a guess with a filename attached.

4. **Verify before trusting it.** On that board:

   ```bash
   ZT_BOARD_SERIAL=210292A1B2C3 python -m gateway --check
   ```

   Confirm `raw_frontend_active: true`, `raw_frontend_source: "registry"`, and
   the resolved serial. Then re-measure the benign false-positive rate on that
   board's own held-out traces and confirm it is at oracle parity — not
   inherited from another board's report.

5. **Never promote a calibration measured on a different board.** If a board
   has no captures of its own, it has no entry, and it fails readiness. That
   is the correct outcome.

---

## Rollback

```
ZT_BOARD_SERIAL unset      # and ZT_RAW_FRONTEND unset
```

Front-end OFF, `source: "none"`, exactly the pre-D6 behaviour.
