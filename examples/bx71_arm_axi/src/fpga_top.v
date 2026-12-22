//=============================================================
// Copyright : easy-fpga / User Project
// Function  : Top level of the bx71_arm_axi example: the ARM (block design ps_sys)
//             and the PL logic, connected through the register ports. Pure interconnect.
//=============================================================
// Date         Author      Description
// 20261222     Claude      initial
//=============================================================
`timescale 1ns/1ps

module fpga_top (
    // PS: fixed pins of the chip
    inout       [14:0]  DDR_addr            ,
    inout       [2:0]   DDR_ba              ,
    inout               DDR_cas_n           ,
    inout               DDR_ck_n            ,
    inout               DDR_ck_p            ,
    inout               DDR_cke             ,
    inout               DDR_cs_n            ,
    inout       [3:0]   DDR_dm              ,
    inout       [31:0]  DDR_dq              ,
    inout       [3:0]   DDR_dqs_n           ,
    inout       [3:0]   DDR_dqs_p           ,
    inout               DDR_odt             ,
    inout               DDR_ras_n           ,
    inout               DDR_reset_n         ,
    inout               DDR_we_n            ,
    inout               FIXED_IO_ddr_vrn    ,
    inout               FIXED_IO_ddr_vrp    ,
    inout       [53:0]  FIXED_IO_mio        ,
    inout               FIXED_IO_ps_clk     ,
    inout               FIXED_IO_ps_porb    ,
    inout               FIXED_IO_ps_srstb   ,
    // PL
    input               key0_n              , // push button, active low
    output              led0                , // LED, active high
    input               uart_rx             , // UART0 of the PS on the PL serial port
    output              uart_tx
);

//=============================================================
// SIGNAL DEFINE
//=============================================================
wire          pl_clk        ; // 50 MHz, FCLK_CLK0
wire          pl_resetn     ;
wire          pl_reset      ;
wire [31:0]   scratch       ; // only read back by the ARM
wire [1:0]    led_ctrl      ;
wire [31:0]   led_half      ;
wire          key           ;
wire [31:0]   ticks         ;
wire [31:0]   mul_a         ;
wire [31:0]   mul_b         ;
wire [31:0]   mul_lo        ;
wire [31:0]   mul_hi        ;

assign pl_reset = ~pl_resetn;

//=============================================================
// Submodule Instantiations
//=============================================================
ps_sys_wrapper i_ps_sys_wrapper (
    .DDR_addr           ( DDR_addr          ),
    .DDR_ba             ( DDR_ba            ),
    .DDR_cas_n          ( DDR_cas_n         ),
    .DDR_ck_n           ( DDR_ck_n          ),
    .DDR_ck_p           ( DDR_ck_p          ),
    .DDR_cke            ( DDR_cke           ),
    .DDR_cs_n           ( DDR_cs_n          ),
    .DDR_dm             ( DDR_dm            ),
    .DDR_dq             ( DDR_dq            ),
    .DDR_dqs_n          ( DDR_dqs_n         ),
    .DDR_dqs_p          ( DDR_dqs_p         ),
    .DDR_odt            ( DDR_odt           ),
    .DDR_ras_n          ( DDR_ras_n         ),
    .DDR_reset_n        ( DDR_reset_n       ),
    .DDR_we_n           ( DDR_we_n          ),
    .FIXED_IO_ddr_vrn   ( FIXED_IO_ddr_vrn  ),
    .FIXED_IO_ddr_vrp   ( FIXED_IO_ddr_vrp  ),
    .FIXED_IO_mio       ( FIXED_IO_mio      ),
    .FIXED_IO_ps_clk    ( FIXED_IO_ps_clk   ),
    .FIXED_IO_ps_porb   ( FIXED_IO_ps_porb  ),
    .FIXED_IO_ps_srstb  ( FIXED_IO_ps_srstb ),
    .uart0_rxd          ( uart_rx           ),
    .uart0_txd          ( uart_tx           ),
    .pl_clk             ( pl_clk            ),
    .pl_resetn          ( pl_resetn         ),
    .scratch_o          ( scratch[31:0]     ),
    .led_ctrl_o         ( led_ctrl[1:0]     ),
    .led_half_o         ( led_half[31:0]    ),
    .key_i              ( key               ),
    .ticks_i            ( ticks[31:0]       ),
    .mul_a_o            ( mul_a[31:0]       ),
    .mul_b_o            ( mul_b[31:0]       ),
    .mul_lo_i           ( mul_lo[31:0]      ),
    .mul_hi_i           ( mul_hi[31:0]      )
);

pl_demo i_pl_demo (
    .Clock              ( pl_clk            ),
    .Reset              ( pl_reset          ),
    .led_ctrl_i         ( led_ctrl[1:0]     ),
    .led_half_i         ( led_half[31:0]    ),
    .mul_a_i            ( mul_a[31:0]       ),
    .mul_b_i            ( mul_b[31:0]       ),
    .key_o              ( key               ),
    .ticks_o            ( ticks[31:0]       ),
    .mul_lo_o           ( mul_lo[31:0]      ),
    .mul_hi_o           ( mul_hi[31:0]      ),
    .key0_n             ( key0_n            ),
    .led0               ( led0              )
);

endmodule
