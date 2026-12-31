# Agent Hub

[English](README.md) · [更新了什么](CHANGELOG.zh.md)

Agent Hub 让一个人在同一页管理多个项目的 AI 对话、任务和待决定的事。
运行需要 Linux、Git 和 Python 3.12 或更新版本，演示不用账号。
安装向导用 Claude Code 开启第一次对话。消息通过你的账号发给选定的 AI 服务商，Hub 把对话记录和文件保存在本机的 `data/` 目录。

**[看 B 站视频：一页之间，五个 AI 都成了我的打工人](https://www.bilibili.com/video/BV1mRUSzbEbd)**

![和一个项目的总控对话。左边是它的帮手和各自忙了多久，上面是各个账号和所有项目](docs/pictures/chat.webp)

截图来自英文演示，图中的美术作品有[单独的许可](LICENSE-PICTURES.md)。这个版本不含语音识别，所以没有麦克风按钮。

每个项目有一个和你对话的 AI，叫**总控**。它把活分给帮手，维护任务板，遇到该你定的事就来问你。几个项目同时在做，你也能看清：

- 现在谁在干活，在做什么，用的哪个模型
- 哪些事在等你回答
- 上次看过之后，又做完了什么
- 每个 AI 账号还剩多少，是哪个项目在用
- 电脑在忙什么

## 一分钟先看看

[Windows 可以试用原生版或用 WSL 2](#在-windows-上)，不支持在 macOS 上运行服务端。Ubuntu 24.04、Debian 13、Fedora 40 和更新的系统自带这样的 Python，在 Linux 中运行 `git --version` 和 `/usr/bin/python3 --version`。如果缺少软件，请管理员安装 Git 和 Python 3.12 或更新版本。请在 Linux 主目录里开始。

```
git clone https://github.com/XecapsG/agent-hub.git
cd agent-hub
bin/hub demo --lang zh
```

它会打印两行英文（终端里的文字都是英文），然后一直占着这个终端，直到你按 Ctrl+C：

```
The Agent Hub demo is open: http://127.0.0.1:8190/
Its projects, chats and numbers are invented. It connects to no AI, account or network. Ctrl+C ends it and removes its files.
```

意思是：演示已经打开，里面的内容都是编的，不连接任何 AI、账号或网络，按 Ctrl+C 结束并删掉临时文件。

接着自己在浏览器里打开这个地址。换端口加 `--port 8191`。如果演示开在远处的服务器上，先在自己电脑上运行 `ssh -L 8190:127.0.0.1:8190 you@server`，再在自己电脑上打开同一个地址。

项目、对话、数字、设备，连时钟都是编的，回答来自事先写好的脚本。演示不支持上传壁纸、AI 翻译或设备登录。内容用哪种语言，在启动时就定了：写 `--lang zh` 是中文，不写是英文。设置里的语言开关只换页面本身的文字。

**头五分钟可以这样看：**

1. **回答一个问题。** 右上角的数字是等你定的事。点开清单，再点一个问题，选一项，发送，总控会在对话里答复。
2. **给总控写一句话。** 上面的圆环是各个项目。选一个，问问进展，或者提一个修改。任务由总控来建、来改，你只管说，所以没有“新建任务”的按钮。你在对话里写的话可能会变成任务，问句也一样。
3. **打开上面的“任务”**，看谁在做什么。点一个任务能看到它的经过。
4. **打开左下角的“设置”**（手机上先点菜单按钮）：语言、壁纸、AI 账号都在里面。
5. **试试收回消息。** 在“像素小游戏”中找到试用蓝色披风的消息。点“你的原话”回到 Agent Hub 里的原消息，在“像素小游戏”旁点“收回”。也可以把“审美 · Gemini”从左边移走，再放回来。静态演示里也能试这两项。

`bin/hub demo --export 文件夹` 把演示写成普通文件，中英文都在里面，默认用简笔小人。请选择新目录或空目录来存放 `index.html` 和配套文件。用 HTTPS 或 localhost 提供这些静态文件，比如放在 GitHub Pages 上，不用启动 Hub。静态演示不接受文件上传。

## 在 Windows 上

### 不用 WSL（试用中）

Windows 10 和 11 都可以。先装 [Python 3.12 或更新的版本](https://www.python.org/downloads/windows/)和 [Git for Windows](https://git-scm.com/downloads/win)，再用平常的方式打开 PowerShell（不要“以管理员身份运行”），输入：

```
git clone -b windows https://github.com/XecapsG/agent-hub.git
cd agent-hub
bin\hub.cmd demo --lang zh
```

`-b windows` 不能省：Windows 版现在放在单独的分支里。在浏览器里打开它打印的地址，按 Ctrl+C 结束演示。想用在自己的项目上，先装 [Claude Code](https://code.claude.com/docs/zh-CN/setup)，再运行 `bin\hub.cmd setup`。它问几个问题，建好第一个项目，然后在后台启动页面和对话，以后每次登录 Windows 也会自动启动。为此它在你账号的“启动”文件夹里放一个小文件。`bin\hub.cmd stop` 全部停下，到下次登录为止；`bin\hub.cmd start` 再启动；`bin\hub.cmd remove` 停下并拿走那个小文件，之后就可以删掉整个文件夹。

- **这一部分是新的。** 我们在 GitHub 借出的 Windows 测试电脑上试它，Claude 用的是替身，还没有人在自己的电脑上用过。如果哪里不对，请把它说的话写进 issue 告诉我们。
- **那里还缺几样：** 电脑的数字（处理器、内存、显卡、磁盘，还有每个项目占多少）、程序和服务的列表、会话干了多久、图片的小预览、语音、大任务排队、派 Gemini 和 DeepSeek 做事，还有让 Codex 当总控。网页在这些地方都会说明，“硬件与服务”里列着全部。
- **页面只在那台电脑上打开。** 在 Windows 上，`setup` 不接受 https 地址。想用手机或别的电脑打开，要自己用 `bin\hub.cmd serve --tcp 127.0.0.1:8190` 启动页面，前面再放一个代理，见 [docs/security.md](docs/security.md)（英文）。这在 Windows 上还没有人试过。
- **请克隆到自己的用户文件夹里。** 放在别处，这台电脑的别的账号也许能读到。

### 用 WSL 2

WSL 2 是微软给 Windows 10（2004 或更新的版本）和 11 提供的 Linux。在里面，Hub 和在 Linux 上一样齐全。

1. [安装 WSL](https://learn.microsoft.com/zh-cn/windows/wsl/install)：用管理员身份打开 PowerShell，运行 `wsl --install`，然后重启。装好的是 Ubuntu 和 WSL 2。
2. 打开 Ubuntu，建好 Linux 用户。在 Ubuntu 里按上面的方法检查 Git 和 Python，AI 程序也装在这里。
3. 在 Ubuntu 里克隆和运行 Hub。放在自己的 Linux 主目录里，不要放在 `/mnt/c` 下面：从 Linux 读写 Windows 盘上的文件[比较慢](https://learn.microsoft.com/zh-cn/windows/wsl/filesystems)。
4. 在 Windows 的浏览器里打开它打印的地址。WSL 会[把 `localhost` 接过去](https://learn.microsoft.com/zh-cn/windows/wsl/networking)。

`bin/hub setup` 的后台服务需要 systemd。`wsl --install` 装的当前版 Ubuntu [默认就开着](https://learn.microsoft.com/zh-cn/windows/wsl/systemd)。没开的话，`bin/hub setup --check` 会告诉你。

有两件事要先知道：

- **WSL 我们还没有在 Windows 电脑上试过。** 这一部分是照微软的文档写的。
- **没有终端开着的时候，WSL 可能会停掉里面的 Linux，Hub 也就跟着停了。** 微软写明，[systemd 服务不会让它一直开着](https://learn.microsoft.com/zh-cn/windows/wsl/systemd)。所以想让 Hub 运行，就留一个 Ubuntu 窗口开着。

## 能做什么

### 一直在的对话

每个项目有一个长期的对话。可以发文件和图片，它还在做的时候也能补一句，之后的步骤就接在你最新那条下面。它给你的声音和视频能在对话里直接放，也能下载。它开的帮手列在下面。点输入框旁边的头像，可以换模型和思考强度。

你打的字在服务器收到之前一直留着，刷新页面也不会丢。正在写的回答，点一下就能停。

符合条件的对话可以选 Claude Code 或 Codex 当总控。项目自己开的其他 AI 也能放进来，比如用 Gemini 或 Grok 做审查：[docs/session-bridge.md](docs/session-bridge.md)（英文）。
要移走项目自己开的对话，点旁边的“••• → 从左边移走”并确认。对话内容保留。Hub 会通知项目总控，由它处理仍在运行的程序。需要时点“已移走的 → 放回左边”。

总控把你的话转给另一个项目时，Hub 会在副本上加标记。点“你的原话”回到原消息，找到要收回的项目，点“收回”。对方还没读到的就不再送达，已经收到的会收到停止通知。已经做完的工作保留。

### 谁在做什么

任务页把所有项目从上到下排开：总控自己写的近况、各种状态的任务数，还有正在干活的每一位，连同任务、模型、强度和开始时间。看不出是谁在做的，页面会直说，不去猜。

![任务页：所有项目共有十个在干活，下面是其中一个项目的任务，有一个在等回答](docs/pictures/tasks.webp)

### 要你定的事排成一张清单

总控自行决定在已有权限内用什么工具、读什么。只有公开到外网、破坏性改动、新增花费、要你亲自做的管理员操作，以及只有你能定的喜好或产品选择，才会问你。

待你决定的排在前面，每张卡片只显示一个短句。过去的回答默认收起。点开问题就能看到为什么要定、花不花钱、你回答之前它先做什么、总控建议选哪个。可以选一个，自己写，先反问一句，或者以后再说。要你自己在终端里敲的命令写在同一张卡片上，点一下就复制。没有回答，永远不算同意。

![一个问题和两个选项，其中一个是建议的，另一个标明要花钱](docs/pictures/decisions.webp)

### 汇报，和跟着走的小窗

做完一件大事，总控在标题里写明结果，下面是链接。点“详情”看正文和图片。另一张清单列出你提过的要求，以及后来变成了哪些任务。圆圆的小人在任何页面都能打开小窗，可以一边看汇报一边说。

图片另有一页：几个方案并排放，可以选定、退回或者讨论。

![汇报列表，上面开着和另一个项目总控的小窗](docs/pictures/reports.webp)

### 每天早上一份汇报

需要的话，Hub 每天问一次各个总控：做完了什么，试了什么、结果怎样，卡在哪里，然后在你定的时间合成一份汇报。先用不超过 120 个词说清做完的、正在做的、等你的和有风险的事。点“详情”看其余内容。在 `config/hub.json` 里写 `"morning": {"at": "08:00", "zone": "Asia/Shanghai"}` 就打开。

### 插件“中英互译”：你说中文，AI 用英文干活

**有什么用。** 同样的内容，写成英文用的 Token 通常少一些，翻译本身也要用一点。你照样写中文、读中文：你打的中文会写成英文提示词再发出去，原话跟着消息一起保留；AI 用英文写的回答、问题和任务在页面上显示成中文，点一下可以看原文。两半各有一个开关，可以只用一半。

**怎么打开。** 打开“设置 → 语言 → 更多”，点一下开关，页面马上就变。也可以在终端运行 `bin/hub plugin language on`。用命令开关后要刷新已打开的页面。第一次运行 `bin/hub setup` 选了中文的话，它会问你一次。打开“AI 写英文，我读中文”以后，每个对话从下次启动起用英文写。

**谁会看到这些文字。** 默认情况下，填了 DeepSeek 的密钥（`bin/hub setup deepseek`），就由它的 API 翻译，文字会发给 DeepSeek。没有密钥就都由 Claude 翻译，文字会发给 Claude，算在它的额度里。有密钥时，如果 DeepSeek 没有回答，你写的话也会交给 Claude。标明是代码的内容两家都不发。写进 `config/hub.json` 里 `claude_only` 的项目只交给 Claude。

只想用 DeepSeek V4.1 Flash 时，请在 `config/hub.json` 里设置 `"translation_flash_only": true`，运行 `bin/hub setup translate` 配置单独的密钥，再重启 Hub 和对话。此模式下，排除的项目和只允许 Claude 的项目都不翻译。

**花多少钱。** DeepSeek 按量收费，卡片上写着近 24 小时用了多少。把 AI 写的内容译成中文时，近 24 小时的估算费用达到 $3 就暂停新的 DeepSeek 翻译。已经开始的翻译仍会计费，总额可能超过 $3。你发出的提示词另计。Claude 翻译的算在你的订阅额度里。

**怎么关掉。** 还是那个开关，或者 `bin/hub plugin language off`。如果是在 `bin/hub setup` 里打开的，AI 的语言也设成了英文，想让它们用中文写，就把 `config/hub.json` 里的 `language` 写成 `"Simplified Chinese"`，再重启 Hub 和对话。

不用开关，在 `config/hub.json` 里写 `"prompts": "en"` 和 `"shown": "zh"` 也一样，直到有人动过开关，之后以开关为准。详见 [docs/language.md](docs/language.md)（英文）。

### 文件、Git 和 MCP 工具

三个只读的页面：项目里的文件，Git 文件夹的状态，以及它的 AI 能用哪些 MCP 服务器。通常放密码或密钥的文件不会列出来。

### 简报，和有人代班

每个总控都有一份简报：目标、进展、下一步、你定过的事、不能碰的东西。页面会补上自己读得到的，比如没做完的任务和版本，简报旧了也会提醒。

- **会话太长了。** 页面会标出来，并写好请总控准备交班的那句话。什么时候换，由你定。
- **切换总控。** 允许切换的项目可以在 Claude 和 Codex 之间切换。切换前先看清权限。新总控会收到简报和对话记录。
  全权时 Codex 可以提交、部署、联网和启动服务。
  原有的限制、暂停和独立签核要求都保留。要切换的账号未登录或额度已用完，请先登录或等额度恢复再切换。

![Codex 当一个项目的总控，手下有一个帮手在干活](docs/pictures/stand-in.webp)

### 每个账号还剩多少

页面会显示能查到的额度和恢复时间，每周的用量可以对照剩余时间看。DeepSeek 显示余额，没有恢复时间。下面是各项目最近一小时、一天或一周用的 Token。数字来自这些 AI 程序在本机留下的记录，只取数量、时间、模型名和文件夹，从不取文字。Grok 的读数要自己填。

在用量页点「提前更新」，按设备当地时间填写，或运行 `bin/hub usage reset codex tomorrow at 4 pm`。命令按洛杉矶时间算，只写时间表示今天，也可以指定星期几或日期。用 `clear` 取消。这个计划不改变服务商的限制。读数确认回落后计划自动取消。一分钟内回落或降到零时，要等下一次周额度读数确认。

Codex 卡片根据洛杉矶当天至少一小时的读数，估算更新时还剩多少。预计还剩至少 10% 时，总控对话会在更新前 6、3、1 小时各提醒一次。预测和提醒都需要新读数。有助手工时记录时，卡片还会估算更新前用到 97% 共需多少助手。同一账号的其他用量会影响估算。

![Claude、Codex、Gemini、Grok 和 DeepSeek 的额度卡片](docs/pictures/usage.webp)

### 每个项目占用多少电脑资源

按项目看 CPU、内存和 NVIDIA 显卡，带最近一小时的曲线，还会列出可能卡住的任务。`bin/heavy 命令` 让编译和测试排队，十个 Agent 就不会同时开十个编译。

![各项目占用的 CPU、内存、显卡计算和显存](docs/pictures/computer.webp)

### 在页面上开新项目

填写项目名称和第一句话，选 Claude 或 Codex 带这个项目。默认选 Claude，隐私设置只允许 Claude 的项目不能改选 Codex。**更多** 旁边是建议的文件夹名，展开后可以改名、选已有文件夹，或调整模型和推理强度。主机总控负责审核。在**提交过的项目**里查看建项进度和首次答复的状态。

### 自己的样子

55 张壁纸，可以用在整个 Hub、一个项目或者单独一个对话，也可以每天换一张，另外有 20 张对话头像，每家 AI 还有一个小人。图片列表下面的“上传”可以加自己的图：浏览器先重画一遍，所以拍摄地点这类信息不会带进来。每张都能下载。亮度和透明度自己调。这些图是用 AI 为这个项目画的，其中一部分照着别的作者设计的人物画，所以有[单独的许可证](LICENSE-PICTURES.md)，不能商用。页面默认是英文，在设置里点一下就换成中文。

打开“设置 → 外观 → 背景 → 选图片”，展开“已删除”的列表，点“放回来”。如果删掉的是组里最后一张，组也会一起回来。`bin/hub wallpapers` 可以列出已删除的图片。

![外观设置：给一个对话、一个项目或整个 Hub 换壁纸](docs/pictures/wallpapers.webp)

### 手机上

先设好[私人入口](docs/security.md#ways-to-reach-the-hub)：在手机上，`127.0.0.1` 指的是手机自己。在服务器上运行 `bin/hub login`，用手机浏览器打开链接、扫二维码或输入短码。每个浏览器各登录一次。400 天没有打开，或者清除了浏览器数据，就要重新登录。设备丢失时，在另一台已登录的设备上打开“设置 → 权限和登录 → 设备”，点“移除”，四秒内点“再点一次”。确认设备已从列表消失，再按[设备丢失指南](docs/security.md#a-computer-is-lost)处理。

断网时请保持对话打开，不要改动消息。恢复连接后最多自动重试 3 次。再次发送前先查看对话。菜单里有一个“强光下看”的开关。

<p align="center">
  <img src="docs/pictures/phone-chat.webp" width="300" alt="手机上的对话，有前后对比图和一张表">
  &nbsp;&nbsp;
  <img src="docs/pictures/phone-decisions.webp" width="300" alt="手机上的一个待决定的问题，带三个方案的图">
</p>

## 用在自己的项目上

按 Ctrl+C 结束演示。在 Linux 里安装 [Claude Code](https://code.claude.com/docs/en/setup)，然后在 Hub 目录里运行

```
bin/hub setup --check
bin/hub setup
```

先选语言、名字、项目目录和页面地址。向导会帮你登录已安装的 AI 程序。**向导建立第一个对话需要 Claude。** 如果跳过了第一个项目，请安装 Claude Code，登录后再运行 `bin/hub setup`。其他账号可以跳过。

向导会在写入设置和启动服务前询问。没有 systemd 时，请把列出的命令分别放在不同的终端里运行，保持终端开启。页面启动后再打开登录链接。要新链接就运行 `bin/hub login`。向导不安装软件包，按 Ctrl+C 可以停下，再运行就能继续。

[docs/setup.md](docs/setup.md)（英文）写了怎样自己一步步来，以及没有 systemd 时怎么办。

**这部分是新的。** 整个过程用 AI 程序和 systemd 的替身从头到尾试过，还没有在第二台服务器上用真的账号试过。看演示用不着它。

### 接上你的 AI 账号

Hub 自己不带 AI，也不卖 AI，用的是你在服务器上登录的账号，条款和费用按各家的来。

| | 在 Hub 里 | 登录命令 |
|---|---|---|
| Claude | 可当总控和助手，安装时先接它 | `claude auth login` |
| Codex | 可在允许的项目里当总控或助手 | `codex login --device-auth` |
| Gemini | 当助手 | `AGY_CLI_FORCE_FILE_TOKEN_STORAGE=1 agy login --no-browser` |
| Grok | 当助手 | `grok-xai login --device-auth` 或 `grok login --device-auth` |
| DeepSeek | 当助手，按量付费 | `bin/hub setup deepseek` |

每家的程序要你自己从官方页面安装，也由你自己在终端或浏览器里登录。`bin/hub setup` 会替你打开这些登录，`bin/hub setup claude` 只接一家。页面的“设置 → 权限和登录 → AI 账号”里能看到每个账号的状态。Hub 从不接触这些程序的密码、验证码或令牌。只有 DeepSeek 的密钥要在 setup 里输入，存在只有你能读的文件里。官方安装页和怎样再加一家，见 [docs/providers.md](docs/providers.md)（英文）。

### 开始对话之前

- Claude Code 使用 `auto` 权限模式，执行命令前会自动检查。一律拒绝的有 `sudo`、`su`、`pkexec` 和 `doas`。
- 它用的是你 Claude 账号的额度，默认是 Opus 5.6、强度 `xhigh`，两样都能在页面上改。setup 建好的对话会等你的第一条消息，在那之前不花额度。
- Codex 可选。对于带自定义 `code` 模块的项目，`bin/codex-window` 加上 `--standby` 可能让 Codex 读写你所有的文件。要限制助手或审查员的权限，请同时使用 `--workspace-only` 和 `--folder`。在 `config/stand-in.json` 中，为要启用的内置项目填写 `"full"`，见 `demo/config/stand-in.json`。新加的项目启用后也有相同的总控权限。设为 `"list": true` 可关闭登录文件和 `ops/closed-paths.txt` 列出的路径。其他封闭路径写在 `closed` 中。条目缺少 `full` 就不能切换。
  即使是已有的目录，Codex 默认也能直接修改文件、运行程序并部署。见[权限设置](docs/providers.md)。
  如需自定义清单，在项目目录中创建 `ops/closed-paths.txt`，每行写一个名称或相对路径。登录文件和密钥默认不开放。仅允许 Claude 的项目仍由 Claude 负责。

AI 给你写字用的语言由 `config/hub.json` 里的 `language` 决定，和页面的语言是分开的。

页面会显示 Linux 能报告的温度和风扇。想自己挑几个、过热时收到提醒，就写在 `sensors` 里，例如 `{"label": "处理器", "chip": "coretemp", "sensor": "Package id 0", "warn": 85, "crit": 95}`。

## 怎么搭的

```
 browser, phone
      │  HTTP
      ▼
 bin/hub serve ─────────── reads ──▶  task boards of the projects,
 hub/         page, API               Git, /proc, nvidia-smi,
 controller/  sign-in, chats          usage records of the AIs
      │
      ▼
 data/hub.sqlite3          chats, questions, reports, briefs, usage
      ▲
      │
 controller.desk ID ─────  starts ──▶ Claude Code or Codex
 one process per chat                 in the folder of the project
```

- 服务器只用 Python 标准库。对话、计划和汇报存在 SQLite 文件 `data/hub.sqlite3` 里。请备份整个 `data/` 目录，包括附件、壁纸和每日数据库副本（`data/backups`）和[图片文件](docs/picture-files.md)（`data/objects`、`data/backups/objects`）。另存 `config/hub.json` 和各项目目录，任务板在项目里。
- 页面是普通的 HTML、CSS 和 JavaScript，不用编译，也不从别处加载东西。
- 页面和对话是分开的进程。重启页面时，AI 照样干活。
- 每个项目自己维护任务板，就是它文件夹里的 `agents/board.json`（`agents` 是设置里的 `slug`）。页面只读，不写。

在新克隆的目录里运行测试：`python3 -B -m unittest discover -s tests`。部分页面测试需要 Node.js。

## 安全

登录的人能通过 AI 做你的账号能做的一切。所以 Hub 自己从不监听外部网络，只在服务器本机能打开，除非你在前面放上 Tailscale、SSH 隧道或带 HTTPS 的代理。

这样做之前先读 [docs/security.md](docs/security.md)（英文），设备丢了该怎么办也写在里面。

## 还缺什么

- **iPhone。** 手机页面是在 Chrome 和 Safari 的内核里按手机大小检查的，没有在真的 iPhone 上试过。
- **多人使用。** 一台服务器只给一个人用。
- **会动的小人。** 每家 AI 的小人现在是几张不动的图，按状态换。
- **别的系统。** 只在一台 Linux 服务器上用 Chrome 试过，[Windows](#在-windows-上) 上正在试用。

## 语言

页面、演示、终端和代码都是英文。页面和演示也有中文，终端里的提示和默认规则只有英文。做法见 [docs/language.md](docs/language.md)（英文）。

## 许可证

代码用 [MIT](LICENSE)。壁纸、头像和小人用 [CC BY-NC-SA 4.0](LICENSE-PICTURES.md)，人物照 [ZipZipPipe](https://space.bilibili.com/4168597) 的设计再创作，其中鲸鱼娘来自 [@上善无形](https://space.bilibili.com/4456176) 的原创角色。Claude、Codex、Gemini、Grok、DeepSeek 是各家公司的名字，这个项目和它们没有关系。

## 每天备份到另一块磁盘

请自己挂载可信的 Linux 磁盘并安排写入权限。用 ext4 或 XFS，挂载路径不要有空格。
在用 Git 克隆的目录里运行 `bin/hub setup`。需要用户服务、`ionice` 和足够的空间。请留给向导创建 `agents-copy`（或 `SLUG-copy`）目录。找到合适的磁盘时向导会问一次。
文件和签名密钥都是明文，能保管好磁盘才选是。记下显示的目录，它保存在
`config/hub.json` 的 `copy_folder`。选否会记为 `false`，去掉这一项才会再问。
每天世界时 11:30 备份，关机错过会补做。用 `bin/hub setup --check` 看上次成功是多久前。

保留最近有备份的 14 天，以及最近有备份的 8 周和 12 个月里每周和每月的最后一份。其余旧备份会自动清理。需要长期保留的日期请另存。

每份包含最近完成的每日数据库及其图片文件、附件、壁纸、影片、安装包、设置、私有规则、暂停状态、
交接、签名密钥、用户服务和已提交的 Git 历史。数据库之后的改动可能丢失。项目和没提交的代码
请另存。AI 和设备都要重新登录。不同日期可能共用文件，不要改备份。

磁盘没挂载、同一块盘的另一个分区、空间不足或别人能读都会停下。复制后至少留出 20 GB 或
全盘的 5%，取较大值。目录应属于你，权限为 700，上级目录不能让别人写。有些 U 盘不支持权限、硬链接或目录同步，
请换盘。保留旧备份，接回原盘或从别处腾空间。用 `systemctl --user status agents-copy.service`
看原因，把 agents 换成你的 slug。

### 在新电脑上恢复

用全新的 Linux 主目录和 Bash，先备好 Git、Python 3.12 和 ionice。不要启动 AI。
尽量只读挂载可信的原盘。能改脚本的人也能改校验值。依次输入备份目录的完整路径和
出事前的日期（年-月-日）。任何一步报错就停下。

<!-- disk restore -->
```bash
(
set -eu
umask 077
cd "$HOME"
read -r -p 'Copy folder  ' disk
read -r -p 'Day YYYY-MM-DD  ' day
[[ $disk = /* && $day =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]] || exit 1
test ! -e agent-hub && test ! -L agent-hub || exit 1
mkdir hub-rescue
/usr/bin/python3 -I -B "$disk/$day/second_copy.py" "$disk" --restore "$day" "$HOME/hub-rescue"
git clone hub-rescue/hub.bundle agent-hub
saved=$(git bundle list-heads hub-rescue/hub.bundle HEAD)
test "$saved" = "$(git -C agent-hub rev-parse HEAD) HEAD"
git -C agent-hub log -1 --oneline
git -C agent-hub fsck --full
for name in config private data .work; do
    if test -d "hub-rescue/$name"; then cp -a "hub-rescue/$name" agent-hub/; fi
done
cd agent-hub
set -- data/backups/hub-????-??-??.sqlite3
test "$#" = 1 && test -s "$1" || exit 1
for file in data/hub.sqlite3{,-wal,-journal,-shm}; do
    test ! -e "$file" && test ! -L "$file" || exit 1
done
install -m 600 "$1" data/hub.sqlite3
)
```

保留 `~/hub-rescue`，核对里面的服务文件。把项目放回原处，检查
`~/agent-hub/config/hub.json` (`address`)、登录方式和暂停状态。磁盘就绪前不要开定时器 (`"copy_folder": false`)。
核对未完成的任务和待发送的消息后，运行 `cd ~/agent-hub`，再运行 `bin/hub setup`
重新登录并设置服务。检查最近的对话和附件。拿不准就不要重发。
