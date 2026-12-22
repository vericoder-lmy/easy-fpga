`timescale 1ns/1ps
// Self-checking testbench: decodes the serial line and compares every byte.
module tb_uart_tx;
    localparam integer CPB = 8;          // clocks per bit (fast simulation)
    localparam integer BIT = CPB * 10;   // ns per bit with a 10 ns clock
    reg clk = 0, rst = 1, start = 0;
    reg [7:0] data = 0;
    wire tx, busy;
    uart_tx #(.CLKS_PER_BIT(CPB)) dut (.clk(clk), .rst(rst), .start(start), .data(data), .tx(tx), .busy(busy));
    always #5 clk = ~clk;

    reg [7:0] vec [0:2];
    reg [7:0] rx;
    integer i, k, errors = 0;
    initial begin
        vec[0] = 8'hA5; vec[1] = 8'h3C; vec[2] = 8'hFF;
        repeat (4) @(posedge clk);
        rst <= 0;
        for (k = 0; k < 3; k = k + 1) begin
            @(posedge clk) begin data <= vec[k]; start <= 1; end
            @(posedge clk) start <= 0;
            @(negedge tx);
            #(BIT / 2);
            if (tx !== 1'b0) begin $display("FAIL: start bit of byte %0d", k); errors = errors + 1; end
            for (i = 0; i < 8; i = i + 1) begin #(BIT); rx[i] = tx; end
            #(BIT);
            if (tx !== 1'b1) begin $display("FAIL: stop bit of byte %0d", k); errors = errors + 1; end
            if (rx !== vec[k]) begin
                $display("FAIL: byte %0d got %h expected %h", k, rx, vec[k]); errors = errors + 1;
            end else
                $display("byte %0d ok: %h", k, rx);
            wait (!busy);
        end
        if (errors == 0) $display("PASS: uart_tx sent 3 bytes correctly");
        else             $display("FAIL: %0d errors", errors);
        $finish;
    end
    initial begin #200000; $display("FAIL: timeout"); $finish; end
endmodule
