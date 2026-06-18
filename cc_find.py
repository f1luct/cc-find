#!/usr/bin/env python3
"""cc-find — 按真实目录树浏览 Claude Code 历史对话，选中后打印 resume 命令。

用法:
    cc-find [起始目录]         # 交互式 TUI，默认从当前目录开始
    cc-find --dump [目录]      # 非交互：打印某目录下会看到的内容（调试用）
    cc-find --reindex          # 强制重建缓存
    （或直接 python cc_find.py ...）

数据来源: ~/.claude/projects/<编码目录>/<session-id>.jsonl
每条消息都记录了真实 cwd，据此还原出目录树。
跨平台：Windows / macOS / Linux 通用（按键读取与剪贴板按平台适配）。
"""
import json
import os
import shutil
import sys
import time
import unicodedata

HOME = os.path.expanduser("~")
PROJECTS_DIR = os.path.join(HOME, ".claude", "projects")
CACHE_FILE = os.path.join(HOME, ".claude", ".cc-find-cache.json")

# ---------- 数据层：扫描 + 增量缓存 ----------

def _norm(p):
    """归一化路径用于比较（Windows 不区分大小写）。"""
    return os.path.normcase(os.path.normpath(p))


def _relative_time(ts):
    """把时间戳转成 '3 周前' 这样的相对描述。"""
    diff = time.time() - ts
    if diff < 60:
        return "刚刚"
    if diff < 3600:
        return f"{int(diff / 60)} 分钟前"
    if diff < 86400:
        return f"{int(diff / 3600)} 小时前"
    days = diff / 86400
    if days < 7:
        return f"{int(days)} 天前"
    if days < 30:
        return f"{int(days / 7)} 周前"
    if days < 365:
        return f"{int(days / 30)} 个月前"
    return f"{int(days / 365)} 年前"


