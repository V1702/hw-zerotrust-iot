"""Generate the zeroize-harness variants into build/<variant>/ (gitignored).

  pre              hkdf_r3 at PRE_REV (before the defense-in-depth clear)         strict
  pre_mut          pre, KDF last-step clear (step 13; 17 in fix) removed                      strict
  pre_mut_relaxed  pre_mut                                                          relaxed
  fix              hkdf_r3 in the working tree (zeroize also clears SHA/prk/ms/tmp) strict
  fix_mut          fix, KDF last-step clear removed                                 relaxed
  fix_mut_both     fix_mut, the redundant zeroize clears removed too                relaxed

strict : always_comb if (rst_n && zeroize_aes) assert (<body>)  -- every ALARM cycle
relaxed: the same from the 2nd ALARM cycle ($past(zeroize_aes)): the redundant clear is
         registered, so a skipped last-step clear is caught one cycle after entry.
<body> = !run && prk == 0 && ms == 0 && tmp == 0 && hash == 0 && sha_fz, where sha_fz (an
observation port added to the SHA core) = w[0..15], a..h, h0..h7, hash all 0 and state IDLE.
No HKDF-abort mutant: run is never high in ALARM (no S_KDF -> ALARM edge in fsm_r3; !run is in
<body> and fix PASSes unboundedly), so an abort path is unreachable and its removal is a no-op.
"""
import os
import re
import shutil
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))
R = os.path.join(REPO, "vlsi", "r3", "rtl")
PRE_REV = "d9125c6"            # last commit before the defense-in-depth clear

top = open(os.path.join(HERE, "kz_top.sv")).read()
assert "cover (state" in top and "assume (!rst_n)" in top


def sha_obs(s):
    s = s.replace("  output logic                          done\n",
                  "  output logic                          done,\n  output logic                          f_z\n", 1)
    s = s.replace("endmodule : sha256_r3",
                  "  logic f_wz; always_comb begin f_wz = 1; for (int i = 0; i < 16; i++) if (w[i] != 0) f_wz = 0; end\n"
                  "  assign f_z = f_wz && {a,b,c,d,e,f,g,h} == 0 && {h0,h1,h2,h3,h4,h5,h6,h7} == 0 && hash == 0 && state == S_IDLE;\n"
                  "endmodule : sha256_r3")
    assert "assign f_z" in s and "f_z\n" in s
    return s


def kdf_obs(k, mut):
    k = k.replace("\r\n", "\n")
    n = k.count(".hash, .done(sha_done));")
    assert n == 1
    k = k.replace(".hash, .done(sha_done));", ".hash, .done(sha_done), .f_z(sha_fz));")
    k = k.replace("    sha256_r3 u_sha", "    logic sha_fz;\n    sha256_r3 u_sha", 1)
    k = k.replace("    assign busy = run;",
                  "    assign busy = run;\n"
                  "    always_comb if (rst_n && zeroize_aes) assert (!run && prk == 0 && ms == 0 && tmp == 0 "
                  "&& hash == 0 && sha_fz);")
    assert "sha_fz);" in k
    if mut:
        k, n = re.subn(r"prk <= '0; ms <= '0; tmp <= '0; sha_clear <= 1'b1;", "", k)
        assert n == 1, "mutant point not found"
    if mut == "both":       # also remove the redundant zeroize clears (SHA term + prk/ms/tmp)
        k, n1 = re.subn(r"\.clear\(sha_clear \|\| zeroize_aes\)", ".clear(sha_clear)", k)
        k, n2 = re.subn(r"\n *prk <= '0; ms <= '0; tmp <= '0; +// defense in depth[^\n]*", "", k)
        assert n1 == 1 and n2 == 1, (n1, n2)
    if mut in ("relaxed", "both"):    # fault tolerance: the redundant clear is registered -> from the 2nd cycle
        k = k.replace("    always_comb if (rst_n && zeroize_aes) assert (",
                      "    always @(posedge clk) if (rst_n && zeroize_aes && $past(zeroize_aes) && $past(rst_n)) assert (")
    return k


pre_kdf = subprocess.run(["git", "-c", "safe.directory=*", "-C", REPO, "show", f"{PRE_REV}:vlsi/r3/rtl/hkdf_r3.sv"],
                         capture_output=True, text=True, check=True).stdout
work_kdf = open(os.path.join(R, "hkdf_r3.sv")).read()
sha = sha_obs(open(os.path.join(R, "sha256_r3.sv")).read())
for name, src, mut in (("pre", pre_kdf, False), ("pre_mut", pre_kdf, True),
                       ("pre_mut_relaxed", pre_kdf, "relaxed"),
                       ("fix", work_kdf, False), ("fix_mut", work_kdf, "relaxed"),
                       ("fix_mut_both", work_kdf, "both")):
    d = os.path.join(HERE, "build", name)
    os.makedirs(d, exist_ok=True)
    open(os.path.join(d, "hkdf_r3.sv"), "w", newline="\n").write(kdf_obs(src, mut))
    open(os.path.join(d, "sha256_r3.sv"), "w", newline="\n").write(sha)
    # the PRE_REV hkdf_r3 predates k_senc (A-R3-2): its harness top leaves that port out
    open(os.path.join(d, "kz_top.sv"), "w", newline="\n").write(top if "k_senc" in src else top.replace(" .k_senc,", ""))
    for f in ("fsm_r3.sv", "r3_consts.svh"):
        shutil.copy(os.path.join(R, f), d)
print("ok")
