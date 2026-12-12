# App Registrar · 应用注册工具

把一个绿色 / 便携版 Windows 程序注册到系统，让它出现在：

- **设置 → 应用 → 已安装的应用**
- **开始菜单**
- **Windows 搜索**

名称和图标都可以自定义。卸载时会删除**程序所在文件夹内的全部内容**，但**不会删除上级文件夹**。

整个工具只使用 Python 标准库（界面为 Tkinter，注册表通过 winreg 写入），运行时不需要安装 Python 或第三方库。

## 功能

- 选择任意 `.exe`，自动带出显示名称和图标，也支持手动修改
- 可选版本号、发布者
- 注册到当前用户（`HKCU`），不需要管理员权限
- 同时创建「设置 → 应用」卸载项和开始菜单快捷方式
- 卸载时清除注册表项、快捷方式和程序文件夹内容
- 保护桌面、文档、下载、用户根目录、磁盘根目录等共享目录，避免误删
- 删除时识别符号链接 / 目录联接，不跟随链接删除上级内容
- 深色界面，支持高 DPI

## 使用

从本仓库的 **Releases** 下载 `AppRegistrar.exe`，或按下方说明自行构建，然后：

1. 双击 `AppRegistrar.exe`。
2. 选择要注册的程序 exe。
3. 填写显示名称（留空则使用 exe 文件名）、图标（默认使用 exe 图标）、版本和发布者。
4. 点击 **注册到系统**。
5. 打开「设置 → 应用 → 已安装的应用」，或直接搜索显示名称。

> 建议把要注册的程序放在**独立的子文件夹**里再注册。卸载会清空这个文件夹内的所有内容。

如果 `AppRegistrar.exe` 和目标程序（例如 `PinTop.exe`）放在同一目录，启动时会自动识别并填充目标程序。

## 卸载

两种方式：

- 在「设置 → 应用 → 已安装的应用」中点击卸载；
- 或者在工具中点击 **从系统移除**。

卸载会：

1. 删除 `HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\AppReg_<hash>` 注册项；
2. 删除开始菜单快捷方式；
3. 删除程序文件夹内的**所有文件与子文件夹**，然后删除这个空文件夹；
4. **不碰**程序文件夹的上级目录。

为了安全，工具会拒绝把桌面、文档、下载、用户根目录、磁盘根目录、`Program Files` 等共享目录当作「程序文件夹」。

## 系统里写入了什么

| 内容 | 位置 |
| --- | --- |
| 卸载注册项 | `HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\AppReg_<hash>` |
| 开始菜单快捷方式 | `%APPDATA%\Microsoft\Windows\Start Menu\Programs\<名称>.lnk` |
| 卸载辅助程序 | `%LOCALAPPDATA%\AppRegistrar\AppRegistrar.exe` |

卸载辅助程序放在目标文件夹之外，因此即使目标程序就在同一个文件夹里，也能正常完成删除。

## 从源码运行

环境：Windows 10/11，Python 3.10+。

```powershell
python appreg.py
```

也可以直接用命令行注册：

```powershell
python appreg.py --register --exe "C:\Apps\Demo\Demo.exe" --name "Demo" --version "1.0.0"
```

## 构建单文件 exe

构建需要 Pillow 和 PyInstaller：

```powershell
python -m pip install -r requirements-build.txt

# 可选：重新生成图标
python make_icon.py

python -m PyInstaller --noconfirm --clean AppRegistrar.spec
```

产物：`dist/AppRegistrar.exe`。

## 项目结构

```text
AppRegistrar/
├─ appreg.py              # GUI、注册/卸载逻辑、命令行入口
├─ make_icon.py           # 生成应用图标（构建用）
├─ AppRegistrar.spec      # PyInstaller 打包配置
├─ version_info.txt       # exe 版本资源
├─ assets/                # 图标资源
└─ requirements-build.txt
```

## 说明

- 注册只需要当前用户权限，不需要管理员权限；换用户登录后不会共享注册项。
- 如果 exe 被移动或改名，已注册的旧条目需要重新注册或先卸载。
- Windows 搜索和「已安装的应用」可能需要几秒钟刷新。
- 首次运行可能触发 Windows SmartScreen 提示；这是未签名 exe 的正常行为。
- 卸载会删除整个程序文件夹的内容，请务必选择正确的独立文件夹。
