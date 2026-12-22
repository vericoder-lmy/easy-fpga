/* easy-fpga flash writer: runs on the ARM, puts a boot image into the QSPI flash.  MIT License.
 *
 * ps_flash loads the image into the DDR over JTAG and describes it in a job block. This program checks the CRC of what
 * arrived, erases only the 64 KB blocks whose content differs, programs them, and compares the whole image with the
 * flash at the end. A write-protected flash is reported and left alone, unless the job allows to lift the protection:
 * then only the volatile copy of the status register is changed and put back at the end. The last line contains PASS
 * or FAIL.
 */
#include "sleep.h"
#include "xil_printf.h"
#include "xparameters.h"
#include "xqspips.h"

#define JOB             ((const volatile u32 *)0x02000000U) /* magic, flash offset, length, CRC-32, unlock */
#define IMAGE           ((const u8 *)0x02000100U)
#define JOB_MAGIC       0x45464C41U

#define CMD_PAGE_WRITE  0x02U
#define CMD_READ        0x03U
#define CMD_STATUS      0x05U
#define CMD_WRITE_EN    0x06U
#define CMD_READ_ID     0x9FU
#define CMD_ERASE_64K   0xD8U
#define CMD_STATUS2     0x35U /* status registers 2 and 3: Winbond and GigaDevice */
#define CMD_STATUS3     0x15U
#define CMD_WRITE_SR2   0x31U
#define CMD_VOLATILE_EN 0x50U /* the next status write is lost at power-off */
#define STATUS_BUSY     0x01U
#define STATUS_WRITE_EN 0x02U
#define STATUS_PROTECT  0x7CU /* SEC, TB, BP2..BP0 */
#define STATUS2_CMP     0x40U /* inverts the protected range: with BP = 0 everything is protected */
#define STATUS3_WPS     0x04U /* individual block locks instead of BP bits */

#define ID_WINBOND      0xEFU
#define ID_GIGADEVICE   0xC8U

#define PAGE_BYTES      256U
#define BLOCK_BYTES     0x10000U
#define MAX_BYTES       0x01000000U /* 24-bit addresses */

static XQspiPs qspi;
static u8 tx[BLOCK_BYTES + 4U];
static u8 rx[BLOCK_BYTES + 4U];

static void stop(const char *why, u32 value)
{
    xil_printf("flash writer: %s (0x%08x) FAIL\r\n", why, value);
    for (;;) {
    }
}

/* read = 0 for everything that carries data to the flash: with a receive buffer the driver sends filler bytes instead */
static void transfer(u32 bytes, u32 read)
{
    const s32 status = XQspiPs_PolledTransfer(&qspi, tx, (read != 0U) ? rx : NULL, bytes);

    if (status != XST_SUCCESS) {
        stop("QSPI transfer error", (u32)status);
    }
}

static void command(u8 cmd, u32 addr, u32 bytes)
{
    tx[0] = cmd;
    tx[1] = (u8)(addr >> 16);
    tx[2] = (u8)(addr >> 8);
    tx[3] = (u8)addr;
    transfer(bytes, ((cmd == CMD_READ) || (cmd == CMD_READ_ID)) ? 1U : 0U);
}

static u8 read_status(u8 cmd)
{
    tx[0] = cmd;
    tx[1] = 0U;
    transfer(2U, 1U);
    return rx[1];
}

static u8 flash_status(void)
{
    return read_status(CMD_STATUS);
}

static void write_status2_volatile(u8 value)
{
    tx[0] = CMD_VOLATILE_EN;
    transfer(1U, 0U);
    tx[0] = CMD_WRITE_SR2;
    tx[1] = value;
    transfer(2U, 0U);
    usleep(100U);
}

static void write_enable(void)
{
    tx[0] = CMD_WRITE_EN;
    transfer(1U, 0U);
    if ((flash_status() & STATUS_WRITE_EN) == 0U) {
        stop("the flash refuses writing, is it write protected?", flash_status());
    }
}

static void wait_ready(u32 max_ms, u32 addr)
{
    u32 us;

    for (us = 0U; us < (max_ms * 1000U); us += 50U) {
        if ((flash_status() & STATUS_BUSY) == 0U) {
            return;
        }
        usleep(50U);
    }
    stop("the flash stays busy at", addr);
}

/* 0: block is equal to the image, 1: it can be programmed without erasing, 2: it must be erased */
static u32 compare_block(u32 addr, const u8 *want, u32 bytes)
{
    u32 result = 0U;
    u32 i;

    command(CMD_READ, addr, bytes + 4U);
    for (i = 0U; i < bytes; i++) {
        if (rx[4U + i] != want[i]) {
            if (rx[4U + i] != 0xFFU) {
                return 2U;
            }
            result = 1U;
        }
    }
    return result;
}

static u32 crc32(const u8 *p, u32 bytes)
{
    u32 crc = 0xFFFFFFFFU;
    u32 bit;

    while (bytes-- != 0U) {
        crc ^= *p++;
        for (bit = 0U; bit < 8U; bit++) {
            crc = (crc >> 1) ^ (((crc & 1U) != 0U) ? 0xEDB88320U : 0U);
        }
    }
    return ~crc;
}

