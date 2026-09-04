"""EMI fast-band benign false-alarm sweep — evidence for EMI_HARDENING_PLAN.md.

Sweeps the PERIOD of a benign periodic burst train (a stand-in for an SPI/I2C
clock on a 100 MHz-sampled trace) and reports v6's benign FP per-trace and at
the deployed 10:3 consensus rung, with ZT_DESPECKLE off and at 6:2.

The finding is that FP is strongly BAND-SELECTIVE in period and that despeckling
does not move it: a run-length-guarded Hampel filter repairs sparse impulses,
while a dense burst train raises the MAD sigma along with itself.

Benign cohort only. Every number here is SYNTHETIC; the real Nexys A7-50T
control is 0/183 offline and 0/123 live.
"""
import sys, json
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
import numpy as np
from models.training_data.generate_dataset import batch_power_features, gen_normal, gen_dpa
from gemini_claim_recheck import H, add_spi_emi
from core.sidechannel.despeckle import Despeckler
h = H(); rng = np.random.default_rng(7); N, n = 300, 2000
ds = Despeckler(k=6.0, max_run=2)
out = {}
for per in [7, 9, 12, 32, 64, 128, 512]:
    ben = add_spi_emi(gen_normal(N, n, rng), rng, amp=0.35, period=per)
    off = h.run(f"EMI benign period={per} OFF", ben, benign=True)
    on  = h.run(f"EMI benign period={per} 6:2", ds.apply(ben), benign=True)
    out[per] = {"off": off["consensus_10_3_rate"], "on": on["consensus_10_3_rate"],
                "off_tr": off["per_trace_attack_rate"], "on_tr": on["per_trace_attack_rate"]}
Path("red_team_v6_emi_sweep_results.json").write_text(json.dumps(out, indent=2))
print(json.dumps(out, indent=2))
