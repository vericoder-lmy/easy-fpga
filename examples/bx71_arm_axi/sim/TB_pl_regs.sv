//=============================================================
// Copyright : easy-fpga / User Project
// Function  : Self-checking test of the generated AXI register block together with pl_demo:
//             random bus delays, write address and data in any order, byte enables, read-only
//             and unknown addresses, multiplier, LED and key
//=============================================================
// Date         Author      Description
// 20261222     Claude      initial
//=============================================================
`timescale 1ns/1ps

module TB_pl_regs;

logic        clk = 0, resetn = 0;
logic [5:0]  awaddr = 0, araddr = 0;
logic        awvalid = 0, wvalid = 0, bready = 0, arvalid = 0, rready = 0;
logic        awready, wready, bvalid, arready, rvalid;
logic [31:0] wdata = 0, rdata;
logic [3:0]  wstrb = 0;
logic [1:0]  bresp, rresp;
wire  [31:0] scratch_o, led_half_o, mul_a_o, mul_b_o, ticks, mul_lo, mul_hi;
wire  [1:0]  led_ctrl_o;
wire         key, led0;
logic        key0_n = 1;
int          errors = 0, checks = 0;

always #10 clk = ~clk;

pl_regs i_pl_regs (.s_axi_aclk(clk), .s_axi_aresetn(resetn),
    .s_axi_awaddr(awaddr), .s_axi_awprot(3'd0), .s_axi_awvalid(awvalid), .s_axi_awready(awready),
    .s_axi_wdata(wdata), .s_axi_wstrb(wstrb), .s_axi_wvalid(wvalid), .s_axi_wready(wready),
    .s_axi_bresp(bresp), .s_axi_bvalid(bvalid), .s_axi_bready(bready),
    .s_axi_araddr(araddr), .s_axi_arprot(3'd0), .s_axi_arvalid(arvalid), .s_axi_arready(arready),
    .s_axi_rdata(rdata), .s_axi_rresp(rresp), .s_axi_rvalid(rvalid), .s_axi_rready(rready),
    .scratch_o(scratch_o), .led_ctrl_o(led_ctrl_o), .led_half_o(led_half_o), .key_i(key), .ticks_i(ticks),
    .mul_a_o(mul_a_o), .mul_b_o(mul_b_o), .mul_lo_i(mul_lo), .mul_hi_i(mul_hi));

pl_demo i_pl_demo (.Clock(clk), .Reset(~resetn), .led_ctrl_i(led_ctrl_o), .led_half_i(led_half_o), .mul_a_i(mul_a_o),
    .mul_b_i(mul_b_o), .key_o(key), .ticks_o(ticks), .mul_lo_o(mul_lo), .mul_hi_o(mul_hi), .key0_n(key0_n), .led0(led0));

localparam ID = 0, SCRATCH = 4, LED_CTRL = 8, LED_HALF = 12, KEY = 16, TICKS = 20, MUL_A = 24, MUL_B = 28, MUL_LO = 32, MUL_HI = 36;

task automatic check(string what, logic [31:0] got, logic [31:0] want);
    checks++;
    if (got !== want) begin
        errors++;
        $display("FAILED %s: got %08x, expected %08x at %0t", what, got, want, $time);
    end
endtask

task automatic wr(input [5:0] a, input [31:0] d, input [3:0] be = 4'hF);
    fork
        begin
            repeat ($urandom_range(0, 3)) @(posedge clk);
            awaddr <= a; awvalid <= 1;
            do @(posedge clk); while (!awready);
            awvalid <= 0;
        end
        begin
            repeat ($urandom_range(0, 3)) @(posedge clk);
            wdata <= d; wstrb <= be; wvalid <= 1;
            do @(posedge clk); while (!wready);
            wvalid <= 0;
        end
        begin
            repeat ($urandom_range(0, 6)) @(posedge clk);
            bready <= 1;
            do @(posedge clk); while (!bvalid);
            bready <= 0;
            check("bresp", bresp, 0);
        end
    join
endtask

task automatic rd(input [5:0] a, output [31:0] d);
    fork
        begin
            repeat ($urandom_range(0, 3)) @(posedge clk);
            araddr <= a; arvalid <= 1;
            do @(posedge clk); while (!arready);
            arvalid <= 0;
        end
        begin
            repeat ($urandom_range(0, 6)) @(posedge clk);
            rready <= 1;
            do @(posedge clk); while (!rvalid);
            d = rdata;
            rready <= 0;
            check("rresp", rresp, 0);
        end
    join
endtask

initial begin
    logic [31:0] d, a, b, model, t0;
    logic [3:0]  be;
    repeat (5) @(posedge clk);
    resetn <= 1;
    repeat (2) @(posedge clk);
    rd(ID, d);        check("id", d, 32'h42583731);
    rd(LED_CTRL, d);  check("led_ctrl reset value", d, 1);
    rd(LED_HALF, d);  check("led_half reset value", d, 24_999_999);
    model = 0;
    repeat (400) begin
        a = $urandom; be = $urandom;
        wr(SCRATCH, a, be);
        for (int i = 0; i < 4; i++) if (be[i]) model[8*i +: 8] = a[8*i +: 8];
        rd(SCRATCH, d); check("scratch with byte enables", d, model);
        check("scratch at the port", scratch_o, model);
    end
    wr(ID, 32'hFFFFFFFF);  rd(ID, d);  check("id cannot be written", d, 32'h42583731);
    wr(60, 32'hFFFFFFFF);  rd(60, d);  check("unknown address", d, 0);
    rd(SCRATCH, d); check("scratch untouched", d, model);
    repeat (200) begin
        a = $urandom; b = $urandom;
        wr(MUL_A, a); wr(MUL_B, b);
        repeat (4) @(posedge clk);
        rd(MUL_LO, d); check("product low", d, 64'(a) * 64'(b));
        rd(MUL_HI, d); check("product high", d, (64'(a) * 64'(b)) >> 32);
    end
    rd(TICKS, t0); repeat (100) @(posedge clk); rd(TICKS, d);
    check("ticks run", (d - t0) >= 100 && (d - t0) < 130, 1);
    rd(KEY, d); check("key released", d, 0);
    #7 key0_n = 0; repeat (5) @(posedge clk); rd(KEY, d); check("key pressed", d, 1);
    wr(LED_CTRL, 0); repeat (3) @(posedge clk); check("LED off", led0, 0);
    wr(LED_CTRL, 1); repeat (3) @(posedge clk); check("LED on", led0, 1);
    wr(LED_HALF, 9); wr(LED_CTRL, 2);
    @(posedge led0); t0 = ticks; @(posedge led0); check("blink period", ticks - t0, 20);
    if (errors == 0) begin
        $display("ALL TESTS PASSED (%0d checks)", checks);
        $finish;
    end
    $fatal(1, "%0d of %0d checks FAILED", errors, checks);
end

initial #5ms $fatal(1, "TIMEOUT FAILED");

endmodule
