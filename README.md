# Translate Gadget

一个基于 PySide6 的桌面翻译小工具，支持动态背景色适配，让翻译窗口自然融入桌面环境。

## 功能特性

- **动态背景色**：自动采样窗口周围背景色，输入框背景与桌面环境融为一体
- **透明窗口**：窗口背景完全透明，无边框设计
- **始终置顶**：翻译窗口始终显示在屏幕最上层
- **自动翻译**：输入文本后按 Enter 自动翻译，支持中→英、英→中双向翻译
- **智能语言检测**：自动识别输入语言，无需手动切换
- **内容翻译**：托盘菜单点「内容翻译」弹出一个独立窗口（默认系统样式），左栏输入/粘贴多行原文，右栏显示译文；点「翻译」执行，双栏自动撑满窗口并随窗口大小伸缩
- **快捷键操作**：
  - `Enter` - 触发翻译
  - `Ctrl+Enter` - 清空输入框和翻译结果
  - `F4` - 打开设置页面
  - `双击输入框` - 清空输入框
  - `Ctrl+左键拖拽` - 移动窗口位置
  - 内容翻译弹窗：`Ctrl+Enter` 触发翻译、`Esc` 关闭弹窗
- **系统托盘**：托盘图标 + 右键菜单（显示主窗口、内容翻译、设置、开机启动、退出）
- **开机启动**：勾选后进入桌面即自动运行；Windows 写当前用户的注册表 Run 项，Linux 写 XDG autostart 桌面项，均不需要管理员权限
- **设置页面**：可切换翻译引擎（阿里云机器翻译 / DeepSeek / 千问），配置持久化存储

## 快速开始

### 环境要求

- Python 3.12+
- Windows 10/11 或 Ubuntu 22.04+
- Linux 下若需要中文输入法，建议安装 fcitx5 的 Qt6 支持（可用 `scripts/install_fcitx5_qt6.sh`）

### 安装

```bash
# 从 PyPI 安装（推荐，装完即可全局使用命令）
uv tool install translate-gadget
# 或
pip install translate-gadget

# 启动
translate-gadget
```

源码运行：

```bash
# 克隆项目
git clone https://github.com/eleksbai/translate-gadget.git
cd translate-gadget

# 安装依赖（含 dev 工具链）
uv sync

# 运行程序
uv run python -m translate_gadget
# 或（仓库根目录的入口脚本，等价于上一行）
uv run python main.py
```

### 配置翻译 API

> 支持三种翻译引擎，在设置页面顶部的「翻译引擎」下拉框中切换，各自的凭证独立保存。

1. 按 `F4` 或右键托盘图标选择「设置」
2. 选择「翻译引擎」
3. 填写该引擎对应的参数（表单会随所选引擎自动变化，参数区底部附该引擎的官方接口文档链接，点击用浏览器打开）
4. 点击「保存」，配置立即生效，无需重启

**阿里云机器翻译**（机器翻译服务，按字符计费，新用户有免费额度）：

