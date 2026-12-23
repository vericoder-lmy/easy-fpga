/* easy-fpga PS example: the ARM reads and writes registers in the PL over AXI (bare metal).  MIT License.
 *
 * pl_regs.h is generated together with the Verilog of the register block, so both always have the same addresses.
 * The program tests the registers, prints "PS TEST PASS" or "PS TEST FAIL" for ps_run, and then prints one status line
 * per second.  Characters received on the UART control the LED through the PL: 0 = off, 1 = on, 2 = blink.
 */
#include "pl_regs.h"
#include "sleep.h"
#include "xil_io.h"
#include "xil_printf.h"
#include "xparameters.h"
#include "xtime_l.h"
#include "xuartps_hw.h"

#define ROUNDS     10000U
#define ID_VALUE   0x42583731U /* ASCII "BX71" */
#define UNKNOWN    0x03CU      /* inside the block, but no register */

/* Every serial port that the hardware has. UART0 leaves the PS through the PL (EMIO), UART1 through MIO pins. */
static const u32 uarts[] = {
#ifdef XPAR_PS7_UART_1_BASEADDR
    XPAR_PS7_UART_1_BASEADDR,
#endif
#ifdef XPAR_PS7_UART_0_BASEADDR
    XPAR_PS7_UART_0_BASEADDR,
#endif
};
#define UART_COUNT (sizeof(uarts) / sizeof(uarts[0]))

/* xil_printf calls this function for every character; this version replaces the one of the BSP. */
void outbyte(char c)
{
    u32 i;

    for (i = 0U; i < UART_COUNT; i++) {
        XUartPs_SendByte(uarts[i], (u8)c);
    }
}

static u32 random32(void)
{
    static u32 x = 2463534242U;

    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    return x;
}

static u32 expect(const char *what, u32 got, u32 want)
{
    if (got == want) {
        return 0U;
    }
    xil_printf("  %s: read 0x%08x, expected 0x%08x\r\n", what, got, want);
    return 1U;
}

static u32 test_single_registers(void)
{
    u32 errors = 0U;

    pl_regs_write(PL_REGS_SCRATCH, 0x11223344U);
    Xil_Out8(PL_REGS_BASE + PL_REGS_SCRATCH + 1U, 0xAAU); /* one byte only: uses the byte enables of the bus */
    errors += expect("byte write", pl_regs_read(PL_REGS_SCRATCH), 0x1122AA44U);
    Xil_Out16(PL_REGS_BASE + PL_REGS_SCRATCH + 2U, 0x5566U);
    errors += expect("half word write", pl_regs_read(PL_REGS_SCRATCH), 0x5566AA44U);
    pl_regs_write(PL_REGS_ID, 0U);
    errors += expect("read-only register", pl_regs_read(PL_REGS_ID), ID_VALUE);
    pl_regs_write(UNKNOWN, 0xFFFFFFFFU);
    errors += expect("unknown address", pl_regs_read(UNKNOWN), 0U);
    errors += expect("scratch after all that", pl_regs_read(PL_REGS_SCRATCH), 0x5566AA44U);
    return errors;
}

static u32 test_random_writes(void)
{
    u32 errors = 0U;
    u32 i;

    for (i = 0U; (i < ROUNDS) && (errors < 8U); i++) {
        const u32 value = random32();

        pl_regs_write(PL_REGS_SCRATCH, value);
        errors += expect("scratch", pl_regs_read(PL_REGS_SCRATCH), value);
    }
    return errors;
}

/* The multiplier needs 4 clocks; the bus access that reads the product takes longer than that. */
static u32 test_multiplier(void)
{
    u32 errors = 0U;
    u32 i;

    for (i = 0U; (i < ROUNDS) && (errors < 8U); i++) {
        const u32 a = random32();
        const u32 b = random32();
        const u64 want = (u64)a * b;

        pl_regs_write(PL_REGS_MUL_A, a);
        pl_regs_write(PL_REGS_MUL_B, b);
        errors += expect("product low", pl_regs_read(PL_REGS_MUL_LO), (u32)want);
        errors += expect("product high", pl_regs_read(PL_REGS_MUL_HI), (u32)(want >> 32));
    }
    return errors;
}

