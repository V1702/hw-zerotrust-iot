# xsim_saif.tcl — drive tb_aes_power to completion while logging a SAIF of
# switching activity over both AES cores.  One SAIF; power.tcl strips the
# per-core hierarchy (u_ref / u_masked) when annotating each synthesised core.
open_saif reports/saif/aes_activity.saif
log_saif [get_objects -r /tb_aes_power/u_ref/*]
log_saif [get_objects -r /tb_aes_power/u_masked/*]
run all
close_saif
quit
