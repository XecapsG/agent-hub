# Agent Hub

[English](README.md)

把自己服务器上干活的所有 AI Agent 放进同一个页面。

![和一个项目的总控对话。左边是它的帮手和各自忙了多久，上面是各个账号和所有项目](docs/pictures/chat.webp)

每个项目有一个和你对话的 AI，叫**总控**。它把活分给帮手，维护任务板，遇到该你定的事就来问你。几个项目同时在做，你也能看清：

- 现在谁在干活，在做什么，用的哪个模型
- 哪些事在等你回答
- 上次看过之后，又做完了什么
- 每个 AI 账号还剩多少，是哪个项目在用
- 电脑在忙什么

## 一分钟先看看

有 Linux 和 Python 3.12 就够了，什么都不用装，也不需要任何账号。

```
git clone https://github.com/XecapsG/agent-hub.git
cd agent-hub
bin/hub demo --lang zh
```

打开 `http://127.0.0.1:8190`。换端口加 `--port 8191`。如果演示开在远处的服务器上，先在自己电脑上运行 `ssh -L 8190:127.0.0.1:8190 you@server`，再在自己电脑上打开同一个地址。

这是完整的页面，项目、对话和数字都是编的，回答来自事先写好的脚本，不连接任何 AI、账号或网络。按 Ctrl+C 结束，临时文件会一起删掉。不写 `--lang zh` 就是英文，这一页的图都来自英文的演示。

## 能做什么

### 一直在的对话

每个项目有一个长期的对话。可以发文件和图片，它还在做的时候也能补一句。它开的帮手列在下面。点输入框旁边的头像，可以换模型和思考强度。

总控用 Claude Code 运行。项目自己开的其他 AI 也能放进来，比如用 Gemini 或 Grok 做审查：[docs/session-bridge.md](docs/session-bridge.md)（英文）。

### 谁在做什么

任务页把所有项目从上到下排开：总控自己写的近况、各种状态的任务数，还有正在干活的每一位，连同任务、模型、强度和开始时间。看不出是谁在做的，页面会直说，不去猜。

![一个项目的任务总览：四个 Agent 在干活，写着模型和强度，还有一个问题在等回答](docs/pictures/tasks.webp)

### 要你定的事排成一张清单

AI 的问题不会淹没在对话里。每一条都写明为什么要定、花不花钱、你回答之前它先做什么、总控建议选哪个。可以选一个，自己写，先反问一句，或者以后再说。没有回答，永远不算同意。

![一个问题和两个选项，其中一个是建议的，另一个标明要花钱](docs/pictures/decisions.webp)

### 汇报，和跟着走的小窗

做完一件大事，总控写一份带图的短汇报。另一张清单列出你提过的要求，以及后来变成了哪些任务。圆圆的小人在任何页面都能打开小窗，可以一边看汇报一边说。

图片另有一页：几个方案并排放，可以选定、退回或者讨论。

![汇报列表，上面开着和另一个项目总控的小窗](docs/pictures/reports.webp)

### 简报，和有人代班

每个总控都有一份简报：目标、进展、下一步、你定过的事、不能碰的东西。页面会补上自己读得到的，比如没做完的任务和版本，简报旧了也会提醒。

- **会话太长了。** 页面会标出来，并写好请总控准备交班的那句话。什么时候换，由你定。
- **Claude 的额度用完了。** 点一下，Codex 来代班。它先读简报，只在项目的一份副本里、自己的分支上干活，不能合并、上线或发布。Claude 回来时会拿到一份经过说明。

![Codex 正在一个项目里代班，旁边有把 Claude 请回来的按钮](docs/pictures/stand-in.webp)

### 每个账号还剩多少

每个账号的额度、恢复时间，以及用得是不是比日子过得快。下面是各项目最近一小时、一天或一周用的 Token。数字来自这些 AI 程序在本机留下的记录，只取数量、时间、模型名和文件夹，从不取文字。Grok 的读数要自己填。

![Claude、Codex、Gemini、Grok 和 DeepSeek 的额度卡片](docs/pictures/usage.webp)

### 每个项目占了多少电脑

按项目看 CPU、内存和 NVIDIA 显卡，带最近一小时的曲线，还会列出可能卡住的任务。`bin/heavy 命令` 让编译和测试排队，十个 Agent 就不会同时开十个编译。

![各项目占用的 CPU、内存、显卡计算和显存](docs/pictures/computer.webp)

### 在页面上开新项目

写下想做什么，选一个文件夹，服务器的总控会建好工作区，再给它配一个自己的总控。“新建 Agent”是请总控再开一个帮手。

