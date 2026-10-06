# zt_provenance.tcl -- bitstream provenance (R2 pre-task 2).
#
# Every Vivado script that writes a bitstream sources this file and calls
#     zt_write_provenance <bitfile>
# right after write_bitstream. It writes <bitfile>.provenance.json with the
# `git describe --dirty` of the tree the bitstream was built from, so a build
# from an uncommitted tree says so in its own record (the HL a06da3e/e3bf6b6
# gap can't recur silently).

proc zt_git {repo args} {
    if {[catch {exec git -C $repo {*}$args} out]} { return "" }
    return [string trimright $out]
}

proc zt_json_str {s} {
    # \x5c is a backslash: escape \ and " for JSON; drop control characters
    set m [list "\x5c" "\x5c\x5c" "\x22" "\x5c\x22" "\n" " " "\r" "" "\t" " "]
    return "\"[string map $m $s]\""
}

proc zt_write_provenance {bitfile} {
    set bitfile [file normalize $bitfile]
    set repo [zt_git [file dirname $bitfile] rev-parse --show-toplevel]
    if {$repo eq ""} { set repo [file dirname [file normalize [info script]]] }
    set describe [zt_git $repo describe --always --dirty --abbrev=40]
    set head     [zt_git $repo rev-parse HEAD]
    set status   [zt_git $repo status --porcelain]
    set sha ""
    if {[catch {exec python -c "import hashlib,sys;print(hashlib.sha256(open(sys.argv\[1\],'rb').read()).hexdigest())" $bitfile} sha]} {
        set sha ""
    }
    set dirty [expr {[string match *-dirty $describe] ? "true" : "false"}]
    set fp [open "${bitfile}.provenance.json" w]
    puts $fp "{\"bitstream\": [zt_json_str [file tail $bitfile]],"
    puts $fp " \"bitstream_sha256\": [zt_json_str [string trim $sha]],"
    puts $fp " \"git_describe_dirty\": [zt_json_str $describe],"
    puts $fp " \"git_head\": [zt_json_str $head], \"dirty\": $dirty,"
    set st {}
    foreach l [split $status "\n"] { if {$l ne ""} { lappend st [zt_json_str $l] } }
    puts $fp " \"git_status_porcelain\": \[[join $st {, }]\],"
    puts $fp " \"vivado_version\": [zt_json_str [version -short]],"
    puts $fp " \"built_utc\": [zt_json_str [clock format [clock seconds] -gmt 1 -format %Y-%m-%dT%H:%M:%SZ]]}"
    close $fp
    puts "INFO \[zt_provenance\] ${bitfile}.provenance.json: $describe"
    if {$dirty} { puts "WARN \[zt_provenance\] bitstream built from a DIRTY tree" }
}
