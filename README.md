# cc-history

Browse your Claude Code conversation history as a directory tree and jump back into any session.

Claude Code stores each conversation under the directory it was started in, so over time your history scatters across many folders and the built-in `/resume` only shows the current one. `cc-history` reads those logs, rebuilds the real directory tree from each message's recorded `cwd`, and lets you walk it: open a folder to see how many conversations live under it, drill in, pick one, and get the command to resume it.

Single file, no third-party dependencies beyond Python 3.8+. Works on Windows, macOS, and Linux.

## Install

Run without installing (requires [uv](https://docs.astral.sh/uv/)):

```
uvx --from git+https://github.com/f1luct/cc-history cc-history
```

Or install it as a command:

```
uv tool install git+https://github.com/f1luct/cc-history
# or: pipx install git+https://github.com/f1luct/cc-history
```

## Usage

```
cc-history              # browse from the current directory
cc-history /some/dir    # browse from a specific directory
cc-history --reindex    # rebuild the cache
```

The starting directory only decides where navigation begins — the full history under `~/.claude/projects` is always indexed.

### Keys

| Key | Action |
| --- | --- |
| `↑`/`↓` or `j`/`k` | Move |
| `Enter` | Open folder / select conversation |
| `←`, `u`, `Backspace` | Up one level |
| `q`, `Esc` | Quit |

Each conversation shows its title, relative time, and message count. The title falls back from your `/rename`, to Claude's generated title, to the first message. Selecting a conversation prints — and copies to the clipboard — the `claude --resume` command for it.

## Notes

- Clipboard copy uses `clip` on Windows, `pbcopy` on macOS, and `wl-copy`/`xclip`/`xsel` on Linux. If none is present the command is still printed.
- The index is cached at `~/.claude/.cc-history-cache.json` and refreshed incrementally by file mtime, so repeat runs are instant.

## License

MIT
