# DKU Wireless Flasher + DR16 Bridge

无线烧录、手柄控制和遥测画图已放在同一目录。直接双击 `start_wireless_flasher.bat`，或在当前目录运行：

```sh
python -m pip install -r requirements-flasher.txt
python flasher.py
```

启动脚本从自身目录找 `flasher.py` 和 `dr16_bridge.py`，不依赖当前工作目录。烧录器需要带 PySide6、pyelftools 的 Python；`DR16_BRIDGE_PYTHON` 可指定带 pygame、pyserial 的解释器，未指定时会自动探测。

## 使用

1. 确认 C 板已安装配套 Bootloader。选择烧录用 Controller 的数据串口，默认 2000000 8N1。
2. 按 C 板 RESET，或在 Application 中按手柄 START：应用先全电机输出 0 A，再拉低 PE9 并跳回 Bootloader。
3. 点击 **Open Bootloader**。这一步打开串口并发送 Hello，不会远程复位。只有 Bootloader 回复正确身份才允许操作。
4. 点击 **Choose ELF** 选择 Application 的 ELF 文件，核对地址和文件名。点击 **Start OTA** 会擦写应用区。等待校验成功，期间不要断电。
5. 点击 **Enter Application** 启动已烧录的程序。收到 SkipAck 后烧录器释放串口，自动用同一串口启动 `dr16_bridge.py`，烧录窗口隐藏。
6. 手柄 BACK（+）发 Home 脉冲触发 C 板复位；手柄 START（−）触发全失能并回到 Bootloader。要再次烧录，关闭桥接窗口后烧录窗口会自动恢复，再按第 2、3 步操作。

## 异常处理

- 未确认 Bootloader 时，确认串口未被其他工具占用、无线桥处于 Protocol 模式，按 RESET 后重新点击 Open Bootloader。
- 启动请求超时会释放串口，程序可能已启动。先观察板端状态，需要重新烧录时再手动复位。
- 烧录中断后可使用 Abort OTA 清理未完成的会话。已擦除的旧固件无法恢复，需要重新烧录有效镜像。

## 固件要求

Application Flash 从 0x08020000 开始，最大 896 KiB。确保向量表地址正确，并在 HAL_Init 前恢复全局中断。若使用双模式无线桥，第三方 Application 在发送串口数据前将 MODE 拉高。独立双串口方案不需要 MODE。