- AccessKey ID / AccessKey Secret：在 [AccessKey 管理页面](https://ram.console.aliyun.com/manage/ak) 创建
- 地域：默认 `cn-hangzhou`
- 开通步骤：访问 [阿里云官网](https://www.aliyun.com/) 注册账号 → 开通「机器翻译」服务（[定价说明](https://help.aliyun.com/zh/machine-translation/product-overview/pricing-of-machine-translation)）
- 接口文档：[TranslateGeneral](https://help.aliyun.com/zh/machine-translation/developer-reference/api-alimt-2018-10-12-translategeneral)（含语言 code 与错误码）

**DeepSeek**（大模型翻译，译文更贴合语境，按 token 计费）：

- API Key：在 [platform.deepseek.com/api_keys](https://platform.deepseek.com/api_keys) 创建
- 模型：默认 `deepseek-flash`，可填 `deepseek-v4-pro`
- 服务地址：默认 `https://api.deepseek.com`，仅在需要走代理/网关时修改
- 接口文档：[Chat Completions](https://api-docs.deepseek.com/api/create-chat-completion)
- 程序会显式关闭思考模式（`thinking: disabled`）以保证翻译响应速度

**千问**（通义千问大模型翻译，支持多模态理解，按 token 计费）：

- API Key：在 [阿里云百炼平台](https://bailian.console.aliyun.com/) 获取
- 模型：默认 `qwen3.7-flash`，可填 `qwen-max` / `qwen-plus` 等
- 服务地址：默认 `https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1`
- 接口文档：[千问模型官方文档](https://www.qianwenai.com/models/qwen3.7-flash)
- 程序会显式关闭思考模式（`enable_thinking: false`）以保证翻译响应速度

**凭证存储**：

- API Key / AccessKey Secret 等敏感字段用 AES-256-GCM 加密后再写入配置，落盘值是一串无标记的 base64（无前缀、无版本号、无时间戳），同一凭证每次保存结果都不同
- 配置中只接受密文：手工写进配置文件的明文会被判定为无法解密并要求重填；主密钥不可用时保存会跳过凭证字段，不写也不覆盖，不会出现明文
- 主密钥在首次启动时随机生成并保存到 `~/.config/TranslateGadget/secret.key`（Windows 为 `%LOCALAPPDATA%\TranslateGadget\secret.key`），权限 0600，之后直接复用，代码中不硬编码任何密钥
- 凭证不写入环境变量，也不从环境变量读取，全程只在进程内流转
- 主密钥文件丢失或被换掉后，已保存的凭证无法解密，重新填一次即可
- 定位说明：密钥与密文同机存放，只能阻挡批量扫明文/扫环境变量的行为，不是强隔离；需要强保护请自行接入系统密钥环

## 使用说明

### 基本操作

1. **激活窗口**：点击托盘图标显示翻译窗口
2. **输入文本**：在输入框中输入要翻译的文本
3. **执行翻译**：按 `Enter` 键触发翻译
4. **查看结果**：翻译结果显示在输入框下方
5. **清空内容**：按 `Ctrl+Enter` 或双击输入框清空

### 窗口位置

- 窗口默认位于屏幕**左上角**
- 翻译结果显示在输入框下方，窗口自动向下扩展
- 按住 `Ctrl` + 鼠标左键拖拽输入框，可移动窗口到任意位置

### 内容翻译

粘贴整段文字时用弹窗，而不是主输入框：

1. 右键托盘图标，点「内容翻译」，弹出一个独立窗口（默认系统样式，带标题栏）
2. 左栏输入或粘贴原文，点「翻译」或按 `Ctrl+Enter` 执行，译文显示在右栏（可全选复制）
3. 双栏等分并撑满窗口，拖拽窗口边框改变大小时跟着伸缩；内容超出栏高时栏内滚动
4. 用标题栏的关闭（或按 `Esc`）关掉弹窗；每点一次菜单都会新建一个弹窗，可同时开多个
5. 语言方向与主窗口一致，按内容自动判定中↔英

### 开机启动

右键托盘图标，勾选「开机启动」，之后每次进入桌面会自动拉起程序；再点一次即取消。

- **Windows**：在当前用户的 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` 下写/删一个启动值
- **Linux**：在 `$XDG_CONFIG_HOME/autostart/translate-gadget.desktop` 写/删自动启动项
- 勾选状态直接读系统里的启动项，不另存配置；在「启动应用程序」等系统设置里改动，菜单回显会跟上
- 启动命令只登记当前这套安装目录里的启动器，PATH 上别处的同名命令不会被采信；换虚拟环境或搬家后旧启动项会失效，取消勾选再重新勾选即可
- macOS 未做支持，菜单里不会出现该选项

### 动态背景色

窗口会自动采样周围 20 像素边距区域的背景色：

- **采样频率**：每秒 1 次
- **智能过滤**：按颜色出现频率取前 70% 数据，过滤文字、图标等干扰
- **性能优化**：自动调整采样密度，确保采样点数不超过 1 万

## 项目结构

```
translate-gadget/
├── .github/workflows/publish.yml  # 打 tag 后自动构建并发布到 PyPI
├── main.py                # 仓库根目录启动脚本，等价于 python -m translate_gadget
├── src/translate_gadget/
│   ├── __main__.py          # 程序入口
│   ├── window.py            # 主窗口（动态取色、翻译界面）
│   ├── content_window.py    # 内容翻译弹窗（多行原文 / 译文双栏，默认系统样式）
│   ├── sampler.py           # 背景取色混入（无边框悬浮窗用）
│   ├── translator.py        # 翻译引擎（阿里云 / DeepSeek / 千问）与引擎注册表
│   ├── config.py            # 配置管理（引擎分节 + 敏感字段加解密）
│   ├── secret_store.py      # 本地主密钥与凭证加解密
│   ├── tray.py              # 系统托盘
│   ├── autostart.py         # 开机自启动（Windows 注册表 / Linux XDG autostart）
│   ├── settings_dialog.py   # 设置对话框
│   ├── utils.py             # 工具函数（语言检测、包内资源路径）
│   └── resources/           # 随包分发的资源（图标等）
├── scripts/                 # 环境辅助与手工验证脚本
├── tests/                   # 测试代码
├── LICENSE
├── .pre-commit-config.yaml  # 提交前检查（ruff + pytest）
└── pyproject.toml           # 项目配置（元数据、依赖、ruff/pytest）
```

## 技术栈

| 组件 | 技术 |
|------|------|
| GUI 框架 | PySide6 (Qt 6) |
| 翻译引擎 | 阿里云机器翻译 SDK、DeepSeek / 千问 Chat Completions（httpx，OpenAI 兼容格式） |
| 配置存储 | QSettings + cryptography（Fernet 加密敏感字段） |
| 依赖管理 | uv |

## 开发

```bash
uv sync                        # 安装运行与 dev 依赖（pytest / ruff / pre-commit）
uv run pytest                  # 运行测试
uv run ruff check              # 静态检查
uv run ruff format             # 代码格式化
uv run pre-commit install      # 安装提交前钩子
uv build                       # 构建 sdist + wheel
```

版本号来自 git tag（由 hatch-vcs 推导），不需要手工修改 `pyproject.toml`。

## 发布

发布由 GitHub Actions（`.github/workflows/publish.yml`）完成：推送 `v*` tag 后自动跑 lint、测试，用 `uv build` 构建，并通过 PyPI 的 Trusted Publishing（OIDC，无需 API Token）上传。

前置条件（只需配置一次）：

1. GitHub 仓库 Settings → Environments 中创建名为 `pypi` 的环境
2. PyPI → 项目 `translate-gadget` → Publishing → 添加 pending publisher：
   - Repository：`eleksbai/translate-gadget`
   - Workflow name：`publish.yml`
   - Environment name：`pypi`

```bash
# 1. 先把改动提交并推送到 master（tag 必须指向 master 最新提交）
git push

# 2. 打 tag：v<major>.<minor>.<YYMMDD>，例如 v0.1.261030
git tag v0.1.261030

# 3. 推送 tag 触发发布
git push origin v0.1.261030

# 若发错了：在 master 上修好后重新打 tag 递增补丁号
git tag v0.1.261030.1
git push origin v0.1.261030.1
```

注意：tag 必须指向 master 最新提交且匹配 `v<major>.<minor>.<YYMMDD>[.<n>]`；已上传的版本号不能在 PyPI 上覆盖或复用。

## 许可证

MIT License