def _extract_text(content):
    """从 message.content 抽出纯文本（content 可能是 str 或 block 数组）。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text", ""))
        return "\n".join(parts)
    return ""


def _is_junk(text):
    t = text.strip()
    if not t:
        return True
    for prefix in ("<system-reminder>", "<command-", "<local-command", "Caveat:"):
        if t.startswith(prefix):
            return True
    return False


def parse_file(path):
    """读取单个 jsonl，抽取元数据。用子串预判避免对每行都做 json 解析。"""
    cwd = None
    title = None       # 用户 /rename 的标题（custom-title）
    ai_title = None    # Claude 自动生成的标题（ai-title），即 /resume 显示的那个
    preview = None
    msgs = 0
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if cwd is None and '"cwd"' in line:
                    try:
                        cwd = json.loads(line).get("cwd")
                    except Exception:
                        pass
                if '"custom-title"' in line:
                    try:
                        ct = json.loads(line).get("customTitle")
                        if ct:
                            title = ct  # 取最后一个 rename
                    except Exception:
                        pass
                if '"aiTitle"' in line:
                    try:
                        at = json.loads(line).get("aiTitle")
                        if at:
                            ai_title = at  # 取最后一个
                    except Exception:
                        pass
                if '"type":"user"' in line or '"type": "user"' in line:
                    try:
                        obj = json.loads(line)
                        if obj.get("type") == "user" and not obj.get("isMeta") and not obj.get("isSidechain"):
                            msgs += 1
                            if preview is None:
                                txt = _extract_text(obj.get("message", {}).get("content"))
                                if not _is_junk(txt):
                                    preview = " ".join(txt.split())[:120]
                    except Exception:
                        pass
                elif '"type":"assistant"' in line or '"type": "assistant"' in line:
                    msgs += 1
    except Exception:
        pass
    return {"cwd": cwd, "title": title, "ai_title": ai_title, "preview": preview, "msgs": msgs}


def build_index(force=False):
    """返回 session 记录列表，使用按 mtime 的增量缓存。"""
    cache = {}
    if not force and os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                cache = json.load(f)
        except Exception:
            cache = {}

    records = []
    seen_paths = set()
    if os.path.isdir(PROJECTS_DIR):
        for proj in os.listdir(PROJECTS_DIR):
            pdir = os.path.join(PROJECTS_DIR, proj)
            if not os.path.isdir(pdir):
                continue
            for name in os.listdir(pdir):
                if not name.endswith(".jsonl"):
                    continue
                path = os.path.join(pdir, name)
                seen_paths.add(path)
                try:
                    mtime = os.path.getmtime(path)
                except OSError:
                    continue
                ent = cache.get(path)
                if not ent or ent.get("mtime") != mtime:
                    meta = parse_file(path)
                    ent = {"mtime": mtime, **meta}
                    cache[path] = ent
                if not ent.get("cwd"):
                    continue  # 无法定位到目录，跳过
                records.append({
                    "sid": name[:-len(".jsonl")],
                    "cwd": ent["cwd"],
                    "title": ent.get("title"),
                    "ai_title": ent.get("ai_title"),
                    "preview": ent.get("preview"),
                    "msgs": ent.get("msgs", 0),
                    "mtime": mtime,
                    "path": path,
                })

    # 清理已删除的文件
    for p in list(cache.keys()):
        if p not in seen_paths:
            del cache[p]
    try:
        with open(CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(cache, f)
    except Exception:
        pass
    return records


# ---------- 视图层：把记录组织成某目录下的列表 ----------

def build_items(current, records):
    """返回当前目录下要展示的条目：上级、子目录(带递归计数)、本目录的 chat。"""
    here = []            # 本目录的 chat
    child_counts = {}    # 子目录名 -> [递归 chat 数, 代表性原始全路径]
    for r in records:
        cwd = r["cwd"]
        try:
            rel = os.path.relpath(cwd, current)
        except ValueError:
            continue  # 不同盘符
        if rel == ".":
            here.append(r)
        elif not rel.startswith(".."):
            child = rel.split(os.sep)[0]
            full = os.path.join(current, child)
            if child not in child_counts:
                child_counts[child] = [0, full]
            child_counts[child][0] += 1

    items = []
    parent = os.path.dirname(current)
    if parent and parent != current:
        items.append({"kind": "up", "label": ".. (返回上级)", "payload": parent})

    for child in sorted(child_counts, key=str.lower):
        cnt, full = child_counts[child]
        items.append({
            "kind": "dir",
            "label": f"[+] {child}{os.sep}   ({cnt} 个对话)",
            "payload": full,
        })

    for r in sorted(here, key=lambda x: x["mtime"], reverse=True):
        # 标题优先级：用户改名 > Claude 自动标题 > 首条消息 > 会话 id
        title = r["title"] or r["ai_title"] or r["preview"] or r["sid"]
        meta = f'{_pad(_relative_time(r["mtime"]), 7)} · {r["msgs"]} 条消息'
        items.append({
            "kind": "chat",
            "label": f"{_pad(title, 48)}  ·  {meta}",
            "payload": r["sid"],
            "rec": r,
        })
    return items


# ---------- 展示宽度工具 ----------

def _disp_width(s):
    """字符串的终端显示宽度（CJK 字符算 2 格）。"""
    return sum(2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in s)


def _truncate(s, maxw):
    """按显示宽度截断（CJK 字符算 2 格），避免超宽换行导致的闪烁/错位。"""
    w = 0
    out = []
    for c in s:
        cw = 2 if unicodedata.east_asian_width(c) in ("W", "F") else 1
        if w + cw > maxw:
            break
        out.append(c)
        w += cw
    return "".join(out)


def _pad(s, width):
    """截断到 width 显示宽度后用空格补齐，用于列对齐（兼容 CJK 双宽）。"""
    s = _truncate(s, width)
    return s + " " * (width - _disp_width(s))


# ---------- 交互层：自带 TUI（ANSI，无外部依赖；按键/剪贴板按平台适配） ----------

def read_key():
    """读取一个按键，归一化成 UP/DOWN/LEFT/RIGHT/ENTER/ESC/BACKSPACE 或单字符。"""
    if os.name == "nt":
        return _read_key_windows()
    return _read_key_unix()


def _read_key_windows():
    import msvcrt
    ch = msvcrt.getwch()
    if ch in ("\x00", "\xe0"):  # 方向键等特殊键的前缀
        ch2 = msvcrt.getwch()
        return {"H": "UP", "P": "DOWN", "K": "LEFT", "M": "RIGHT"}.get(ch2, "OTHER")
    if ch == "\r":
        return "ENTER"
    if ch == "\x1b":
        return "ESC"
    if ch == "\x08":
        return "BACKSPACE"
    return ch


def _read_key_unix():
    import select
    import termios
    import tty
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        ch = os.read(fd, 1).decode("utf-8", "ignore")
        if ch == "\x1b":
            # 可能是方向键转义序列 ESC [ X；非阻塞读后续字节以区分裸 ESC
            if select.select([fd], [], [], 0.002)[0]:
                seq = os.read(fd, 1).decode("utf-8", "ignore")
                if seq in ("[", "O") and select.select([fd], [], [], 0.002)[0]:
                    code = os.read(fd, 1).decode("utf-8", "ignore")
                    return {"A": "UP", "B": "DOWN", "C": "RIGHT", "D": "LEFT"}.get(code, "OTHER")
                return "OTHER"
            return "ESC"
        if ch in ("\r", "\n"):
            return "ENTER"
        if ch in ("\x7f", "\x08"):
            return "BACKSPACE"
        return ch
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def render(current, items, idx):
    """单次缓冲写入：光标回到左上角逐行覆盖（行尾 \\x1b[K 擦除残留），不全屏清屏，所以不闪。"""
    cols = shutil.get_terminal_size((100, 30)).columns
    lines = [
        f"\x1b[1;36mcc-find\x1b[0m  当前目录: \x1b[33m{_truncate(current, max(10, cols - 12))}\x1b[0m",
        "\x1b[90m↑/↓(j/k) 移动 · Enter 进入/打开 · ←/u/Backspace 上级 · q/Esc 退出\x1b[0m",
        "\x1b[90m" + "-" * min(70, cols - 1) + "\x1b[0m",
    ]
    if not items:
        lines.append("  (此目录下没有对话)")
    for i, it in enumerate(items):
        marker = ">" if i == idx else " "
        text = _truncate(f" {marker} {it['label']}", cols - 1)
        if i == idx:
            text = f"\x1b[7m{text}\x1b[0m"
        lines.append(text)
    buf = "\x1b[H" + "".join(line + "\x1b[K\r\n" for line in lines) + "\x1b[J"
    sys.stdout.write(buf)
    sys.stdout.flush()


def copy_to_clipboard(text):
    """复制到系统剪贴板，按平台选用对应命令。失败返回 False（不影响主流程）。"""
    import subprocess
    try:
        if os.name == "nt":
            subprocess.run("clip", input=text.encode("utf-16-le"), check=True)
            return True
        if sys.platform == "darwin":
            subprocess.run("pbcopy", input=text.encode("utf-8"), check=True)
            return True
        # Linux：依次尝试 Wayland / X11 常见工具
        for cmd in (["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
            try:
                subprocess.run(cmd, input=text.encode("utf-8"), check=True)
                return True
            except FileNotFoundError:
                continue
        return False
    except Exception:
        return False


def tui(start_dir):
    if os.name == "nt":
        os.system("")  # 在 Windows 10+ 上启用 ANSI 转义（Unix 终端原生支持）
    records = build_index()
    current = os.path.abspath(start_dir)
    idx = 0
    result = None
    sys.stdout.write("\x1b[2J\x1b[H\x1b[?25l")  # 清屏一次 + 隐藏光标
    sys.stdout.flush()
    try:
        while True:
            items = build_items(current, records)
            if idx >= len(items):
                idx = max(0, len(items) - 1)
            render(current, items, idx)
            key = read_key()
            if key in ("q", "ESC"):
                break
            elif key in ("UP", "k"):
                if items:
                    idx = (idx - 1) % len(items)
            elif key in ("DOWN", "j"):
                if items:
                    idx = (idx + 1) % len(items)
            elif key in ("LEFT", "u", "BACKSPACE"):
                parent = os.path.dirname(current)
                if parent and parent != current:
                    current, idx = parent, 0
            elif key == "ENTER":
                if not items:
                    continue
                it = items[idx]
                if it["kind"] in ("up", "dir"):
                    current, idx = it["payload"], 0
                elif it["kind"] == "chat":
                    result = it["rec"]
                    break
    finally:
        sys.stdout.write("\x1b[?25h\x1b[2J\x1b[H")  # 恢复光标 + 清屏
        sys.stdout.flush()

    if result:
        r = result
        cmd = f'claude --dangerously-skip-permissions --resume {r["sid"]}'
        print("\x1b[1;32m已选择对话:\x1b[0m")
        print(f'  标题 : {r["title"] or r["ai_title"] or "(未命名)"}')
        print(f'  目录 : {r["cwd"]}')
        print(f'  预览 : {r["preview"] or ""}')
        print()
        print("\x1b[1m复制下面的命令回车执行即可恢复:\x1b[0m\n")
        print(f"  \x1b[36m{cmd}\x1b[0m\n")
        if copy_to_clipboard(cmd):
            print("\x1b[90m(已复制到剪贴板)\x1b[0m")


# ---------- 调试 / 入口 ----------

def dump(start_dir):
    records = build_index()
    current = os.path.abspath(start_dir)
    print(f"== 共索引到 {len(records)} 个对话 ==")
    print(f"== 当前目录: {current} ==")
    for it in build_items(current, records):
        print(f"[{it['kind']:4}] {it['label']}")


def main():
    args = sys.argv[1:]
    if args and args[0] == "--reindex":
        recs = build_index(force=True)
        print(f"已重建索引，共 {len(recs)} 个对话。")
        return
    if args and args[0] == "--dump":
        dump(args[1] if len(args) > 1 else os.getcwd())
        return
    start = args[0] if args else os.getcwd()
    tui(start)


if __name__ == "__main__":
    main()
