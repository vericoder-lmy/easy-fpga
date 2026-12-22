# =============================================================================
# easy-fpga : Vivado bridge server                         (MIT License)
#
# Runs INSIDE Vivado (GUI or batch).  Opens a localhost-only TCP listener that
# accepts Tcl scripts from the easy-fpga MCP server and returns JSON results.
#
# Protocol "EF1" (length-prefixed, so scripts may contain any characters):
#   request : "EF1 <id> <KIND> <nbytes>\n" + <nbytes of UTF-8 payload>
#             KIND = AUTH (payload = token) | EVAL (payload = Tcl) | PING
#   response: "EF1 <id> <OK|ERR> <nbytes>\n" + <nbytes of UTF-8 JSON>
#
# Security: binds 127.0.0.1 only, rejects non-loopback peers, and every
# connection must AUTH with a random token first (token is written to the
# session info file in the user's profile, readable only by that user).
#
# Compatible with the Tcl 8.5 interpreter embedded in Vivado.
# =============================================================================

namespace eval ::ef {
    variable proto 1
    variable srv ""
    variable port 0
    variable token ""
    variable logfile ""
    variable infofile ""
    variable mode "unknown"
    variable busy 0
    variable forever 0
    variable buf
    variable authed
    array set buf {}
    array set authed {}
}

# ---------------------------------------------------------------- JSON helpers
proc ::ef::jstr {s} {
    set s [string map [list "\\" "\\\\" "\"" "\\\"" "\n" "\\n" "\r" "\\r" "\t" "\\t"] $s]
    regsub -all {[\x00-\x1f]} $s {} s
    return "\"$s\""
}
proc ::ef::jobj {args} {
    set parts {}
    foreach {k v} $args { lappend parts "[::ef::jstr $k]:$v" }
    return "\{[join $parts ,]\}"
}
proc ::ef::jarr {items} { return "\[[join $items ,]\]" }
proc ::ef::jbool {b} { if {$b} {return true}; return false }
proc ::ef::jnum {v} {
    if {[regexp {^-?[0-9]+(\.[0-9]+)?([eE][-+]?[0-9]+)?$} $v]} { return $v }
    return [::ef::jstr $v]
}
proc ::ef::jstrlist {l} {
    set o {}
    foreach x $l { lappend o [::ef::jstr $x] }
    return [::ef::jarr $o]
}

# ---------------------------------------------------------------- misc
proc ::ef::home {} {
    if {[info exists ::env(EASYFPGA_HOME)]} { return [file normalize $::env(EASYFPGA_HOME)] }
    if {$::tcl_platform(platform) eq "windows" && [info exists ::env(USERPROFILE)]} {
        return [file normalize [file join $::env(USERPROFILE) .easyfpga]]
    }
    return [file normalize [file join ~ .easyfpga]]
}
proc ::ef::gen_token {} {
    expr {srand(([clock clicks] ^ ([pid] << 12)) & 0x7fffffff)}
    set t ""
    for {set i 0} {$i < 40} {incr i} { append t [format %x [expr {int(rand()*16)}]] }
    return $t
}
proc ::ef::vivado_version {} {
    set v "unknown"
    catch {set v [version -short]}
    return $v
}

# ---------------------------------------------------------------- log capture
proc ::ef::log_size {} {
    variable logfile
    if {$logfile eq "" || ![file exists $logfile]} { return -1 }
    return [file size $logfile]
}
proc ::ef::log_delta {pos} {
    variable logfile
    if {$pos < 0 || $logfile eq "" || ![file exists $logfile]} { return {} }
    set data ""
    if {[catch {
        set fp [open $logfile r]
        seek $fp $pos
        set data [read $fp]
        close $fp
    }]} { return {} }
    set out {}
    foreach line [split $data "\n"] {
        if {[regexp {^(ERROR|CRITICAL WARNING|WARNING):} $line]} {
            # board-store chatter (dozens of lines per open_project) and exact repeats would push real messages out
            if {[string match {*\[Board 49-26\]*} $line]} { continue }
            set line [string range [string trimright $line] 0 500]
            if {[info exists seen($line)]} { continue }
            set seen($line) 1
            lappend out $line
        }
    }
    if {[llength $out] > 80} { set out [lrange $out end-79 end] }
    return $out
}
proc ::ef::msg_counts {} {
    set r {}
    foreach sev {ERROR {CRITICAL WARNING} WARNING} {
        set n 0
        catch {set n [get_msg_config -count -severity $sev]}
        lappend r $n
    }
    return $r
}