### 自己的样子

六张壁纸，可以用在整个 Hub、一个项目或者单独一个对话，也可以每天换一张。亮度和透明度自己调。壁纸都是风景，用 OpenAI 的画图功能按文字描述专门画的，许可证和代码相同。页面默认是英文，在设置里点一下就换成中文。

![设置：语言、壁纸、亮度和透明度](docs/pictures/wallpapers.webp)

### 手机上

同一个页面，功能都在。每台设备用链接、二维码或短码登录一次，之后一直有效，直到你移除它。

<p align="center">
  <img src="docs/pictures/phone-chat.webp" width="300" alt="手机上的对话，有前后对比图和一张表">
  &nbsp;&nbsp;
  <img src="docs/pictures/phone-decisions.webp" width="300" alt="手机上的一个待决定的问题，带三个方案的图">
</p>

## 用在自己的项目上

**这部分还没做完。** 演示今天就能用。接自己的项目还在做，之后的更新会带来一步步引导的 `bin/hub setup`。在那之前：

- **能用的：** 看自己项目的页面、登录、电脑占用、用量、计划。
- **还不能用的：** 和服务器总控（`host`）的对话，所以也不能在页面上开新项目。项目的文件夹如果不是直接放在主目录下，Hub 会启动不了。
- **还没在第二台服务器上试过的：** 和自己项目的对话。

想先试试的话，需要熟悉终端。

1. 把 `config/example.json` 复制成 `config/hub.json`，在 `owners` 里写上自己，在 `workspaces` 里写上项目，`folder` 是主目录下那个文件夹的名字。把 `language` 改成 `"Simplified Chinese"`，AI 就用中文给你写。
2. 运行 `bin/hub serve`。
3. 在另一个终端运行 `bin/hub login`，打开它给的链接。这个浏览器会被记住。
4. 项目的总控需要已经登录的 [Claude Code](https://code.claude.com/docs)，装在 `~/.local/bin/claude`。启动之前请先知道：

   - 它一启动就会开始一轮工作，用的是你 Claude 账号的额度，默认是 Opus 5.6、强度 `xhigh`，两样都能在页面上改。
   - 它用 `auto` 权限模式：执行命令之前不会问任何人。一律拒绝的只有 `sudo`、`su`、`pkexec` 和 `doas`。

   ```
   python3 -B -m controller.desk first
   ```

   `first` 是工作区的 `id`。这条命令开着，总控就在。
5. 想让 Codex 代班才需要 Codex。Hub 自己的工具给已配置的项目打开的 Codex 会话，能读写你所有的文件，不只是项目的文件夹。需要代班的话，写一份 `config/stand-in.json`，按项目列出 Codex 不能看的文件，例子在 `demo/config/stand-in.json`。没写进去的项目不能代班。

AI 给你写字用的语言，和页面的语言是分开的。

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
 controller.desk ID ─────  starts ──▶ Claude Code, or Codex standing in
 one process per chat                 in the folder of the project
```

- 服务器只用 Python 标准库。除了附件，所有内容都在一个 SQLite 文件里。
- 页面是普通的 HTML、CSS 和 JavaScript，不用编译，也不从别处加载东西。
- 页面和对话是分开的进程。重启页面时，AI 照样干活。
- 每个项目自己维护任务板，就是它文件夹里的 `agents/board.json`。页面只读，不写。

运行测试：`python3 -m unittest discover -s tests`。

## 安全

登录的人能通过 AI 做你的账号能做的一切。所以 Hub 自己从不监听外部网络，只在服务器本机能打开，除非你在前面放上 Tailscale、SSH 隧道或带 HTTPS 的代理。

这样做之前先读 [docs/security.md](docs/security.md)（英文），设备丢了该怎么办也写在里面。

## 还缺什么

- **引导安装。** 接自己的项目还没做完，见[上面](#用在自己的项目上)。
- **语音输入。** 页面能录音，也有按钮，但配套的语音识别不在这个版本里。
- **多人使用。** 一台服务器只给一个人用。
- **画好的角色。** 现在每个 AI 只有一张简单的脸。
- **别的系统。** 只在一台 Linux 服务器上用 Chrome 试过。

## 语言

页面、演示、终端和代码都是英文。页面和演示也有中文，终端里的提示和默认规则只有英文。做法见 [docs/language.md](docs/language.md)（英文）。

## 许可证

[MIT](LICENSE)。Claude、Codex、Gemini、Grok、DeepSeek 是各家公司的名字，这个项目和它们没有关系。
