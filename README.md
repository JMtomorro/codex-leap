# Codex Leap

**长回答读到一半，点一下就能回到提问。** 主对话和 Side Chat 都能逐条往前翻，侧聊还可以在长回复完成后自动回到回答开头。

[English](README.en.md) · [先试用](#quickstart) · [兼容性](#compatibility) · [可选 Skill](#skill) · [反馈问题](https://github.com/JMtomorro/codex-leap/issues)

![Codex Leap 交互示意。点击上箭头逐条回到提问，下箭头回到底部。](docs/leap.svg)

*图中对话为演示内容。Codex Leap 是独立开发的 Linux 桌面工具，与 OpenAI 无隶属关系。*

## 怎么用

| 在聊天正文里操作 | 会发生什么 |
| --- | --- |
| 向上滚动 | 输入框上方原本显示 ↓ 的位置临时出现 ↑。 |
| 点击 ↑ | 回到视口上方最近一条提问的开头。再点一次，继续回到更早的提问。 |
| 向下滚动 | ↑ 收起。点客户端原有的 ↓，直接回到最下面。 |
| 停止操作约 3 秒 | ↑ 自动消失。鼠标停在按钮上也不会让它常驻。 |

主对话与侧聊各自滚动。**主对话只响应手动操作。** 在前台保持侧聊可见，工具观察到一轮新对话从开始到完成后，会把超出一屏的长回答定位到首段。生成中沿用原有滚动行为。检测到你主动上翻、切换标签、离开窗口或锁屏，会跳过本次自动定位，回来后仍能手动上翻。

**长对话里，客户端有时只加载了屏幕附近的几轮。** 点 ↑ 后，若上方还有未加载的内容，你可能看到当前栏先移动一小段，再对齐提问。Leap 按点击前的阅读位置确定上一条，即使新加载的几条提问挨得很近，也能逐条回看。向下滚动、切换对话或离开窗口会中止查找。

<a id="compatibility"></a>
## 兼容性

实测组合为 **Ubuntu 24.04 LTS、GNOME、Wayland 会话、通过 XWayland 运行的 Codex 桌面版 26.1209.32027**。界面识别包含简体中文和英文标签。项目仍处于早期阶段，客户端升级后控件结构可能变化。

- 需要本机图形会话、AT-SPI、X11 SHAPE、Python 3.11+。登录自启使用 systemd 用户服务。
- 当前只识别可执行文件 `/usr/lib/chatgpt/ChatGPT`。仅有浏览器、原生 Wayland 窗口、其他安装路径、macOS 和 Windows 暂不在支持范围内。
- 两个窗口位置与尺寸完全重合、侧聊被折叠、进入时回复已在生成或内容太短时，可能无法识别。每次点击最多分 4 次向上加载，查找限时约 1.8 秒。若记录仍未出现，页面会停在已加载的位置，可再次点 ↑。
- 方向来自正文位置变化。快速切换、布局重排或触控板的细微移动可能漏检。到达底部时，客户端可能会隐藏 ↓。

<a id="quickstart"></a>
## 先试用，再决定是否登录自启

在 Ubuntu 桌面的终端里执行。第一行是安装缺少的系统依赖，已有依赖可跳过。**其余命令都用普通用户运行。**

```bash
sudo apt install git python3-dbus python3-xlib python3-cairo at-spi2-core
git clone https://github.com/JMtomorro/codex-leap.git
cd codex-leap
./leap check
```

确认检查通过后，执行 `./leap run`。让终端保持运行，切回 Codex，在一条已有的长回答里向上滚动，点 ↑。在终端按 **Ctrl+C** 结束试用。试用不会写入自启配置。

想长期使用时，先结束试用，再执行下面两行。无需重启 Codex。

```bash
./leap install
./leap status
```

看到 `codex-leap.service active enabled` 表示服务已启动并会在登录时加载。

| 需要做的事 | 命令 |
| --- | --- |
| 暂停或恢复 | `systemctl --user stop codex-leap.service` 或 `systemctl --user start codex-leap.service` |
| 只读检查当前窗口 | `sleep 5 && ./leap probe`，在 5 秒内切回 Codex |
| 查看最近状态 | `journalctl --user -u codex-leap.service -n 15 --no-pager` |
| 更新 | 在原仓库执行 `git pull --ff-only`，检查变更后重新运行 `./leap install` |
| 卸载 | 在仓库执行 `./leap uninstall`，保留下载的源码和系统依赖 |

安装器把运行文件和校验记录放在 `~/.local/lib/codex-leap/`，服务文件放在 `${XDG_CONFIG_HOME:-~/.config}/systemd/user/codex-leap.service`。遇到手动修改的安装文件会停止。若旧版 `codex-side-reader.service` 在运行或已设置自启，安装器会保留它并拒绝重复安装。已有旧版的用户可以继续使用。

<a id="skill"></a>
## 可选的 Codex Skill

[Skill](skills/codex-leap/SKILL.md) 可以让 Codex 协助检查环境、安装、排查和卸载。实际响应滚动的是本地 Python 程序。直接使用上面的命令即可体验全部导航功能。

想让 Codex 发现这个 Skill，可以在仓库根目录执行下列命令。保留仓库路径，遇到同名文件时命令会停止。

```bash
mkdir -p "$HOME/.agents/skills"
ln -sT "$PWD/skills/codex-leap" "$HOME/.agents/skills/codex-leap"
```

在新对话中试试「用 `$codex-leap` 检查我的桌面能否使用提问跳转，先别安装」。注册 Skill 本身不会启动服务。移除 Skill 时，确认上述链接仍指向本仓库，再用 `unlink "$HOME/.agents/skills/codex-leap"`。服务和 Skill 可以分别移除。参见 [OpenAI 的 Skill 文档](https://learn.chatgpt.com/docs/build-skills)。

## 没看到箭头怎么办

1. 先在长回答的**正文区**上滚，让提问开头在可见区域上方。刚打开面板时留一秒让工具识别。侧聊要保持展开。
2. 运行 `sleep 5 && ./leap probe` 并切回 Codex。`main` 和 `side` 分别表示主对话和侧聊。`arrow-ready` 表示已找到按钮位置，`previous-found` 表示上方找到了提问。`history-unloaded` 表示上方可能还有未加载的提问，点击时会尝试查找。`no-rows` 表示当前没有可用的消息行。探测不会触发跳转。
3. `background` 表示前台窗口未通过识别。请检查窗口焦点、运行路径和 XWayland。`no-unique-side` 常见于关闭了侧聊。`ambiguous-window` 时可以把重叠的两个 Codex 窗口错开。
4. 如果仍有问题，请提供系统版本、客户端版本、窗口协议、复现步骤和脱敏后的状态码。请勿贴出私人对话、密钥或完整桌面截图。

## 原理和隐私

[reader.py](skills/codex-leap/scripts/reader.py) 通过 AT-SPI 检查控件角色、位置、状态、按钮和隐藏的发言人标签。手动定位只在点击时查找目标提问。侧聊自动定位会检查新提问、生成状态、回答操作栏和布局是否稳定，再对目标执行一次 `ScrollTo`。

点击时，Leap 用 `ScrollTo` 对齐提问。若看到未加载的历史区域，会用 `ScrollToPoint` 在同一栏分段向前查找。若客户端确认接收手动跳转，位置却完全没变，Leap 会重新核对窗口、对话、布局和提问位置，最多补一次定位。自动定位和被客户端拒绝的请求都不会重试。

[side_arrow.py](skills/codex-leap/scripts/side_arrow.py) 在已识别的应用窗口内创建临时圆形子窗口。程序不请求消息正文或输入框内容，不访问会话数据库，不联网，不录制屏幕，不注入键鼠事件，也不修改客户端文件或系统缩放。辅助功能总线和 X11 具有访问桌面控件的能力，建议在安装前审阅源码。

## 参与开发

欢迎提交兼容性报告和补丁。请用虚构对话复现问题，保持主对话只接受手动导航。测试使用模拟控件、临时目录和模拟的服务管理器，不需要真实聊天。

```bash
PYTHONPATH=skills/codex-leap/scripts /usr/bin/python3 -B -m unittest discover -s tests
```

[MIT License](LICENSE)
