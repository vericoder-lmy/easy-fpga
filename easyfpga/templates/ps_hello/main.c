/* easy-fpga PS example: hello world and DDR check on the ARM Cortex-A9 (bare metal).  MIT License.
 *
 * The program itself is linked into DDR, so the first line on the UART already proves that the clocks, the DDR
 * controller and the UART pins are configured correctly.  The rest of the DDR is then written and read back twice.
 * The last line of the check is "PS TEST PASS" or "PS TEST FAIL", which ps_run uses for its verdict.
 */
#include "sleep.h"
#include "xil_cache.h"
#include "xil_io.h"
#include "xil_printf.h"
#include "xparameters.h"
#include "xtime_l.h"

#define SLCR_BOOT_MODE  0xF800025CU
#define SLCR_PSS_IDCODE 0xF8000530U

#define DDR_TEST_BASE   0x01000000U /* 16 MB: above this program, its heap and its stacks */
#define DDR_TEST_END    XPAR_PS7_DDR_0_S_AXI_HIGHADDR
#define MAX_REPORTS     8U

static u32 ms_since(XTime start)
{
    XTime now;

    XTime_GetTime(&now);
    return (u32)((now - start) / (COUNTS_PER_SECOND / 1000U));
}

/* Write a pattern that depends on the address, push it out of the caches, read it back. Returns the error count. */
static u32 ddr_pass(u32 invert)
{
    volatile u32 *const base = (volatile u32 *)DDR_TEST_BASE;
    const u32 words = (DDR_TEST_END - DDR_TEST_BASE + 1U) / 4U;
    u32 errors = 0U;
    u32 i;

    for (i = 0U; i < words; i++) {
        base[i] = (u32)&base[i] ^ invert;
    }
    Xil_DCacheFlush(); /* write back and invalidate: the read below really comes from the DDR chip */
    for (i = 0U; i < words; i++) {
        const u32 want = (u32)&base[i] ^ invert;
        const u32 got = base[i];

        if (got != want) {
            if (errors < MAX_REPORTS) {
                xil_printf("  DDR error at 0x%08x: wrote 0x%08x, read 0x%08x\r\n", (u32)&base[i], want, got);
            }
            errors++;
        }
    }
    return errors;
}

int main(void)
{
    static const char *const boot_names[8] = {"JTAG", "QSPI", "NOR", "?", "NAND", "SD", "MMC", "?"};
    XTime start;
    u32 errors;
    u32 seconds = 0U;

    /* BOOT_MODE[2:0] is latched from the boot switch at power-on */
    const u32 boot = Xil_In32(SLCR_BOOT_MODE) & 0x7U;

    xil_printf("\r\n\r\nHello World from the ARM Cortex-A9!\r\n");
    xil_printf("IDCODE 0x%08x, CPU %d MHz, DDR up to 0x%08x, boot switch: %s (0x%x)\r\n",
               Xil_In32(SLCR_PSS_IDCODE), XPAR_CPU_CORTEXA9_0_CPU_CLK_FREQ_HZ / 1000000, DDR_TEST_END,
               boot_names[boot], boot);

    XTime_GetTime(&start);
    errors = ddr_pass(0x00000000U);
    errors += ddr_pass(0xFFFFFFFFU);
    xil_printf("DDR: %d MB written and read back twice in %d ms, %d errors\r\n",
               (DDR_TEST_END - DDR_TEST_BASE + 1U) >> 20, ms_since(start), errors);
    xil_printf(errors == 0U ? "PS TEST PASS\r\n" : "PS TEST FAIL\r\n");

    for (;;) {
        sleep(1);
        seconds++;
        xil_printf("ARM alive, %d s\r\n", seconds);
    }
}
