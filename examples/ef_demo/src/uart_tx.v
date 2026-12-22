// 8N1 UART transmitter
module uart_tx #(parameter integer CLKS_PER_BIT = 1302) (
    input  wire       clk,
    input  wire       rst,
    input  wire       start,
    input  wire [7:0] data,
    output reg        tx,
    output wire       busy
);
    localparam [1:0] IDLE = 2'd0, START = 2'd1, DATA = 2'd2, STOP = 2'd3;
    reg [1:0]  state = IDLE;
    reg [15:0] cnt   = 0;
    reg [2:0]  bitn  = 0;
    reg [7:0]  sh    = 0;
    assign busy = (state != IDLE);

    always @(posedge clk) begin
        if (rst) begin
            state <= IDLE; tx <= 1'b1; cnt <= 0; bitn <= 0; sh <= 0;
        end else begin
            case (state)
                IDLE: begin
                    tx <= 1'b1;
                    if (start) begin sh <= data; cnt <= 0; state <= START; end
                end
                START: begin
                    tx <= 1'b0;
                    if (cnt == CLKS_PER_BIT - 1) begin cnt <= 0; bitn <= 0; state <= DATA; end
                    else cnt <= cnt + 1;
                end
                DATA: begin
                    tx <= sh[bitn];
                    if (cnt == CLKS_PER_BIT - 1) begin
                        cnt <= 0;
                        if (bitn == 3'd7) state <= STOP; else bitn <= bitn + 1;
                    end else cnt <= cnt + 1;
                end
                STOP: begin
                    tx <= 1'b1;
                    if (cnt == CLKS_PER_BIT - 1) begin cnt <= 0; state <= IDLE; end
                    else cnt <= cnt + 1;
                end
            endcase
        end
    end
endmodule
