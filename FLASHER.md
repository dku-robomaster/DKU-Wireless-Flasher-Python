# DKU Wireless Flasher + DR16 Bridge

无线烧录、手柄控制和遥测画图已放在同一目录。直接双击 `start_wireless_flasher.bat`，或在当前目录运行：

```sh
python -m pip install -r requirements-flasher.txt
python flasher.py
```

启动脚本从自身目录找 `flasher.py` 和 `dr16_bridge.py`，不依赖当前工作目录。烧录器需要带 PySide6、pyelftools、pyserial 的 Python；`DKU_BRIDGE_PYTHON` 可指定带 pygame、pyserial 的解释器，未指定时会自动探测。默认优先探测 `COM6`；其他端口可用环境变量 `DKU_CONTROL_PORT` 或 `--port COMx` 指定。

启动时先自动识别串口当前运行的是哪一层：

- 收到 Application 的数值遥测：不打开烧录窗口，直接用同一串口启动 `dr16_bridge` 进入控制。
- 没有遥测且 Bootloader 正确回复 HelloAck：打开烧录窗口并自动连接 Bootloader。
- 串口能打开但既没有 Application 遥测，也没有 Application/Bootloader 的 HelloAck：不自动启动控制，保留烧录窗口供手动处理。
- 串口打不开或可用端口不唯一：保留烧录窗口供手动选择。

控制程序启动后先只读等待第一条有效的 Application 数值遥测，确认板端已经进入应用并开始回传，才开始每 `14 ms` 发送手柄帧；刚进入 Application 时不会在板端初始化完成前提前推流。控制程序退出后，融合烧录器进程已经退出，不会重新弹出 Bootloader 页面。MCU 跳回 Bootloader 时会先发 `#BOOTLOADER`，桥接收到后立即关闭曲线窗口并退出；旧固件没有通知时，若收到过遥测后连续 `1.5 s` 无数据，也会自动退出释放串口。

曲线标题和每 `5 s` 的统计会显示当前状态：`等待遥测` / `控制中`、RX 行数、TX 帧数、串口自动重开次数和发送积压字节。串口写帧不足 `23 B`、`out_waiting` 积压持续超过 `0.35 s`，或读写抛出串口异常时，桥接会自动关闭并重开同一端口，重开后重新等有效 Application 遥测再恢复推流。启动后一直读不到任何手柄轴/按键活动时，会自动重新初始化 SDL 手柄；同一设备沿用原中位校准，不重复做静止采样。

每次启动 `dr16_bridge`（包括由烧录器自动拉起）都会在 `logs/` 下创建 `telemetry_YYYYmmdd_HHMMSS.csv`，逐行写入 `host_time` 和 10 路遥测，不需要再加 `--log`。固件发出 `#TRACE` 时会另外写入同时间戳的 `trace_*.txt`。`--log-dir` 仍可指定输出目录，`--no-log` 可只对当次关闭 CSV。

## 使用

1. 确认 C 板已安装配套 Bootloader。选择烧录用 Controller 的数据串口，默认 2000000 8N1。
2. 按 C 板 RESET，或在 Application 中按手柄 START：应用先全电机输出 0 A，再拉低 PE9 并跳回 Bootloader。
3. 点击 **Open Bootloader**。这一步打开串口并发送 Hello，不会远程复位。只有 Bootloader 回复正确身份才允许操作。
4. 点击 **Choose ELF** 选择 Application 的 ELF 文件，核对地址和文件名。点击 **Start OTA** 会擦写应用区。等待校验成功，期间不要断电。
5. 点击 **Enter Application** 启动已烧录的程序。收到 SkipAck 后烧录器释放串口，自动用同一串口启动 `dr16_bridge.py`，烧录窗口隐藏。
6. 手柄减号（BACK）发 Home 脉冲：所有电机先清零，再重启 Application，用于整车软件复位，不进入 Bootloader。手柄加号（START）触发全失能并回到 Bootloader，上位机收到通知后自动退出。要再次烧录，重新双击 `start_wireless_flasher.bat`；此时 MCU 已在 Bootloader，程序会自动打开烧录界面，再按第 3、4 步操作。

## 异常处理

- 未确认 Bootloader 时，确认串口未被其他工具占用、无线桥处于 Protocol 模式，按 RESET 后重新点击 Open Bootloader。
- 启动请求超时会释放串口，程序可能已启动。先观察板端状态，需要重新烧录时再手动复位。
- 烧录中断后可使用 Abort OTA 清理未完成的会话。已擦除的旧固件无法恢复，需要重新烧录有效镜像。

## 固件要求

Application Flash 从 0x08020000 开始，最大 896 KiB。确保向量表地址正确，并在 HAL_Init 前恢复全局中断。若使用双模式无线桥，第三方 Application 在发送串口数据前将 MODE 拉高。独立双串口方案不需要 MODE。