int main(void)
{
    const u32 offset = JOB[1];
    const u32 length = JOB[2];
    XQspiPs_Config *cfg = XQspiPs_LookupConfig(XPAR_XQSPIPS_0_DEVICE_ID);
    u32 size;
    u32 done;
    u32 erased = 0U;
    u32 written = 0U;
    u32 kept = 0U;
    u8 maker;
    u8 status1;
    u8 status2 = 0U;
    u8 status3 = 0U;
    u32 unlocked = 0U;

    xil_printf("\r\nflash writer: %d bytes to offset 0x%08x\r\n", length, offset);
    if ((JOB[0] != JOB_MAGIC) || (length == 0U) || ((offset % BLOCK_BYTES) != 0U)) {
        stop("bad job", JOB[0]);
    }
    if (crc32(IMAGE, length) != JOB[3]) {
        stop("the image was damaged on its way over JTAG, nothing written", crc32(IMAGE, length));
    }
    if ((cfg == NULL) || (XQspiPs_CfgInitialize(&qspi, cfg, cfg->BaseAddress) != XST_SUCCESS)) {
        stop("QSPI driver init", 0U);
    }
    XQspiPs_SetOptions(&qspi, XQSPIPS_MANUAL_START_OPTION | XQSPIPS_FORCE_SSELECT_OPTION | XQSPIPS_HOLD_B_DRIVE_OPTION);
    XQspiPs_SetClkPrescaler(&qspi, XQSPIPS_CLK_PRESCALE_8);
    XQspiPs_SetSlaveSelect(&qspi);

    command(CMD_READ_ID, 0U, 4U);
    maker = rx[1];
    size = ((rx[3] >= 0x10U) && (rx[3] <= 0x18U)) ? (1U << rx[3]) : 0U;
    xil_printf("flash ID %02x %02x %02x, %d KB\r\n", rx[1], rx[2], rx[3], size >> 10);
    if ((size == 0U) || (size > MAX_BYTES)) {
        stop("unknown flash or larger than 16 MB, nothing written", rx[3]);
    }
    if ((offset + length) > size) {
        stop("the image does not fit", size);
    }

    status1 = flash_status();
    if ((maker == ID_WINBOND) || (maker == ID_GIGADEVICE)) {
        status2 = read_status(CMD_STATUS2);
    }
    if (maker == ID_WINBOND) {
        status3 = read_status(CMD_STATUS3);
    }
    if (((status1 & STATUS_PROTECT) != 0U) || ((status2 & STATUS2_CMP) != 0U) || ((status3 & STATUS3_WPS) != 0U)) {
        xil_printf("the flash is write-protected, status registers %02x %02x %02x\r\n", status1, status2, status3);
        if (JOB[4] == 0U) {
            stop("nothing written, write-protected", status2);
        }
        if (((status1 & STATUS_PROTECT) != 0U) || ((status3 & STATUS3_WPS) != 0U)) {
            stop("nothing written, this kind of protection must be removed by hand", status1);
        }
        write_status2_volatile((u8)(status2 & ~STATUS2_CMP));
        if (read_status(CMD_STATUS2) != (u8)(status2 & ~STATUS2_CMP)) {
            stop("nothing written, the protection cannot be lifted", read_status(CMD_STATUS2));
        }
        unlocked = 1U;
        xil_printf("protection lifted until it is restored at the end or the power goes off\r\n");
    }

    for (done = 0U; done < length; done += BLOCK_BYTES) {
        const u32 bytes = ((length - done) < BLOCK_BYTES) ? (length - done) : BLOCK_BYTES;
        const u32 state = compare_block(offset + done, &IMAGE[done], bytes);
        u32 page;

        if (state == 0U) {
            kept++;
            continue;
        }
        if (state == 2U) {
            write_enable();
            command(CMD_ERASE_64K, offset + done, 4U);
            wait_ready(4000U, offset + done);
            erased++;
        }
        for (page = 0U; page < bytes; page += PAGE_BYTES) {
            const u32 n = ((bytes - page) < PAGE_BYTES) ? (bytes - page) : PAGE_BYTES;
            u32 i;

            write_enable();
            for (i = 0U; i < n; i++) {
                tx[4U + i] = IMAGE[done + page + i];
            }
            command(CMD_PAGE_WRITE, offset + done + page, n + 4U);
            wait_ready(50U, offset + done + page);
        }
        written++;
        if ((written % 16U) == 0U) {
            xil_printf("  %d KB\r\n", (done + bytes) >> 10);
        }
    }
    xil_printf("%d blocks written, %d erased before, %d already correct\r\n", written, erased, kept);

    for (done = 0U; done < length; done += BLOCK_BYTES) {
        const u32 bytes = ((length - done) < BLOCK_BYTES) ? (length - done) : BLOCK_BYTES;

        if (compare_block(offset + done, &IMAGE[done], bytes) != 0U) {
            u32 i = 0U;

            while (rx[4U + i] == IMAGE[done + i]) {
                i++;
            }
            xil_printf("wanted %02x, the flash holds %02x\r\n", IMAGE[done + i], rx[4U + i]);
            stop("the flash differs from the image at", offset + done + i);
        }
    }
    if (unlocked != 0U) {
        write_status2_volatile(status2);
        xil_printf("write protection restored, status register 2 = %02x\r\n", read_status(CMD_STATUS2));
    }
    xil_printf("all %d bytes read back and compared\r\nflash writer: PASS\r\n", length);
    for (;;) {
    }
}
