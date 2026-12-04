# Lanimret

A native Linux notebook-style terminal built with **Python + GTK4 / Libadwaita**.

Instead of a scrolling wall of mixed commands and failed attempts, each command lives in an editable cell with a replaceable ANSI-colored output box underneath—backed by a persistent Bash PTY session.

## Features (MVP)

- **Notebook Cells**: Edit multi-line commands and pipelines (`cat | grep | sed | sort | uniq -c`) and re-run them in place without cluttering scrollback or history.
- **Persistent Bash PTY**: Real pseudo-terminal with OSC 133 command boundary tracking—`cd`, `export`, shell variables, aliases, ANSI colors, and `Ctrl+C` interrupts all work naturally.
- **Contextual Sidebar**:
  - **Files**: Live view of the current `pwd`. Click any file to insert its escaped name at the cursor; double-click a folder to `cd` into it.
  - **Help**: Automatic offline command documentation (`tldr` / `man` / bash `help` / `--help`) for whichever pipeline stage your cursor is currently on.
- **Plain Markdown Recipes**: Save clean sessions as `.md` files with fenced ```` ```bash ```` blocks and reopen them anytime.
- **Working-Directory Drift Indicator**: Older cells show a subtle badge if the shell's `pwd` has changed since they last ran.

## Running

```bash
python3 -m lanimret
```

You can also pass a starting directory:

```bash
python3 -m lanimret /path/to/dir
```

### Optional Enhancements (Ubuntu / Debian)

Lanimret runs out of the box with standard `GTK4` and `Libadwaita` PyGObject bindings. For bash syntax highlighting in cell editors and concise `tldr` command examples in the Help sidebar:

```bash
sudo apt install gir1.2-gtksource-5 tealdeer
```

For pagers and full-screen commands such as `watch ls`, install `gir1.2-vte-3.91` and choose **Run interactively** from the cell menu. This opens a terminal window in the notebook's current directory with a separate Bash process.

## Keyboard Shortcuts

| Shortcut | Action |
|---|---|
| `Ctrl+Enter` | Run / re-run current cell in place |
| `Shift+Enter` | Run current cell and move to (or create) next cell |
| `Alt+Up` / `Alt+Down` | Jump to previous / next cell |
| `Ctrl+N` | Add a new cell |
| `Ctrl+S` | Save session as Markdown recipe (`.md`) |
| `Ctrl+O` | Open Markdown recipe (`.md`) |
| `Ctrl+Shift+H` | Toggle Files & Help sidebar |

## Tests

```bash
pytest -v
```

## TODO

- Distinguish password prompts from other prompts that disable terminal echo, such as APT's yes/no confirmation.
- When a cell redirects output to a file (for example, `ls > prueba.txt`), show a clickable file icon and filename that open the file in its default application.
