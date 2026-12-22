# easy-fpga GUI hook (MIT License)
# Sourced from Vivado_init.tcl by `easy-fpga gui-hook install`.
# Starts the bridge automatically when Vivado runs in GUI mode, so the AI can
# drive the very project you have open (you see every change live).
if {![info exists ::env(EASYFPGA_MANAGED)]} {
    set ef_mode ""
    catch {set ef_mode $::rdi::mode}
    if {$ef_mode eq "gui"} {
        set ::ef_here [file dirname [file normalize [info script]]]
        if {[catch {
            source [file join $::ef_here ef_server.tcl]
            source [file join $::ef_here ef_lib.tcl]
            ::ef::start
        } ef_err]} {
            puts "easy-fpga: GUI bridge not started: $ef_err"
        }
    }
}
