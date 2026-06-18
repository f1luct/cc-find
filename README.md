# cc-find

按**真实目录树**浏览 Claude Code 历史对话，选中后打印 `claude --resume <id>` 命令。

零外部依赖，只需 Python 3.8+。数据来源 `~/.claude/projects/*/*.jsonl`，利用每条消息记录的真实 `cwd` 还原目录树——在哪个目录打开，就先看到那个目录的对话，以及各子文件夹里有几个对话，可逐层钻取。

跨平台：**Windows / macOS / Linux** 通用。

## 安装与运行

### 方式一：一条命令直接跑（推荐，需要 [uv](https://docs.astral.sh/uv/)）

```bash
uvx --from git+https://github.com/f1luct/cc-find cc-find
```

或先安装成常驻命令（uv / pipx 二选一）：

```bash
uv tool install git+https://github.com/f1luct/cc-find
pipx install git+https://github.com/f1luct/cc-find
```

之后任意目录敲 `cc-find` 即可。

### 方式二：clone 后直接跑脚本

```bash
git clone https://github.com/f1luct/cc-find
python cc-find/cc_find.py
```

## 用法

```bash
cc-find                 # 从当前目录开始浏览
cc-find /path/to/dir    # 指定起点
cc-find --dump <dir>    # 非交互打印（调试）
cc-find --reindex       # 强制重建缓存
```

## 按键

| 键 | 作用 |
|----|------|
| `↑/↓` 或 `j/k` | 移动选择 |
| `Enter` | 进入子文件夹 / 打开对话 |
| `←` / `u` / `Backspace` | 返回上级目录 |
| `q` / `Esc` | 退出 |

每个对话显示「标题 · 相对时间 · 消息数」。标题优先级：用户 `/rename` > Claude 自动标题(aiTitle) > 首条消息。

选中后会打印 `claude --dangerously-skip-permissions --resume <id>` 并复制到剪贴板，回车粘贴执行即可恢复。

## 剪贴板依赖（仅 Linux）

复制功能在各平台调用：Windows `clip`、macOS `pbcopy`（系统自带）、Linux 需要 `wl-copy`（Wayland）或 `xclip`/`xsel`（X11）其一。没有也不影响使用——命令仍会打印出来，手动复制即可。

## 缓存

索引缓存在 `~/.claude/.cc-find-cache.json`，按文件 mtime 增量更新——只有变动的 jsonl 会被重新解析，所以日常打开是秒开。
