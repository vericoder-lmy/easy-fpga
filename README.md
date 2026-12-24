# easy-fpga

**从设计、仿真、烧录到调试，让你的 AI Agent 替你操作 Vivado 完成 FPGA 开发。开源、免费、本机运行（MIT 协议）。**

*Open-source MCP server that lets AI agents drive AMD/Xilinx Vivado: RTL, simulation, IP, constraints, timing closure, bitstream, on-board test.*

## 安装：把这段话直接发给 AI 即可

点代码块右上角的复制按钮，粘贴给你正在用的 AI（Claude Code、Cursor、Codex、Antigravity 等能在本机执行命令的 AI），它会自己下载、安装并测试。

```text
请在这台电脑上帮我安装 easy-fpga，并确认它能用。
它是一个开源的 MCP 服务器，装好以后，你就可以直接操作 Vivado 做 FPGA 开发。
项目地址：https://github.com/vericoder-lmy/easy-fpga

请直接动手完成下面的步骤，不要只告诉我怎么做。需要联网或写文件的权限时，向我申请。

1. 检查条件
   需要 64 位 Windows 10 / 11，并且你能在这台电脑上执行命令；不满足就停下来告诉我原因。
   Vivado 要事先装好，但不用你去找，安装程序会自动找到它。
   不需要安装 Python，也不需要管理员权限。

2. 下载并解压
   从项目的 Releases 下载安装包（约 23 MB）：
   https://github.com/vericoder-lmy/easy-fpga/releases/latest/download/easy-fpga-windows.zip
   放到一个新建的空文件夹，例如 %TEMP%\easy-fpga-setup，完整解压，得到 easy-fpga 文件夹。
   下载失败就告诉我检查网络或代理，不要改用其他来源的文件。

3. 安装
   进入解压出来的 easy-fpga 文件夹，执行：
   ./python/python.exe -X utf8 installer.py install --quiet
   退出码 0 表示成功。它会做这几件事：
   - 把程序放到 %LOCALAPPDATA%\Programs\easy-fpga
   - 找到 Vivado，并接到本机已有的 Claude Code、Claude Desktop、Cursor、Codex、Antigravity
   - 在 Vivado_init.tcl 末尾加一小段，让以后打开的 Vivado 窗口自动接入
   如果提示 easy-fpga 正在被 AI 客户端使用，说明以前装过。不要强行结束进程，
   请告诉我：先完全退出 AI 客户端，再双击解压文件夹里的“安装.bat”完成更新。

4. 确认你自己也接上了
   如果你所在的 AI 客户端不在上面的名单里，读取安装文件夹里的 mcp.json，
   把其中的 easy-fpga 这一项加到你的 MCP 设置里，保留原有的其他项。

5. 测试
   执行 %LOCALAPPDATA%\Programs\easy-fpga\easy-fpga.cmd doctor --live
   它会在后台启动一次 Vivado，第一次可能比较慢，请把命令超时设为 5 分钟以上。
   输出里有 echo test: 42，就说明已经连通 Vivado。
   如果显示 no Vivado found，问我 Vivado 装在哪里，然后执行（路径换成我给你的）：
   %LOCALAPPDATA%\Programs\easy-fpga\easy-fpga.cmd config --vivado "D:\Xilinx\Vivado\2022.1"
   再重新测试一次。

6. 告诉我结果
   - 装在哪里、用的是哪个版本的 Vivado、接到了哪些 AI 客户端、测试是否通过
   - 有失败的步骤就贴出原始报错，不要当作成功
   - 提醒我：退出并重新打开 AI 客户端，然后说“用 easy-fpga 检查一下 Vivado 的状态”
   - 以后想卸载：Windows 设置 → 应用 → easy-fpga

注意：不要改动 Vivado 的安装文件、我的工程和其他 MCP 设置；安装过程中不要连接或烧录开发板。
```

