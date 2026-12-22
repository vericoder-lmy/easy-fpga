# =============================================================================
# easy-fpga : structured query library loaded into the Vivado session (MIT)
# Every ::ef::q_* proc returns JSON so the AI receives data, not report text.
# The Python side hot-reloads this file whenever lib_version changes.
# =============================================================================
namespace eval ::ef { variable lib_version "1.0.5" }

proc ::ef::gp {prop obj {default ""}} {
    set v $default
    catch {set v [get_property $prop $obj]}
    return $v
}
proc ::ef::props {obj {pattern *}} {
    set parts {}
    if {[catch {set names [list_property $obj $pattern]}]} { return "{}" }
    foreach p $names {
        set v ""
        catch {set v [get_property $p $obj]}
        lappend parts "[::ef::jstr $p]:[::ef::jstr $v]"
    }
    return "\{[join $parts ,]\}"
}
proc ::ef::dict_json {d} {
    set parts {}
    dict for {k v} $d { lappend parts "[::ef::jstr $k]:[::ef::jnum $v]" }
    return "\{[join $parts ,]\}"
}

# ------------------------------------------------------------------ project
proc ::ef::q_run {r} {
    set f {}
    foreach p {NAME STATUS PROGRESS NEEDS_REFRESH DIRECTORY STRATEGY PARENT CURRENT_STEP IS_IMPLEMENTATION IS_SYNTHESIS FLOW PART} {
        lappend f $p [::ef::jstr [::ef::gp $p $r]]
    }
    set st {}
    catch {
        foreach p [list_property $r STATS.*] { lappend st $p [::ef::jnum [::ef::gp $p $r]] }
    }
    lappend f STATS [::ef::jobj {*}$st]
    return [::ef::jobj {*}$f]
}
proc ::ef::q_runs {{names {}}} {
    set out {}
    if {[llength $names]} { set rs [get_runs -quiet $names] } else { set rs [get_runs -quiet] }
    foreach r $rs { lappend out [::ef::q_run $r] }
    return [::ef::jarr $out]
}
proc ::ef::q_project {} {
    set p [current_project -quiet]
    if {$p eq ""} { return [::ef::jobj open false] }
    set fss {}
    foreach fs [get_filesets -quiet] {
        set files {}
        set fl {}
        if {[catch {set fl [get_files -quiet -norecurse -of_objects $fs]}]} { set fl [get_files -quiet -of_objects $fs] }
        foreach f $fl {
            lappend files [::ef::jobj path [::ef::jstr $f] type [::ef::jstr [::ef::gp FILE_TYPE $f]] \
                enabled [::ef::jstr [::ef::gp IS_ENABLED $f]]]
        }
        # constraint / utility filesets have no TOP: asking for it prints a warning on every call
        set ft [::ef::gp FILESET_TYPE $fs]
        set top ""
        if {$ft ni {Constrs Utils}} { set top [::ef::gp TOP $fs] }
        lappend fss [::ef::jobj name [::ef::jstr $fs] type [::ef::jstr $ft] \
            top [::ef::jstr $top] files [::ef::jarr $files]]
    }
    set ips {}
    foreach ip [get_ips -quiet] {
        lappend ips [::ef::jobj name [::ef::jstr $ip] vlnv [::ef::jstr [::ef::gp IPDEF $ip]] \
            locked [::ef::jstr [::ef::gp IS_LOCKED $ip]] upgrade [::ef::jstr [::ef::gp UPGRADE_VERSIONS $ip]] \
            file [::ef::jstr [::ef::gp IP_FILE $ip]]]
    }
    set bds {}
    foreach b [get_files -quiet *.bd] { lappend bds [::ef::jstr $b] }
    set cd ""
    catch {set cd [current_design -quiet]}
    return [::ef::jobj open true name [::ef::jstr $p] directory [::ef::jstr [::ef::gp DIRECTORY $p]] \
        part [::ef::jstr [::ef::gp PART $p]] board_part [::ef::jstr [::ef::gp BOARD_PART $p]] \
        language [::ef::jstr [::ef::gp TARGET_LANGUAGE $p]] \
        current_design [::ef::jstr $cd] filesets [::ef::jarr $fss] ips [::ef::jarr $ips] \
        block_designs [::ef::jarr $bds] runs [::ef::q_runs]]
}