/* PL clock in kHz: the counter in the PL against the timer of the ARM, over 0.5 s */
static u32 pl_clock_khz(void)
{
    XTime t0;
    XTime t1;
    u32 ticks;

    XTime_GetTime(&t0);
    ticks = pl_regs_read(PL_REGS_TICKS);
    usleep(500000U);
    XTime_GetTime(&t1);
    ticks = pl_regs_read(PL_REGS_TICKS) - ticks;
    return (u32)(((u64)ticks * (COUNTS_PER_SECOND / 1000U)) / (t1 - t0));
}

static u32 read_time_ns(void)
{
    XTime t0;
    XTime t1;
    u32 i;

    XTime_GetTime(&t0);
    for (i = 0U; i < ROUNDS; i++) {
        (void)pl_regs_read(PL_REGS_TICKS);
    }
    XTime_GetTime(&t1);
    return (u32)(((t1 - t0) * 1000U) / (COUNTS_PER_SECOND / 1000000U) / ROUNDS);
}

static void poll_commands(void)
{
    static const char *const names[3] = {"off", "on", "blinks"};
    u32 i;

    for (i = 0U; i < UART_COUNT; i++) {
        while (XUartPs_IsReceiveData(uarts[i])) {
            const u32 c = (Xil_In32(uarts[i] + XUARTPS_FIFO_OFFSET) & 0xFFU) - (u32)'0';

            if (c <= 2U) {
                pl_regs_write(PL_REGS_LED_CTRL, c);
                xil_printf("command %d: LED %s\r\n", c, names[c]);
            }
        }
    }
}

int main(void)
{
    u32 errors = 0U;
    u32 n;
    u32 khz;
    u32 seconds = 0U;
    u64 product;

    xil_printf("\r\n\r\nARM <-> PL over AXI, registers at 0x%08x\r\n", PL_REGS_BASE);
    n = expect("ID", pl_regs_read(PL_REGS_ID), ID_VALUE);
    n += expect("reset value of led_ctrl", pl_regs_read(PL_REGS_LED_CTRL), 1U);
    xil_printf("ID register      0x%08x, %d errors\r\n", pl_regs_read(PL_REGS_ID), n);
    errors += n;
    n = test_single_registers();
    xil_printf("Byte, read-only  %d errors\r\n", n);
    errors += n;
    n = test_random_writes();
    xil_printf("Write + read     %d x, %d errors\r\n", ROUNDS, n);
    errors += n;
    n = test_multiplier();
    xil_printf("Multiply in PL   %d x, %d errors\r\n", ROUNDS, n);
    errors += n;
    khz = pl_clock_khz();
    n = ((khz > 49900U) && (khz < 50100U)) ? 0U : 1U;
    xil_printf("PL clock         %d.%03d MHz\r\n", khz / 1000U, khz % 1000U);
    errors += n;
    xil_printf("One read takes   %d ns\r\n", read_time_ns());
    xil_printf(errors == 0U ? "PS TEST PASS\r\n" : "PS TEST FAIL\r\n");

    pl_regs_write(PL_REGS_LED_CTRL, 2U); /* blink, the period is set by led_half */
    for (;;) {
        for (n = 0U; n < 50U; n++) {
            usleep(20000U);
            poll_commands();
        }
        seconds++;
        pl_regs_write(PL_REGS_MUL_A, seconds);
        pl_regs_write(PL_REGS_MUL_B, 1000003U);
        product = ((u64)pl_regs_read(PL_REGS_MUL_HI) << 32) | pl_regs_read(PL_REGS_MUL_LO);
        /* xil_printf cannot print 64 bits, and the product passes 32 bits after an hour: millions, then the last 6 digits */
        xil_printf("%4d s  ticks 0x%08x  PL: %d x 1000003 = %d%06d  key %s\r\n", seconds, pl_regs_read(PL_REGS_TICKS), seconds,
                   (u32)(product / 1000000U), (u32)(product % 1000000U), (pl_regs_read(PL_REGS_KEY) != 0U) ? "pressed" : "up");
    }
}
