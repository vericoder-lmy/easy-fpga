# XCOM Studio — 现代化多主题串口调试工具

参考正点原子 **XCOM** 的实用工程体验进行全面现代化重构，基于 **Python + PySide6 (Qt6)** 开发，支持一键切换 **Claude / ChatGPT / Gemini** 三大经典配色皮肤（均含浅色 & 深色双模式），并可打包为独立的单文件 Windows `.exe`。

## 核心亮点

- **三大 AI 旗舰配色皮肤 × 深浅双模式**（共 6 套精致配色）：
  - **Claude**：暖纸白 / 暖炭黑基底 + Anthropic 陶土橙主色 (`#D97757`)
  - **ChatGPT**：极简中性灰白 / 深黑曜石 (`#212121`) + OpenAI 翡翠绿主色 (`#10A37F`)
  - **Gemini**：轻盈通透冷白 / 深邃宇宙黑 (`#131314`) + Google 蓝紫粉极光渐变主色
- **完整覆盖并超越正点原子 XCOM 功能**：
  - 全参数串口配置（常用与自定义波特率、数据位、停止位、校验位、流控、DTR/RTS 控制）
  - 终端支持 **ASCII / HEX / 混合视图**、时间戳、TX 回显、换行/滚屏/暂停、**关键字/正则实时过滤与高亮**、日志导出
  - 现代化 AI 对话框风格发送区：HEX 发送、换行符选择、**自动附加 CRC16-Modbus / CRC8-Maxim / SUM8 / XOR8 校验**、定时发送、历史记录 (`Alt+↑/↓`)、文件分包发送（带进度条）
  - **多条预设指令抽屉**：支持增删改、HEX/ASCII 切换、一键发送、按勾选顺序/循环批量轮询发送、JSON 导入导出
- **四大进阶工程能力**：
  - **FPGA 寄存器实时连续调试（专属视图）**：原生对接 `uart_reg_debug` ASCII `rd/wr` 协议，完整映射 **CS0~CS6 有效读写区（`0x000~0xDFC`，共 7 块 × 128 = 896 个 32 位寄存器）** 与 **CS7 预留超时测试区（`0xE00~0xFFC`，读返回 `ERR_RD_TIMEOUT`）**；支持按片选快速切换、当前视野/整块/全量 896 寄存器/★关注列表高速连续轮询、数值变更实时高亮闪烁、双击直接写入、32 位可视位域点击编辑、`0x010` 硬件自动识别与一键自检，并支持静默轮询与 CSV 快照导出
  - **实时多通道波形绘图**（兼容 VOFA+ FireWater `d:1.2,3.4`、`temp:25.4, pwm:60.0` 及纯 CSV，支持悬停十字光标读数、滚轮缩放、通道显隐切换、CSV 导出）
  - **多标签页并行调试 + USB 热插拔自动识别 & 断线自动重连**
  - **内置 4 种虚拟串口模拟器**（FPGA 寄存器总线 ULBUS / 多通道传感器波形 / 嵌入式 AT 与启动日志 / 虚拟回环），不插硬件也能即刻体验全部功能

## 运行方式

### 1. 直接运行独立 EXE
从 [Releases](https://github.com/vericoder-lmy/easy-fpga/releases/latest) 下载 `XCOM-Studio.exe`，双击即可运行（无需安装 Python 环境）；自己打包的在 `dist\` 目录里。

### 2. 从源码运行
```powershell
.\.venv\Scripts\python.exe main.py
```

### 3. 重新打包 EXE
```powershell
.\.venv\Scripts\python.exe build_exe.py
```