# ------------------------------------------------------------------ design
proc ::ef::q_ports {} {
    set out {}
    foreach p [get_ports -quiet] {
        lappend out [::ef::jobj name [::ef::jstr $p] dir [::ef::jstr [::ef::gp DIRECTION $p]] \
            pin [::ef::jstr [::ef::gp PACKAGE_PIN $p]] iostd [::ef::jstr [::ef::gp IOSTANDARD $p]] \
            is_clock [::ef::jstr [llength [get_clocks -quiet -of_objects $p]]]]
    }
    return [::ef::jarr $out]
}
proc ::ef::root_clock {c} {
    set cur $c
    for {set i 0} {$i < 20} {incr i} {
        set m ""
        catch {set m [get_property MASTER_CLOCK [get_clocks $cur]]}
        if {$m eq ""} { break }
        set cur $m
    }
    return $cur
}
proc ::ef::q_clocks {} {
    set out {}
    foreach c [get_clocks -quiet] {
        lappend out [::ef::jobj name [::ef::jstr $c] period [::ef::jnum [::ef::gp PERIOD $c]] \
            waveform [::ef::jstr [::ef::gp WAVEFORM $c]] generated [::ef::jstr [::ef::gp IS_GENERATED $c]] \
            virtual [::ef::jstr [::ef::gp IS_VIRTUAL $c]] master [::ef::jstr [::ef::gp MASTER_CLOCK $c]] \
            source [::ef::jstr [::ef::gp SOURCE_PINS $c]] root [::ef::jstr [::ef::root_clock $c]]]
    }
    return [::ef::jarr $out]
}
proc ::ef::q_clock_pairs {} {
    set out {}
    set cl [get_clocks -quiet]
    foreach a $cl {
        foreach b $cl {
            if {$a eq $b} { continue }
            set p [get_timing_paths -quiet -from $a -to $b -max_paths 1 -nworst 1]
            if {$p eq ""} { continue }
            set ra [::ef::root_clock $a]
            set rb [::ef::root_clock $b]
            lappend out [::ef::jobj from [::ef::jstr $a] to [::ef::jstr $b] \
                related [::ef::jbool [expr {$ra eq $rb}]] slack [::ef::jnum [::ef::gp SLACK $p]] \
                exception [::ef::jstr [::ef::gp EXCEPTION $p]] \
                from_root [::ef::jstr $ra] to_root [::ef::jstr $rb]]
        }
    }
    return [::ef::jarr $out]
}
proc ::ef::path_summary {txt} {
    set keep {}
    foreach line [split $txt "\n"] {
        if {[regexp {^\s*(Slack|Source:|Destination:|Path Group:|Path Type:|Requirement:|Data Path Delay:|Logic Levels:|Clock Path Skew:|Clock Uncertainty:|Timing Exception:)} $line]} {
            lappend keep [string trim $line]
        }
    }
    return [join $keep "\n"]
}
proc ::ef::q_paths {n nworst delay_type opts detail} {
    set out {}
    set i 0
    set paths [get_timing_paths -quiet -max_paths $n -nworst $nworst -delay_type $delay_type {*}$opts]
    foreach p $paths {
        set refs [dict create]
        foreach c [get_cells -quiet -of_objects $p] { dict incr refs [::ef::gp REF_NAME $c ?] }
        set maxfo 0
        set maxnet ""
        foreach net [get_nets -quiet -of_objects $p] {
            set fo [::ef::gp FLAT_PIN_COUNT $net 0]
            if {[string is integer -strict $fo] && $fo > $maxfo} { set maxfo $fo; set maxnet $net }
        }
        set rep ""
        catch {set rep [report_timing -of_objects $p -return_string]}
        set f [list props [::ef::props $p] cell_types [::ef::dict_json $refs] \
            max_fanout [expr {$maxfo > 0 ? $maxfo - 1 : 0}] max_fanout_net [::ef::jstr $maxnet] \
            summary [::ef::jstr [::ef::path_summary $rep]]]
        if {$i < $detail} { lappend f report [::ef::jstr $rep] }
        lappend out [::ef::jobj {*}$f]
        incr i
    }
    return [::ef::jarr $out]
}

# ------------------------------------------------------------------ IP
proc ::ef::q_ipdefs {kw max} {
    set defs [get_ipdefs -quiet]
    if {[llength $defs] == 0} { set defs [get_ipdefs -all -quiet] }
    set best [dict create]
    foreach d $defs {
        set vlnv [::ef::gp VLNV $d]
        set dn [::ef::gp DISPLAY_NAME $d]
        if {$kw ne "" && ![string match -nocase "*$kw*" "$vlnv $dn"]} { continue }
        set parts [split $vlnv :]
        set key [join [lrange $parts 0 2] :]
        set ver [lindex $parts 3]
        if {[dict exists $best $key]} {
            set old [lindex [split [dict get $best $key] :] 3]
            if {[catch {set newer [expr {[package vcompare $ver $old] > 0}]}]} { set newer 0 }
            if {!$newer} { continue }
        }
        dict set best $key $vlnv
    }
    set out {}
    set n 0
    foreach key [lsort [dict keys $best]] {
        set vlnv [dict get $best $key]
        set d [lindex [get_ipdefs -all -quiet $vlnv] 0]
        lappend out [::ef::jobj vlnv [::ef::jstr $vlnv] name [::ef::jstr [::ef::gp NAME $d]] \
            display_name [::ef::jstr [::ef::gp DISPLAY_NAME $d]] \
            description [::ef::jstr [string range [::ef::gp DESCRIPTION $d] 0 240]]]
        if {[incr n] >= $max} { break }
    }
    return [::ef::jarr $out]
}
proc ::ef::q_ip {name {pattern *}} {
    set ip [get_ips $name]
    set xci [::ef::gp IP_FILE $ip]
    return [::ef::jobj name [::ef::jstr $ip] vlnv [::ef::jstr [::ef::gp IPDEF $ip]] \
        file [::ef::jstr $xci] locked [::ef::jstr [::ef::gp IS_LOCKED $ip]] \
        config [::ef::props $ip CONFIG.$pattern]]
}
proc ::ef::ip_create {vlnv name dir config generate} {
    set a [list -vlnv $vlnv -module_name $name]
    if {$dir ne ""} { lappend a -dir $dir }
    create_ip {*}$a
    set ip [get_ips $name]
    if {[llength $config]} { set_property -dict $config $ip }
    if {$generate} { ::ef::ip_generate $name }
    return $ip
}
proc ::ef::ip_generate {name} {
    set ip [get_ips $name]
    set f [get_files -quiet [::ef::gp IP_FILE $ip]]
    generate_target all $f
    catch {export_ip_user_files -of_objects $f -no_script -sync -force -quiet}
    if {[llength [get_runs -quiet ${name}_synth_1]] == 0} {
        catch {create_ip_run $f}
    }
    return $f
}

