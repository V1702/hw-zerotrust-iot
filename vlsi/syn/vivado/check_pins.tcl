# check_pins.tcl — open the routed V8.4 checkpoint and report port pin LOCs.
open_checkpoint syn/vivado/v84_post_route.dcp
foreach p [get_ports] {
    puts [format "PORT %-12s PACKAGE_PIN=%s IOSTANDARD=%s" \
        $p [get_property PACKAGE_PIN [get_ports $p]] \
        [get_property IOSTANDARD [get_ports $p]]]
}
exit