想自己动手装，见下文[手动安装](#手动安装)。

---

![easy-fpga 宣传片动态预览](docs/images/preview.webp)

以上是宣传片的动态预览。完整视频（74 秒，720p，带配乐）：[**下载 MP4（12.7 MB）**](https://github.com/vericoder-lmy/easy-fpga/raw/main/docs/video/easy-fpga.mp4)

![AI 直接连上 Vivado](docs/images/connect.jpg)

让 Claude Code / Cursor / Codex / Claude Desktop 等 AI 通过 MCP 直接驱动 Vivado，
从写 RTL、仿真、调用 IP、写约束，到综合、实现、时序收敛、出 bitstream、烧录，全流程自动化。

- 无 License Key、无功能分级、无联网验证，全部源码可读可改
- 80 个结构化工具 + 不设限的 `run_tcl`
- 所有结果以 **JSON 数据** 返回（不是让 AI 去读几百行报告），错误精确到 `文件:行号`

---

## 它能做什么

| | |
|---|---|
| ![模块连线](docs/images/block-design.jpg) | ![电路原理图](docs/images/schematic.jpg) |
| **模块，它来连**：创建 Block Design，加 IP、连线、分配地址 | **电路，看得见**：原理图由真实网表绘制 |
| ![仿真波形](docs/images/simulation.jpg) | ![布局布线](docs/images/routing.jpg) |
| **仿真，先跑一遍**：自动判定 PASS / FAIL，并列出没测到的模块和信号 | **布线，落进芯片**：实现、时序诊断、策略探索 |
| ![上板测试](docs/images/board-test.jpg) | ![实测数据](docs/images/numbers.jpg) |
| **上板，它自己测**：下载、串口验收、ILA 抓波形 | **从一句话，到板上跑通**：测试条件见下文"编译耗时"和"验收测试" |

### ARM 端（Zynq-7000 PS）

| | |
|---|---|
| ![ARM 和 PL 的连线](docs/images/ps-axi.jpg) | ![ARM 程序的串口输出](docs/images/arm-serial.jpg) |
| **ARM 和逻辑，它来接**：一张寄存器表，自动生成 AXI 从机、连线、地址和 C 头文件 | **板上跑，看结果**：BX71 真板的串口输出，ARM 写读 PL 寄存器 1 万次、调用 PL 乘法器 1 万次，0 错误 |
| ![PS 接线图](docs/images/ps-block-design.jpg) | ![PS 内部配置](docs/images/ps-config.jpg) |
| **PS 接线图**：工具在 Vivado 里建好的 Block Design | **PS 配置**：外设、时钟、DDR 按板卡档案设置，打勾的是已启用的外设 |

用法见下文 [ARM（PS）程序](#armps程序从空工程到串口输出)。

### 配套的串口调试助手 XCOM Studio

| | |
|---|---|
| ![寄存器实时监测](docs/images/serial-registers.jpg) | ![实时波形](docs/images/serial-waveform.jpg) |
| **寄存器，实时看**：896 个 32 位寄存器连续轮询，按位改写，一键自检 | **看波形**：串口数据直接画成多通道曲线 |

[**下载 XCOM-Studio.exe（Windows，免安装，41.5 MB）**](https://github.com/vericoder-lmy/easy-fpga/releases/latest/download/XCOM-Studio.exe)，使用方法见下文[寄存器访问与串口助手](#寄存器访问与串口助手)。FPGA 端的串口调试模块暂时不公开。

画面取自项目较早一版的宣传片。Vivado 和串口助手的界面是真实截图，串口助手的数据来自真实开发板 BX71（包括 ARM 的输出）；"AI 助手"对话框是示意图。

---

## 架构

```
AI 客户端 (Claude Code / Cursor / Codex)
     │ MCP (stdio)
     ▼
easy-fpga MCP server (Python)
  ├─ ops/          80 个工具：工程/文件/板卡/IP/BD/约束/流程/分析/仿真/上板/ILA/ARM
  ├─ boards/       板卡档案（引脚、时钟、电平标准），自带 BX71-V3
  ├─ arm.py        Zynq-7000 的 ARM 程序：BSP、gcc 编译、JTAG 下载脚本
  ├─ coverage.py   仿真覆盖：哪些模块没仿真过、哪些信号从未翻转
  ├─ analysis.py   报告解析 + 时序诊断引擎
  ├─ hdl.py        独立 xvlog/xelab/xsim：秒级语法检查与可超时仿真
  └─ bridge.py     会话管理：GUI 附着 / 托管无头 Vivado / 崩溃自愈
     │ EF1 协议：长度前缀帧 + Token 认证，仅 127.0.0.1
     ▼
Vivado 内的 ef_server.tcl + ef_lib.tcl（结构化查询库，自动热更新）
```

## 手动安装

不想自己装的话，把开头[那段话](#安装把这段话直接发给-ai-即可)发给 AI 就行。

需要：Windows 10 / 11、已经装好的 Vivado、一个支持 MCP 的 AI 客户端。

### 方法一：安装包（推荐，不用装 Python）

1. 下载 [**easy-fpga-windows.zip**（23 MB）](https://github.com/vericoder-lmy/easy-fpga/releases/latest/download/easy-fpga-windows.zip)，把整个压缩包解压
2. 双击 `安装.bat`，按回车。它会自动找到 Vivado，并接到本机的 Claude Code、Claude Desktop、Cursor、Codex、Antigravity。Windows 提示"未知发布者"时，点"更多信息" → "仍要运行"
3. 退出并重新打开 AI 客户端，对它说：**用 easy-fpga 检查一下 Vivado 的状态**

不需要管理员权限，不改 Vivado 本身。它具体改了什么、怎么更新和卸载，见压缩包里的 `使用说明.txt`；卸载在 Windows 设置 → 应用 → easy-fpga。
其他 AI 客户端：把安装文件夹里 `mcp.json` 的内容粘贴到它的 MCP 设置里。

### 方法二：从源码安装

```powershell
git clone https://github.com/vericoder-lmy/easy-fpga.git
cd easy-fpga
python -m pip install -U pip
python -m pip install -e ".[serial]"       # 依赖 mcp、anyio；serial 用于串口自测
easy-fpga doctor --live                 # 自动找到 Vivado 并做一次实机连通测试
easy-fpga install-mcp --client claude   # 注册到 Claude Code（也支持 antigravity / cursor / codex / claude-desktop）
easy-fpga install-skill                 # 安装 Claude Code 使用指南（可选）
easy-fpga gui-hook install              # 可选：之后打开的 Vivado GUI 自动接入，AI 的操作实时可见
```

需要 Python 3.10 以上。如果 `pip install -U pip` 报 `SSLEOFError`：Python 自带的旧版 pip 和系统代理不兼容，先关掉代理完成这一步，之后可以再打开。
安装包由 `python packaging\windows\build.py` 生成：官方免安装版 Python + 本仓库的源码 + 锁定版本的依赖库；`python packaging\windows\test_installer.py --live` 在隔离的用户目录里测试安装、更新和卸载。

Vivado 自动探测：`EASYFPGA_VIVADO` 环境变量 → `easy-fpga config --vivado <路径>` → PATH →
各盘 `Xilinx/Vivado/*`、`Software/Xilinx/Vivado/*` 等常见位置 → 开始菜单里的 Vivado 快捷方式，默认取最新版本。

## 两种会话模式

| 模式 | 说明 |
|---|---|
| **gui** | 附着到你打开的 Vivado GUI（需 `gui-hook install`，或在 Tcl Console 执行 `source <easy-fpga>/easyfpga/tcl/ef_gui_hook.tcl`）。AI 改的就是你眼前的工程 |
| **managed** | easy-fpga 自己拉起无头 Vivado（batch 模式），约 12 秒就绪；进程崩溃或被杀会自动重启并重新打开工程 |

`auto`（默认）：优先附着 GUI，没有就启动托管会话。可用环境变量 `EASYFPGA_MODE=gui|managed|auto` 指定。

## 工具一览

| 类别 | 工具 |
|---|---|
| 会话 | `vivado_status` `vivado_connect` `vivado_restart` `run_tcl` |
| 工程 | `part_search` `project_create` `project_open` `project_close` `project_info` |
| 文件 | `file_write`（写入并自动加入工程、秒级 lint） `file_read` `files_add` `files_remove` `files_move`（移动/改名，保持工程关系） `files_list` `set_top` `project_export`（导出可重建工程的脚本） |
| 板卡 | `board_list` `board_info` `board_apply`（按板上信号名绑定引脚） `board_import`（从厂家引脚表或 XDC 导入） |
| 检查 | `hdl_lint` `elaborate_design`（端口表 + 层次） |
| 快照 | `snapshot_create` `snapshot_list` `snapshot_restore` |
| IP | `ip_search` `ip_describe` `ip_create`（返回例化模板 + 端口表） `ip_configure` `ip_template` `ip_list` `ip_upgrade` `ip_remove` |
| Block Design | `bd_create` `bd_open` `bd_add_cell` `bd_add_port` `bd_connect` `bd_make_external` `bd_automation` `bd_info` `bd_finalize` |
| 约束 | `xdc_set`（幂等写入） `xdc_remove` `xdc_show` `pin_lookup` `constraints_audit` |
| 流程 | `run_synthesis` `run_implementation` `run_bitstream` `run_status` `run_cancel` `run_messages` `strategy_list` `strategy_explore` `build_all` |
| 分析 | `timing_summary` `timing_paths`（带诊断） `cdc_report` `utilization` `power_report` `drc_report` `methodology_report` |
| 仿真 | `sim_run`（`coverage=True` 报告没测到的模块和信号） |
| 上板 | `hw_targets` `hw_program` `serial_ports` `serial_test` `hw_verify`（下载 + 串口验收，一个结论）；下载必须 `confirm=True` |
| 片上抓波形 | `ila_insert`（不改 RTL） `ila_capture` `ila_remove` |
| ARM（Zynq-7000） | `ps_create`（按板卡档案配置 PS 和 DDR） `ps_axi_regs`（ARM 读写 PL 的寄存器） `ps_export` `ps_app_build`（编译 C 程序） `ps_run`（JTAG 运行 + 串口判定，必须 `confirm=True`） `ps_boot_image`（生成 BOOT.BIN） `ps_flash`（写入 QSPI Flash，必须 `confirm=True`） |

## 上板闭环

```
build_all(effort="quick") ─→ hw_verify(下载 + 串口验收) ─→ 通过
        ▲                            │ 不通过
        └── 改 RTL、补仿真 ◀── ila_insert / ila_capture 看板上真实信号
```

串口验收的写法就是一行一条 `"发送 => 期望回复"`，例如 `["rd 0 => 55AA0002", "wr 8 3 => OK"]`；
也可以直接跑工程里自己的 Python 测试脚本（退出码 0 为通过）。比特流比源码旧时会拒绝下载，避免拿旧版本验收。

## ARM（PS）程序：从空工程到串口输出

```
project_create(board="bx71-v3") → ps_create("bx71-v3") → ps_export() → ps_app_build() → ps_run(confirm=True)
```

- **配置不靠猜**：晶振、DDR 型号和位宽、Bank 电压、各外设的 MIO 都写在板卡档案的 `ps` 段里，取自原理图。
- **PL 为空时不需要综合**：导出硬件描述后直接编译 C 程序。需要 PL 逻辑时用 `ps_export(bitstream=True)`，下载时会先配置 PL。
- **C 代码放在 `<工程>/sw/<程序名>/src`**；没有代码时自动放入一个示例（Hello World + 整片 DDR 读写检查）。编译错误带文件和行号。
- **结论自动判定**：程序打印 `PASS` / `FAIL`，或者用 `expect=[...]` 指定要等到的文字。程序卡死时，结果会指出停在哪个函数、哪一行。
- `ps_run` 会复位 ARM，PL 里原来的设计也会被清掉；不写 Flash 和 SD 卡，断电后不保留。

**ARM 读写 PL（AXI 寄存器）**：给 `ps_axi_regs` 一张表，它生成 AXI4-Lite 从机（Verilog）、接到 PS、分配地址，并写出 C 头文件，Verilog 和 C 用的地址不会对不上。

```python
ps_axi_regs([
    {"name": "led_ctrl", "access": "rw", "width": 2, "reset": 1},   # ARM 写，PL 得到端口 led_ctrl_o
    {"name": "key",      "access": "ro", "width": 1},               # PL 给端口 key_i，ARM 读
    {"name": "id",       "access": "ro", "value": 0x42583731},      # 常数
], name="pl_regs")
```

```c
#include "pl_regs.h"
pl_regs_write(PL_REGS_LED_CTRL, 2);
if (pl_regs_read(PL_REGS_KEY)) { ... }
```

在顶层例化 `<BD 名>_wrapper`，寄存器就是它的端口，全部属于时钟 `pl_clk`；其他时钟域的信号要先同步。改了表再调用一次即可更新。完整例子在 [examples/bx71_arm_axi](examples/bx71_arm_axi)：BX71 真板上 ARM 随机写读 1 万次、用 PL 乘法器算 1 万次，都是 0 错误；50 MHz 下 ARM 读一次寄存器约 320 ns。

**上电自动运行**：`ps_boot_image()` 把启动程序、bit 和 C 程序打包成 `BOOT.BIN`，再用 `ps_flash(confirm=True)` 写入 QSPI Flash，或者拷到 FAT32 格式的 SD 卡。`ps_flash` 不要求把启动开关拨回 JTAG 档；它先核对数据，只擦写有变化的块，写完逐字节回读。Flash 有写保护时会停下来报告，加 `unlock=True` 才临时解除，写完恢复。启动开关在 QSPI 档时，还会让板子复位，检查它能不能自己启动。

目前支持 Zynq-7000 的裸机程序（核 0），需要安装同版本的 Vitis。QSPI Flash 只在 16 MB 的 W25Q128 上实测过；SD 卡启动还没有实测。大文件经 JTAG 下载时，BX71 的板载下载器出现过传输错误，工具会发现并自动降速重试，不会带着错误数据写 Flash；如果一直失败，给板子断电再上电（实测之后恢复正常）。

## 寄存器访问与串口助手

`tools/xcom-studio`（XCOM Studio）是独立的桌面程序（Python + PySide6），不装 Vivado 也能用。它通过串口读写 FPGA 里的寄存器，也能当普通串口终端和波形工具。

> **说明**：FPGA 端的串口调试模块（工程 `uart_reg_debug`）**暂时不公开**，本仓库只提供上位机。没有它也可以用内置的虚拟串口体验全部功能；如果你自己的 FPGA 设计实现了下面的命令格式，也能直接接上使用。

### 启动

Windows 上可以直接从 [Releases](https://github.com/vericoder-lmy/easy-fpga/releases/latest) 下载 `XCOM-Studio.exe`，双击运行，不需要 Python。从源码运行：

```powershell
cd tools\xcom-studio
pip install -r requirements.txt
python main.py
```

1. 左侧选择串口和波特率（演示工程用 115200，8N1），点"打开串口"。
2. 没有硬件时，串口选 `[SIM] FPGA 寄存器总线模拟器`；想看波形就选 `[SIM] 多通道传感器波形模拟`。
3. 顶部切换视图：终端视图、终端 + 波形分屏、波形全屏、FPGA 寄存器。

### 寄存器访问命令

在终端里每行发一条命令，以回车换行（CRLF）结尾。地址和数据都是十六进制，寄存器为 32 位，地址按 4 字节对齐。

| 发送 | 回复 | 含义 |
|---|---|---|
| `rd 0` | `55AA0002` | 读寄存器，返回 8 位十六进制 |
| `wr 400 11220002` | `OK` | 写寄存器 |
| `rd 400` | `11220002` | 读回刚写的值 |
| `rd E00` | `ERR_RD_TIMEOUT` | 该地址没有寄存器应答 |
| `wr 402 1` | `ERR_ADDR_ALIGN` | 地址没有按 4 字节对齐 |
| `rd 1000` | `ERR_ADDR_RANGE` | 地址超出范围 |
| `abc 400 1` | `ERR_CMD` | 命令写错了 |

演示设计的地址分配：

| 地址 | 用途 |
|---|---|
| `0x000` | ID（只读） |
| `0x004` | 暂存寄存器（读写） |
| `0x008` | LED 控制（读写）：`0` 心跳，`3` 常亮 |
| `0x00C` | 运行状态（只读），高 16 位是运行秒数 |
| `0x010` | 硬件配置（只读） |
| `0x014 ~ 0xDFC` | 通用寄存器（读写） |
| `0xE00 ~ 0xFFC` | 空地址，用来验证读超时 |

### 在"FPGA 寄存器"视图里操作

- **实时监测**：选好范围（当前视野 / 当前 CS 块 / 全部 896 个 / 仅 ★ 关注列表）和刷新间隔，点"开始连续监控"。数值一变就高亮并标 `CHANGED`。
- **改整个寄存器**：双击表格里的十六进制值直接写入，或选中一行，在下方输入框填值后点"写入"。
- **按位改**：选中一行，点下方 32 个位按钮翻转 0 / 1，再点"写入"。如果这个寄存器正在连续监控，请先点"停止监控"，否则下一次刷新会覆盖还没写入的改动。
- **关注列表**：点行首的 ☆ 加入关注，之后可以只刷新这几个寄存器，速度更快。
- **一键自检**：自动读 ID 和硬件配置，验证多个区域的读写，以及空地址的超时应答，共 9 项。
- **导出**：点"CSV"保存当前寄存器快照。

### 实时波形

FPGA 或单片机按行打印数值，波形视图就会自动识别并画图，支持这几种格式：

```
sin:-12.34,tri:5.06,temp:45.61      名称:数值，名称即通道名
1.23, 4.56, -7.89                   纯数字，自动命名 CH1、CH2、CH3
d:1.2,3.4,5.6                       VOFA+ FireWater 格式
```

看波形前先点一次"清空"：之前收到的寄存器回复如果全是数字（例如 `11223344`），也会被当成一路波形，把量程撑大。

终端、预设指令、CRC 校验、文件发送等其他功能见 [tools/xcom-studio/README.md](tools/xcom-studio/README.md)。

## 编译耗时（实测）

工程 `uart_reg_debug`（约 1150 LUT，XC7Z020，Vivado 2022.1，Windows），从综合到生成 bitstream：

| 方式 | 耗时 | WNS |
|---|---|---|
| 工程流程，默认策略 | 120～126 s | 12.6 ns |
| `effort="quick"`：在已启动的会话内完成 | 约 54 s | 12.4 ns |

两种方式交替各测 2 次，可用内存约 40 GB。内存紧张时会慢很多：同一台机器只剩几 GB 可用时，默认流程约 205 s，`quick` 110～135 s。
`quick` 适合上板试验；最终版本请用默认的 `effort="default"`。Vivado 在 Windows 上默认只用 2 个线程，easy-fpga 按空闲内存提高到最多 8 个；
对这种小设计实测没有变化，大设计是否变快尚未实测。

## 内存不足时

Vivado 会启动多个子进程，内存不够时子进程一启动就崩溃，而报错往往毫不相干（例如 `Failed to load feature 'core'`），甚至一直卡住。easy-fpga 会：
- 按空闲内存决定并行数和线程数；插入 ILA 时只用 1 个线程（实测 Vivado 进程合计峰值 5.9 GB；2 个或 8 个线程时把约 9 GB 空闲内存几乎用完）
- 内存明显不够时拒绝启动，并列出占内存最多的程序
- 子进程崩溃后运行卡住 3 分钟就自动结束，并在结果的 `diagnosis` 里说明是进程崩溃，不是设计有错

`easy-fpga doctor` 可以查看当前可用内存。

## 设计亮点

1. **时序诊断引擎**：`timing_paths` 不只给 slack。每条违例路径会给出这些数据：
   - 逻辑级数、逻辑/布线延迟占比、时钟偏斜、最大扇出网络、路径上的原语类型
   - 按优先级排序的修复建议（流水线、DSP/BRAM 内部寄存器、扇出复制、跨时钟域约束、IOB、实现策略）
   - 能直接用的 XDC
2. **并行策略探索**：`strategy_explore` 同时跑多种实现策略，按 WNS/TNS 排名，`adopt_best=True` 时采用最优结果，以后的构建也沿用这个策略。
3. **带质量门禁的一键流程**：`build_all` 依次执行 lint → 仿真 → 综合 → 约束审计 → 实现 → bitstream → 时序 → 资源/功耗 → 待审阅清单，在第一个失败的环节停下并给出原因，最后写出 Markdown 报告。
   待审阅清单汇总严重警告、DRC 和方法学告警并附处理建议：时序达标不等于设计没有隐患。
   仿真 PASS 也不等于都测过：没被仿真的模块、从未变化的信号会一并列出。
4. **秒级反馈**：每次 `file_write` 都用 xvlog/xvhdl 独立做语法检查，约 2～5 秒；仿真在独立进程里跑，挂死的 testbench 超时会被杀掉，不会卡住 Vivado。
5. **测试结论自动判定**：testbench 打印 PASS/FAIL（或使用 `$error`/`$fatal`），`sim_run` 自动给出 pass/fail/timeout。含 IP 的系统级仿真用 Vivado 生成的脚本跑，同样可超时终止。
6. **幂等约束**：`xdc_set` 按 管脚/时钟/端口 生成带标记的块；重复设置会替换，不会重复写入；手写行一律不动。
7. **约束审计**：在 bitstream 失败之前就报告缺 PACKAGE_PIN/IOSTANDARD、管脚冲突、无时钟或无约束的端点、缺 I/O 延迟、不安全的跨时钟域。
8. **可追溯**：AI 的每条修改命令都按时间记录到 `<工程>/.easyfpga/journal.tcl`。它是审计日志，不能直接重放成工程：不含 HDL/XDC 文件内容，也不等待 run 结束。
9. **快照回滚**：试时序修复之前 `snapshot_create`，效果变差就 `snapshot_restore`。
10. **安全**：只监听本机、每个连接都要 Token 认证；烧录硬件必须显式确认；Tcl 参数统一转义，防注入。
11. **稳健**：托管会话崩溃后自动恢复；长任务轮询不阻塞；IP 参数非法时把半成品回滚干净。

## 与同类工具对比（2026-12）

只列核实过的项目；没核实的写"未核实"，不代表对方没有。

| | easy-fpga | SynthPilot | AMD Ross | coreyhahn/vivado_mcp |
|---|---|---|---|---|
| 协议 | **MIT 开源** | 专有，需 License Key | MIT | MIT |
| 费用/分级 | 免费，全部功能 | Free/Pro/Max 分级 | 免费 | 免费 |
| 任意 Tcl | ✅（记录到 journal） | 未核实 | ✅ | ✅ |
| 时序诊断、策略探索、门禁流程、约束审计 | ✅ | 未核实 | 未核实 | 未核实 |
| GUI 附着 + 无头托管 | ✅ 两种 | GUI 内 socket | ✅ | 无头 |
| 厂商 | AMD/Xilinx | Vivado / 安路 / Quartus | AMD（含 HLS） | AMD |

说明：SynthPilot 的工具数量更多（官方称 510 个 Vivado 工具），并且支持安路和 Quartus。easy-fpga 的思路是少而精的结构化工具，加上不设限的 Tcl。

## 验收测试

```powershell
python tests\e2e_full.py          # 在真实 Vivado 上跑基础功能验收（约 10 分钟）
python tests\e2e_v11.py           # v1.1 新功能验收（约 12 分钟，需要约 9 GB 可用内存）
python tests\e2e_full.py --only 3,4
python tests\hw_bx71.py --program --port COM17   # 真实开发板 BX71-V3：会替换 FPGA 里正在运行的程序（约 8 分钟，先跑过 e2e_v11）
python tests\hw_bx71_ps.py --run --bit           # 真实开发板 BX71-V3：ARM 从空工程到串口输出（约 8 分钟，会复位 ARM 并清掉 PL；加 --flash 会写 QSPI Flash）
python tests\hw_bx71_axi.py --run               # 真实开发板 BX71-V3：ARM 通过 AXI 读写 PL 寄存器（约 7 分钟，不写 Flash）
```
覆盖范围：会话、工程、文件、lint、仿真（通过/失败/超时）、clk_wiz 与 FIFO IP、约束、综合、时序违例诊断、修复后一键出 bitstream、全部报告、并行策略、含 IP 的系统仿真、崩溃自愈、Block Design、MCP stdio 协议。
`e2e_v11.py` 覆盖：板卡档案、文件移动、仿真覆盖、快照恢复、快速构建、ILA 插入/实现/移除、工程导出重建、串口验收（模拟设备）、策略采用、子进程崩溃处理。
`python tests\test_parsers.py`、`test_sysmem.py`、`test_ps.py` 和 `test_clients.py` 是离线测试，不需要 Vivado。

**注意**：`e2e_v11.py` 和 `hw_bx71.py` 用到的 `uart_reg_debug` 工程（串口调试模块）暂时不公开，BX71 厂家引脚表也没有放进本仓库，克隆后不能直接运行这两项；`e2e_full.py` 和离线测试不受影响。

`python tests\gui_attach_test.py` 测试 GUI 附着模式：真实打开 Vivado 窗口，附着后自动操作，最后关闭。

**实测**（v1.2，2026-12-22，Windows 11，Vivado 2022.1）：`e2e_full` **60/60**（xc7a35tcsg324-1，2026-12-23 重跑）；`e2e_v11` 完整运行 45/46（xc7z020clg400-2），剩下 1 项是测试的预期过时，改正后单独运行通过；离线测试全部通过；
真实开发板 BX71-V3 `hw_bx71` **12/12**（2026-12-22）：快速构建和默认构建下载后，工程自带的串口测试 37/37；ILA 按串口收到的字节触发并抓到正确波形。
ARM 部分（2026-12-22，同一块板）：`hw_bx71_ps` **27/27**（不含 Flash），之后单独完成 QSPI 写入、逐字节回读和断电重启自动运行；`hw_bx71_axi` **16/16**。
安装包（v1.2.1，2026-12-24）：用安装包自带的 Python 重跑 `e2e_full` **60/60**；安装、更新、卸载测试 `test_installer.py --live` 全部通过，包括启动 Vivado 和 Vivado 窗口自动接入。
GUI 测试 5/5 是 v1.0 时的结果，之后的版本没有重跑。
**尚未实测**：其他开发板和下载器、Linux、其他 Vivado 版本；安装包在 Windows 10 和其他电脑上的安装。
演示设计：未流水线的 MAC 在 150 MHz 下 WNS -1.328 ns，诊断指向 DSP 和逻辑级数；按建议加流水线后，`build_all` 一次通过，
WNS +1.775 ns，资源占用 LUT 221、FF 357、DSP 6、BRAM 0.5，功耗 0.219 W。

## 目录

```
easyfpga/            Python 包（MCP server、bridge、ops、analysis、hdl、cli）
easyfpga/tcl/        Vivado 端：ef_server.tcl（EF1 协议）、ef_lib.tcl（结构化查询）、hook
skills/easy-fpga/    Claude Code Skill（FPGA 设计工作法）
examples/ef_demo/    演示设计（Arty A7-35T）：clk_wiz + FIFO + UART + MAC
examples/bx71_arm_axi/ ARM + PL 示例（BX71-V3）：AXI 寄存器、乘法器、LED、按键
tools/xcom-studio/   串口调试助手：寄存器监测、波形、终端
packaging/windows/   Windows 安装包：生成、安装 / 卸载程序、测试
docs/                RTL 代码规范、README 配图
tests/               真实 Vivado 端到端验收测试
```

## 许可

MIT。代码为独立编写，没有复制第三方专有软件的代码，也没有反编译 SynthPilot 的加密核心；编写前阅读过它安装包里的明文脚本和文档，因此不属于严格意义上的“净室实现”。
