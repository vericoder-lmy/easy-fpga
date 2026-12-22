// y = a*b + c*d (32-bit).  PIPE=0: everything in ONE clock cycle (fails at 150 MHz).
// PIPE=1: input regs + 4 register stages after each multiplier, which Vivado
// absorbs into the DSP48 cascade (AREG/BREG/MREG/PREG) -> closes timing easily.
module mac_unit #(parameter integer PIPE = 0) (
    input  wire        clk,
    input  wire [31:0] a, b, c, d,
    output reg  [31:0] y
);
    generate
        if (PIPE == 0) begin : g_comb
            always @(posedge clk) y <= a * b + c * d;
        end else begin : g_pipe
            reg [31:0] a1, b1, c1, d1;
            reg [31:0] m1, m1_d1, m1_d2, m1_d3;
            reg [31:0] m2, m2_d1, m2_d2, m2_d3;
            always @(posedge clk) begin
                a1 <= a; b1 <= b; c1 <= c; d1 <= d;
                m1 <= a1 * b1;  m1_d1 <= m1;  m1_d2 <= m1_d1;  m1_d3 <= m1_d2;
                m2 <= c1 * d1;  m2_d1 <= m2;  m2_d2 <= m2_d1;  m2_d3 <= m2_d2;
                y  <= m1_d3 + m2_d3;
            end
        end
    endgenerate
endmodule
