# easy-fpga managed session entry point (MIT License)
# usage: vivado -mode batch -source ef_batch.tcl -tclargs <infofile> <token> <logfile>
set ::ef_here [file dirname [file normalize [info script]]]
source [file join $::ef_here ef_server.tcl]
source [file join $::ef_here ef_lib.tcl]
foreach {ef_infofile ef_token ef_logfile} $argv break
::ef::start -token $ef_token -infofile $ef_infofile -logfile $ef_logfile -mode managed
vwait ::ef::forever
::ef::stop
exit
