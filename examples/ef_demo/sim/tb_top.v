`timescale 1ns/1ps
// System-level testbench (needs the clk_wiz / FIFO IP simulation models -> project-mode sim).
module tb_top;
    reg clk = 0, btn_rst = 1;
    wire [3:0] led;
    wire uart_tx;
    ef_demo_top #(.MAC_PIPE(1), .TX_INTERVAL(2000)) dut (
        .clk(clk), .btn_rst(btn_rst), .led(led), .uart_tx(uart_tx));
    always #5 clk = ~clk;   // 100 MHz

    initial begin
        #200 btn_rst = 0;
        fork : wait_lock
            begin wait (dut.locked === 1'b1); $display("MMCM locked at %0t", $time); disable wait_lock; end
            begin #100000; $display("FAIL: MMCM never locked"); $finish; end
        join
        fork : wait_tx
            begin @(negedge uart_tx); $display("UART start bit at %0t", $time); disable wait_tx; end
            begin #400000; $display("FAIL: no UART activity"); $finish; end
        join
        $display("PASS: clock wizard locked, LFSR->FIFO->UART datapath alive");
        $finish;
    end
endmodule
