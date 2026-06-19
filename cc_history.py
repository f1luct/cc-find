#!/usr/bin/env python3
"""cc-history — browse Claude Code conversation history as a directory tree.

Claude Code stores each conversation under the directory it was started in.
This tool reads those logs (~/.claude/projects/*/*.jsonl), reconstructs the
real directory tree from each message's recorded cwd, and lets you navigate it
to find and resume past conversations.

Usage:
    cc-history [dir]        interactive TUI, starting from dir (default: cwd)
    cc-history --dump dir   print what would be shown for dir (non-interactive)
    cc-history --reindex    rebuild the cache

Single file, no third-party dependencies. Works on Windows, macOS and Linux.
"""
import json
import os
import shutil
import sys
import time
import unicodedata

HOME = os.path.expanduser("~")
PROJECTS_DIR = os.path.join(HOME, ".claude", "projects")
CACHE_FILE = os.path.join(HOME, ".claude", ".cc-history-cache.json")

# ---------- data layer: scan + incremental cache ----------

def _relative_time(ts):
    """Turn a timestamp into a relative string like '3 weeks ago'."""
    diff = time.time() - ts
    if diff < 60:
        return "just now"
    if diff < 3600:
        return f"{int(diff // 60)} min ago"
    if diff < 86400:
        return f"{int(diff // 3600)} hr ago"
    days = int(diff // 86400)
    if days < 7:
        return f"{days} day{'s' if days != 1 else ''} ago"
    if days < 30:
        weeks = days // 7
        return f"{weeks} week{'s' if weeks != 1 else ''} ago"
    if days < 365:
        months = days // 30
        return f"{months} month{'s' if months != 1 else ''} ago"
    years = days // 365
    return f"{years} year{'s' if years != 1 else ''} ago"


def _extract_text(content):
    """Pull plain text out of message.content (a str or a list of blocks)."""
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
    """Read one jsonl and extract metadata. Substring pre-checks avoid parsing
    every line as JSON (some transcripts are tens of MB)."""
    cwd = None
    title = None       # user's /rename title (custom-title)
    ai_title = None    # Claude's generated title (ai-title) — what /resume shows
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
                            title = ct  # keep the last rename
                    except Exception:
                        pass
                if '"aiTitle"' in line:
                    try:
                        at = json.loads(line).get("aiTitle")
                        if at:
                            ai_title = at  # keep the last one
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
    """Return a list of session records, using an mtime-keyed incremental cache."""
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
                    continue  # can't place it in the tree, skip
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

    # drop entries for files that no longer exist
    for p in list(cache.keys()):
        if p not in seen_paths:
            del cache[p]
    try:
        with open(CACHE_FILE, "w", encoding="utf-8") as f:
            json.dump(cache, f)
    except Exception:
        pass
    return records


# ---------- view layer: organize records under a directory ----------

def build_items(current, records):
    """Build the rows shown for `current`: up, child dirs (recursive counts),
    and the conversations started in `current` itself."""
    here = []            # conversations in this directory
    child_counts = {}    # child name -> [recursive count, representative full path]
    for r in records:
        try:
            rel = os.path.relpath(r["cwd"], current)
        except ValueError:
            continue  # different drive (Windows)
        if rel == ".":
            here.append(r)
        elif not rel.startswith(".."):
            child = rel.split(os.sep)[0]
            if child not in child_counts:
                child_counts[child] = [0, os.path.join(current, child)]
            child_counts[child][0] += 1

    items = []
    parent = os.path.dirname(current)
    if parent and parent != current:
        items.append({"kind": "up", "label": ".. (up)", "payload": parent})

    for child in sorted(child_counts, key=str.lower):
        cnt, full = child_counts[child]
        items.append({
            "kind": "dir",
            "label": f"[+] {child}{os.sep}   ({cnt} chats)",
            "payload": full,
        })

    for r in sorted(here, key=lambda x: x["mtime"], reverse=True):
        # title priority: user rename > Claude's auto title > first message > id
        title = r["title"] or r["ai_title"] or r["preview"] or r["sid"]
        meta = f'{_pad(_relative_time(r["mtime"]), 13)} · {r["msgs"]} msgs'
        items.append({
            "kind": "chat",
            "label": f"{_pad(title, 44)}  ·  {meta}",
            "payload": r["sid"],
            "rec": r,
        })
    return items


# ---------- display-width helpers ----------

def _disp_width(s):
    """Terminal display width (CJK characters count as 2 cells)."""
    return sum(2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in s)


def _truncate(s, maxw):
    """Truncate by display width (CJK = 2 cells) to avoid wrap-induced flicker."""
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
    """Truncate to `width` display cells, then pad with spaces (CJK-aware)."""
    s = _truncate(s, width)
    return s + " " * (width - _disp_width(s))


# ---------- interactive TUI (ANSI; key input & clipboard adapt per platform) ----------

def read_key():
    """Read one key, normalized to UP/DOWN/LEFT/RIGHT/ENTER/ESC/BACKSPACE or a char."""
    if os.name == "nt":
        return _read_key_windows()
    return _read_key_unix()


def _read_key_windows():
    import msvcrt
    ch = msvcrt.getwch()
    if ch in ("\x00", "\xe0"):  # prefix for arrows and other special keys
        ch2 = msvcrt.getwch()
        return {"H": "UP", "P": "DOWN", "K": "LEFT", "M": "RIGHT"}.get(ch2, "OTHER")
    if ch == "\x03":            # Ctrl-C
        return "ESC"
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
            # Could be a bare ESC or an arrow-key escape sequence (ESC [ X / ESC O X).
            # Peek for following bytes with a tiny timeout to tell them apart.
            if select.select([fd], [], [], 0.003)[0]:
                seq = os.read(fd, 1).decode("utf-8", "ignore")
                if seq in ("[", "O") and select.select([fd], [], [], 0.003)[0]:
                    code = os.read(fd, 1).decode("utf-8", "ignore")
                    return {"A": "UP", "B": "DOWN", "C": "RIGHT", "D": "LEFT"}.get(code, "OTHER")
                return "OTHER"
            return "ESC"
        if ch == "\x03":            # Ctrl-C
            return "ESC"
        if ch in ("\r", "\n"):
            return "ENTER"
        if ch in ("\x7f", "\x08"):  # DEL / Backspace
            return "BACKSPACE"
        return ch
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def render(current, items, idx):
    """One buffered write: cursor home, overwrite line by line (each ends with
    \\x1b[K to erase leftovers), no full-screen clear — so it doesn't flicker."""
    cols = shutil.get_terminal_size((100, 30)).columns
    lines = [
        f"\x1b[1;36mcc-history\x1b[0m  \x1b[33m{_truncate(current, max(10, cols - 14))}\x1b[0m",
        "\x1b[90m↑/↓ (j/k) move · Enter open · ←/u/Backspace up · q/Esc quit\x1b[0m",
        "\x1b[90m" + "-" * min(70, cols - 1) + "\x1b[0m",
    ]
    if not items:
        lines.append("  (no conversations here)")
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
    """Copy to the system clipboard using the platform's tool. Returns False on
    failure (the command is printed regardless, so this is best-effort)."""
    import subprocess
    try:
        if os.name == "nt":
            subprocess.run("clip", input=text.encode("utf-16-le"), check=True)
            return True
        if sys.platform == "darwin":
            subprocess.run("pbcopy", input=text.encode("utf-8"), check=True)
            return True
        # Linux: try Wayland then X11 tools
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
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("cc-history needs an interactive terminal. Try --dump to inspect non-interactively.")
        return
    if os.name == "nt":
        os.system("")  # enable ANSI escapes on Windows 10+ (native on Unix)
    records = build_index()
    current = os.path.abspath(start_dir)
    idx = 0
    result = None
    sys.stdout.write("\x1b[2J\x1b[H\x1b[?25l")  # clear once + hide cursor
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
        sys.stdout.write("\x1b[?25h\x1b[2J\x1b[H")  # restore cursor + clear
        sys.stdout.flush()

    if result:
        r = result
        cmd = f'claude --dangerously-skip-permissions --resume {r["sid"]}'
        print("\x1b[1;32mSelected:\x1b[0m")
        print(f'  title   : {r["title"] or r["ai_title"] or "(untitled)"}')
        print(f'  dir     : {r["cwd"]}')
        print(f'  preview : {r["preview"] or ""}')
        print()
        print("\x1b[1mRun this to resume:\x1b[0m\n")
        print(f"  \x1b[36m{cmd}\x1b[0m\n")
        if copy_to_clipboard(cmd):
            print("\x1b[90m(copied to clipboard)\x1b[0m")


# ---------- debug / entry point ----------

def dump(start_dir):
    records = build_index()
    current = os.path.abspath(start_dir)
    print(f"== indexed {len(records)} conversations ==")
    print(f"== directory: {current} ==")
    for it in build_items(current, records):
        print(f"[{it['kind']:4}] {it['label']}")


def main():
    args = sys.argv[1:]
    if args and args[0] == "--reindex":
        recs = build_index(force=True)
        print(f"Reindexed {len(recs)} conversations.")
        return
    if args and args[0] == "--dump":
        dump(args[1] if len(args) > 1 else os.getcwd())
        return
    start = args[0] if args else os.getcwd()
    tui(start)


if __name__ == "__main__":
    main()