# ---------------------------------------------------------------- evaluation
proc ::ef::do_eval {script} {
    set c0 [::ef::msg_counts]
    set lp [::ef::log_size]
    set t0 [clock milliseconds]
    set code [catch {uplevel #0 $script} result opts]
    set ms [expr {[clock milliseconds] - $t0}]
    set c1 [::ef::msg_counts]
    set ein ""
    if {$code == 1} {
        catch {set ein [string range [dict get $opts -errorinfo] 0 4000]}
    }
    set d {}
    foreach a $c0 b $c1 { lappend d [expr {$b - $a}] }
    set ok [expr {$code == 0 || $code == 2}]
    return [::ef::jobj ok [::ef::jbool $ok] code $code \
        result [::ef::jstr $result] errorinfo [::ef::jstr $ein] ms $ms \
        new_errors [lindex $d 0] new_critical [lindex $d 1] new_warnings [lindex $d 2] \
        messages [::ef::jstrlist [::ef::log_delta $lp]]]
}

proc ::ef::hello {} {
    set proj ""
    catch {set proj [get_property DIRECTORY [current_project -quiet]]/[current_project -quiet]}
    set libv ""
    if {[info exists ::ef::lib_version]} { set libv $::ef::lib_version }
    return [::ef::jobj proto $::ef::proto pid [pid] mode [::ef::jstr $::ef::mode] \
        vivado [::ef::jstr [::ef::vivado_version]] project [::ef::jstr $proj] \
        lib_version [::ef::jstr $libv] logfile [::ef::jstr $::ef::logfile] \
        tcl [::ef::jstr [info patchlevel]]]
}

# ---------------------------------------------------------------- networking
proc ::ef::reply {sock id status json} {
    set bytes [encoding convertto utf-8 $json]
    if {[catch {
        puts -nonewline $sock "EF1 $id $status [string length $bytes]\n"
        puts -nonewline $sock $bytes
        flush $sock
    }]} { ::ef::drop $sock }
}
proc ::ef::drop {sock} {
    variable buf
    variable authed
    catch {unset buf($sock)}
    catch {unset authed($sock)}
    catch {close $sock}
}
proc ::ef::accept {sock addr cport} {
    variable buf
    variable authed
    if {$addr ne "127.0.0.1" && $addr ne "::1"} { catch {close $sock}; return }
    fconfigure $sock -translation binary -blocking 0 -buffering full
    set buf($sock) ""
    set authed($sock) 0
    fileevent $sock readable [list ::ef::on_read $sock]
}
proc ::ef::on_read {sock} {
    variable buf
    if {[catch {read $sock} data]} { ::ef::drop $sock; return }
    if {$data eq "" && [eof $sock]} { ::ef::drop $sock; return }
    append buf($sock) $data
    if {[string length $buf($sock)] > 134217728} { ::ef::drop $sock; return }
    while {[info exists buf($sock)] && [::ef::next_frame $sock]} {}
}
proc ::ef::next_frame {sock} {
    variable buf
    set b $buf($sock)
    set nl [string first "\n" $b]
    if {$nl < 0} { return 0 }
    set hdr [string range $b 0 [expr {$nl - 1}]]
    if {[llength $hdr] != 4 || [lindex $hdr 0] ne "EF1" || ![string is integer -strict [lindex $hdr 3]]} {
        ::ef::reply $sock 0 ERR [::ef::jobj error [::ef::jstr "bad frame header"]]
        ::ef::drop $sock
        return 0
    }
    foreach {magic id kind len} $hdr break
    if {[string length $b] < $nl + 1 + $len} { return 0 }
    set payload [string range $b [expr {$nl + 1}] [expr {$nl + $len}]]
    set buf($sock) [string range $b [expr {$nl + 1 + $len}] end]
    ::ef::dispatch $sock $id $kind [encoding convertfrom utf-8 $payload]
    return 1
}
proc ::ef::dispatch {sock id kind payload} {
    variable authed
    variable token
    variable busy
    switch -- $kind {
        AUTH {
            if {$payload eq $token} {
                set authed($sock) 1
                ::ef::reply $sock $id OK [::ef::hello]
            } else {
                ::ef::reply $sock $id ERR [::ef::jobj error [::ef::jstr "authentication failed"]]
                ::ef::drop $sock
            }
        }
        PING {
            if {!$authed($sock)} { ::ef::reply $sock $id ERR [::ef::jobj error [::ef::jstr "not authenticated"]]; return }
            ::ef::reply $sock $id OK [::ef::hello]
        }
        EVAL {
            if {!$authed($sock)} { ::ef::reply $sock $id ERR [::ef::jobj error [::ef::jstr "not authenticated"]]; return }
            if {$busy} { ::ef::reply $sock $id ERR [::ef::jobj error [::ef::jstr "busy: another command is still running in Vivado"]]; return }
            set busy 1
            set r [::ef::do_eval $payload]
            set busy 0
            ::ef::reply $sock $id OK $r
        }
        default {
            ::ef::reply $sock $id ERR [::ef::jobj error [::ef::jstr "unknown request kind $kind"]]
        }
    }
}

# ---------------------------------------------------------------- lifecycle
proc ::ef::start {args} {
    variable srv
    variable port
    variable token
    variable infofile
    variable logfile
    variable mode
    array set o {-port 0 -token "" -infofile "" -logfile "" -mode ""}
    array set o $args
    if {$srv ne ""} { catch {close $srv}; set srv "" }
    set token $o(-token)
    if {$token eq ""} { set token [::ef::gen_token] }
    if {$o(-logfile) ne ""} {
        set logfile [file normalize $o(-logfile)]
    } elseif {$logfile eq "" && [file exists [file join [pwd] vivado.log]]} {
        set logfile [file normalize [file join [pwd] vivado.log]]
    }
    set mode $o(-mode)
    if {$mode eq ""} { set mode "gui"; catch {set mode $::rdi::mode} }
    set srv [socket -server ::ef::accept -myaddr 127.0.0.1 $o(-port)]
    set port [lindex [fconfigure $srv -sockname] 2]
    set infofile $o(-infofile)
    if {$infofile eq ""} {
        set infofile [file join [::ef::home] sessions "vivado-[pid].json"]
    }
    file mkdir [file dirname $infofile]
    set info [::ef::jobj proto $::ef::proto port $port token [::ef::jstr $token] pid [pid] \
        mode [::ef::jstr $mode] vivado [::ef::jstr [::ef::vivado_version]] \
        logfile [::ef::jstr $logfile] cwd [::ef::jstr [pwd]] started [clock seconds]]
    set tmp "$infofile.tmp"
    set fp [open $tmp w]
    fconfigure $fp -encoding utf-8
    puts -nonewline $fp $info
    close $fp
    file rename -force $tmp $infofile
    puts "easy-fpga: bridge listening on 127.0.0.1:$port (mode=$mode)"
    return $port
}
proc ::ef::stop {} {
    variable srv
    variable infofile
    if {$srv ne ""} { catch {close $srv}; set srv "" }
    if {$infofile ne ""} { catch {file delete -force $infofile} }
    return "stopped"
}
proc ::ef::shutdown {} {
    # used by managed (batch) sessions: reply first, then leave the event loop
    after 300 {set ::ef::forever 1}
    return "shutting down"
}