# ------------------------------------------------------------------ block design
proc ::ef::q_bd {} {
    set cells {}
    foreach c [get_bd_cells -quiet] {
        lappend cells [::ef::jobj name [::ef::jstr $c] vlnv [::ef::jstr [::ef::gp VLNV $c]]]
    }
    set ports {}
    foreach p [get_bd_ports -quiet] {
        lappend ports [::ef::jobj name [::ef::jstr $p] dir [::ef::jstr [::ef::gp DIR $p]] \
            type [::ef::jstr [::ef::gp TYPE $p]] freq [::ef::jstr [::ef::gp CONFIG.FREQ_HZ $p]]]
    }
    foreach p [get_bd_intf_ports -quiet] {
        lappend ports [::ef::jobj name [::ef::jstr $p] dir [::ef::jstr [::ef::gp MODE $p]] \
            type [::ef::jstr [::ef::gp VLNV $p]] freq [::ef::jstr ""]]
    }
    set unconnected {}
    foreach c [get_bd_cells -quiet] {
        # pins that are wired through a connected interface are not open
        set wired {}
        foreach i [get_bd_intf_pins -quiet -of_objects $c] {
            if {[llength [get_bd_intf_nets -quiet -of_objects $i]]} {
                foreach p [get_bd_pins -quiet -of_objects $i] { lappend wired "$p" }
            }
        }
        foreach pin [get_bd_pins -quiet -of_objects $c] {
            if {[::ef::gp DIR $pin] eq "I" && "$pin" ni $wired && [llength [get_bd_nets -quiet -of_objects $pin]] == 0} {
                lappend unconnected [::ef::jstr $pin]
            }
        }
    }
    if {[llength $unconnected] > 60} { set unconnected [lrange $unconnected 0 59] }
    return [::ef::jobj design [::ef::jstr [current_bd_design -quiet]] cells [::ef::jarr $cells] \
        ports [::ef::jarr $ports] unconnected_inputs [::ef::jarr $unconnected]]
}
proc ::ef::bd_connect {a b} {
    if {[llength [get_bd_intf_pins -quiet $a]] || [llength [get_bd_intf_ports -quiet $a]]} {
        set oa [get_bd_intf_pins -quiet $a]
        if {$oa eq ""} { set oa [get_bd_intf_ports $a] }
        set ob [get_bd_intf_pins -quiet $b]
        if {$ob eq ""} { set ob [get_bd_intf_ports $b] }
        connect_bd_intf_net $oa $ob
        return "intf"
    }
    set oa [get_bd_pins -quiet $a]
    if {$oa eq ""} { set oa [get_bd_ports $a] }
    set ob [get_bd_pins -quiet $b]
    if {$ob eq ""} { set ob [get_bd_ports $b] }
    connect_bd_net $oa $ob
    return "net"
}

# ---------------------------------------------------------------- hardware (JTAG)
proc ::ef::hw_connect {} {
    open_hw_manager -quiet
    if {[current_hw_server -quiet] eq ""} {connect_hw_server -allow_non_jtag}
    refresh_hw_server -quiet
}

# Open the first JTAG target matching the pattern and return it. Right after a reconnect (opening a project closes the
# old connection) the cable is still held for a moment and open_hw_target reports "may be locked": try again.
proc ::ef::hw_open {{pattern *}} {
    ::ef::hw_connect
    set err ""
    for {set i 0} {$i < 5} {incr i} {
        if {$i} {after 1500; catch {refresh_hw_server -quiet}}
        set t [lindex [get_hw_targets -quiet $pattern] 0]
        if {$t eq ""} {set err "no JTAG target found: check the cable, board power and driver"; continue}
        if {[get_property IS_OPENED $t] == 1} {return $t}
        if {![catch {open_hw_target $t} err]} {return $t}
    }
    error "cannot open the JTAG target after 5 tries: $err"
}
