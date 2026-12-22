//=============================================================
// Copyright : easy-fpga / User Project
// Function  : Logic behind the ARM registers of the bx71_arm_axi example:
//             LED control, key synchroniser, free-running counter and a
//             32 x 32 bit multiplier (3 clocks)
//=============================================================
// Date         Author      Description
// 20261222     Claude      initial
//=============================================================
`timescale 1ns/1ps

module pl_demo (
    input               Clock           , // pl_clk, FCLK_CLK0 of the PS
    input               Reset           , // active high
    // registers written by the ARM
    input       [1:0]   led_ctrl_i      , // bit 0: LED on, bit 1: blink instead
    input       [31:0]  led_half_i      , // half blink period in clocks, minus 1
    input       [31:0]  mul_a_i         ,
    input       [31:0]  mul_b_i         ,
    // registers read by the ARM
    output reg          key_o           , // 1: key pressed
    output reg  [31:0]  ticks_o         , // clock counter
    output      [31:0]  mul_lo_o        ,
    output      [31:0]  mul_hi_o        ,
    // board
    input               key0_n          , // push button, active low
    output reg          led0              // LED, active high
);

//=============================================================
// PARAMETER DEFINE
//=============================================================
localparam SIM_D = 1'b1;

//=============================================================
// SIGNAL DEFINE
//=============================================================
(* ASYNC_REG = "TRUE" *) reg key_n_d1; // key synchroniser
(* ASYNC_REG = "TRUE" *) reg key_n_d2;
reg  [31:0]   blink_cnt     ;
reg           blink_state   ;
reg  [31:0]   mul_a_d1      ;
reg  [31:0]   mul_b_d1      ;
reg  [63:0]   mul_d2        ;
reg  [63:0]   mul_d3        ;

//=============================================================
// BLOCK DESCRIPTION
//=============================================================
// key: two flip-flops against metastability -- BEGIN
always @ (posedge Clock or posedge Reset)
begin
    if(Reset == 1'b1) begin
        key_n_d1 <= #SIM_D 1'b1;
        key_n_d2 <= #SIM_D 1'b1;
        key_o    <= #SIM_D 1'b0;
    end
    else begin
        key_n_d1 <= #SIM_D key0_n;
        key_n_d2 <= #SIM_D key_n_d1;
        key_o    <= #SIM_D ~key_n_d2;
    end
end
// key -- END

// free-running counter: lets the ARM measure the PL clock -- BEGIN
always @ (posedge Clock or posedge Reset)
begin
    if(Reset == 1'b1) begin
        ticks_o[31:0] <= #SIM_D 32'd0;
    end
    else begin
        ticks_o[31:0] <= #SIM_D ticks_o[31:0] + 32'd1;
    end
end
// free-running counter -- END

// LED: steady or blinking -- BEGIN
always @ (posedge Clock or posedge Reset)
begin
    if(Reset == 1'b1) begin
        blink_cnt[31:0] <= #SIM_D 32'd0;
        blink_state     <= #SIM_D 1'b0;
        led0            <= #SIM_D 1'b0;
    end
    else begin
        if(blink_cnt[31:0] >= led_half_i[31:0]) begin
            blink_cnt[31:0] <= #SIM_D 32'd0;
            blink_state     <= #SIM_D ~blink_state;
        end
        else begin
            blink_cnt[31:0] <= #SIM_D blink_cnt[31:0] + 32'd1;
        end
        led0 <= #SIM_D (led_ctrl_i[1] == 1'b1) ? blink_state : led_ctrl_i[0];
    end
end
// LED -- END

// multiplier, registered at the input and twice at the output so that DSP blocks can use it -- BEGIN
always @ (posedge Clock)
begin
    mul_a_d1[31:0] <= #SIM_D mul_a_i[31:0];
    mul_b_d1[31:0] <= #SIM_D mul_b_i[31:0];
    mul_d2[63:0]   <= #SIM_D mul_a_d1[31:0] * mul_b_d1[31:0];
    mul_d3[63:0]   <= #SIM_D mul_d2[63:0];
end

assign mul_lo_o[31:0] = mul_d3[31:0];
assign mul_hi_o[31:0] = mul_d3[63:32];
// multiplier -- END

endmodule
