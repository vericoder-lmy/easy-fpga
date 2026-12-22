# ARM + PL 示例（BX71-V3，XC7Z020）

ARM（裸机 C 程序）通过 AXI 读写 PL 里的寄存器：控制 LED、读按键、用 PL 里的乘法器做运算，并把检查结果打印到串口。

| 文件 | 内容 |
|---|---|
| `registers.json` | 寄存器表，`ps_axi_regs` 用它生成 `src/pl_regs.v` 和 `sw/include/pl_regs.h` |
| `src/fpga_top.v` | 顶层，只做连线 |
| `src/others/pl_demo.v` | PL 逻辑：LED、按键同步、计数器、32 x 32 位乘法器 |
| `sim/TB_pl_regs.sv` | 自检仿真：随机总线延时、字节使能、只读和空地址、乘法 |
| `sw/axi_test/src/main.c` | ARM 程序 |

一条命令从空工程做到比特流和 .elf，加 `--run` 会下载到板子上运行（不写 Flash）：

```powershell
python tests\hw_bx71_axi.py --run
```

用工具一步步做的顺序：`project_create` → `ps_create` → `ps_axi_regs` → 写 PL 代码 → `board_apply` → `run_implementation` → `ps_export(bitstream=True)` → `ps_app_build("axi_test")` → `ps_run("axi_test", confirm=True)`。

程序同时输出到两个串口（115200 8N1）：板上 USB 口的 PS 串口（UART1），以及经过 PL 引到 M19 / M20 的 UART0。运行后在串口里发 `0`、`1`、`2` 可以让 LED 熄灭、常亮、闪烁。

真板输出：

```
ARM <-> PL over AXI, registers at 0x40000000
ID register      0x42583731, 0 errors
Byte, read-only  0 errors
Write + read     10000 x, 0 errors
Multiply in PL   10000 x, 0 errors
PL clock         49.999 MHz
One read takes   320 ns
PS TEST PASS
```
