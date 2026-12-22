// easy-fpga demo top (Digilent Arty A7-35T pinout, xc7a35tcsg324-1)
//   100 MHz board clock -> clk_wiz_0 (150 MHz) -> LFSR -> FIFO (fifo_generator_0)
//   -> checksum -> UART TX, plus a 2x32x32 multiply-accumulate unit (MAC_PIPE
//   selects the un-pipelined version that FAILS timing or the pipelined one).
module ef_demo_top #(
    parameter integer MAC_PIPE    = 0,
    parameter integer TX_INTERVAL = 15000000   // cycles between UART bytes (0.1 s @ 150 MHz)
)(
    input  wire       clk,       // 100 MHz
    input  wire       btn_rst,   // BTN0, active high, asynchronous
    output wire [3:0] led,
    output wire       uart_tx
);
    // ---------------- clocking
    wire clk_sys, locked;
    clk_wiz_0 u_clk (
        .clk_in1 (clk),
        .reset   (btn_rst),
        .clk_out1(clk_sys),
        .locked  (locked)
    );

    // ---------------- reset synchronizer (released 3 cycles after lock)
    reg [2:0] rst_sr = 3'b111;
    always @(posedge clk_sys or negedge locked)
        if (!locked) rst_sr <= 3'b111;
        else         rst_sr <= {rst_sr[1:0], 1'b0};
    wire rst = rst_sr[2];

    // ---------------- producer: LFSR -> FIFO
    wire [7:0] rnd;
    wire       full, empty;
    wire [7:0] dout;
    wire       rd_en = !empty && !rst;
    lfsr8 u_lfsr (.clk(clk_sys), .rst(rst), .en(!full), .q(rnd));

    fifo_generator_0 u_fifo (
        .clk  (clk_sys),
        .srst (rst),
        .din  (rnd),
        .wr_en(!full && !rst),
        .rd_en(rd_en),
        .dout (dout),
        .full (full),
        .empty(empty)
    );

    // ---------------- consumer: checksum
    reg [7:0] csum = 8'd0;
    always @(posedge clk_sys)
        if (rst)        csum <= 8'd0;
        else if (rd_en) csum <= csum + dout;

    // ---------------- arithmetic load
    reg [31:0] a = 0, b = 0, c = 0, d = 0;
    always @(posedge clk_sys) begin
        a <= {a[23:0], rnd};
        b <= {b[23:0], dout};
        c <= a ^ {4{csum}};
        d <= b + 32'h9E3779B9;
    end
    wire [31:0] y;
    mac_unit #(.PIPE(MAC_PIPE)) u_mac (.clk(clk_sys), .a(a), .b(b), .c(c), .d(d), .y(y));

    // ---------------- UART: send checksum periodically
    reg [31:0] tick = 0;
    reg        tx_start = 1'b0;
    always @(posedge clk_sys)
        if (rst) begin
            tick <= 0; tx_start <= 1'b0;
        end else begin
            tx_start <= 1'b0;
            if (tick == TX_INTERVAL - 1) begin tick <= 0; tx_start <= 1'b1; end
            else tick <= tick + 1;
        end
    wire tx_busy;
    uart_tx #(.CLKS_PER_BIT(1302)) u_tx (    // 150 MHz / 115200 baud
        .clk(clk_sys), .rst(rst),
        .start(tx_start && !tx_busy), .data(csum ^ y[7:0] ^ y[31:24]),
        .tx(uart_tx), .busy(tx_busy)
    );

    // ---------------- LEDs
    reg [26:0] hb = 0;
    always @(posedge clk_sys) hb <= hb + 1;
    assign led = {hb[26], locked, ^y, csum[0]};
endmodule
