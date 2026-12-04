# Lanimret

Lanimret is a notebook-style terminal for Linux. Write a Bash command or pipeline in an editable cell, see its output underneath, and rerun it in place as you work. Cells share a persistent Bash session, so directory changes and shell variables carry forward.

Built with Python, GTK4, and Libadwaita. This is an early preview for testers.

![A multiline Bash pipeline with a compact output preview and the Files sidebar](screenshots/notebook-output-preview.png)

## Quick start

On Ubuntu or Debian with a graphical desktop, install the system dependencies:

```bash
sudo apt install python3 python3-gi gir1.2-gtk-4.0 gir1.2-adw-1
```

From the repository directory, launch Lanimret with the system Python (3.10 or later):

```bash
/usr/bin/python3 -m lanimret
```

Pass a directory to start the shell there, for example `/usr/bin/python3 -m lanimret ~/Downloads`.

## Try it

1. Put `seq 1 40 | sort -n` in the first cell and press **Ctrl+Enter**. The preview shows the beginning and end of the output. Use **Show all 40 lines** to expand it.
2. Change `sort -n` to `sort -nr`. The cell marks the output as coming from the previous run. Press **Shift+Enter** to rerun the command and move to the next cell.
3. Open **Files** to insert a filename or double-click a folder to change directory. Open **Help** to see local documentation for the command under the cursor.
4. Save your commands as a Markdown recipe with **Ctrl+S** and reopen it with **Ctrl+O**. Recipes contain the commands and working directory. Terminal output and replies typed into command prompts stay out of the file.

## Output and interactive commands

- Long results retain the first 100 and last 100 lines. The cell reports how many lines were discarded.
- Common progress bars redraw in place. If a command hangs, use **Interrupt** or **Kill** for a separate foreground process that ignores Ctrl+C.
- The notebook marks a cell when the current shell directory differs from where that cell last ran.
- For pagers and full-screen commands such as `less README.md` and `watch ls`, install `gir1.2-vte-3.91` and choose **Run interactively** from the cell’s three-dot menu. This opens a separate Bash process in the notebook’s current directory.

![The cell menu showing Run interactively for an htop command](screenshots/run-interactively-menu.png)

Optional packages on Ubuntu and Debian:

| Package | Enables |
|---|---|
| `gir1.2-gtksource-5` | Bash syntax highlighting in command cells |
| `tealdeer` | Concise command examples in the Help sidebar |
| `gir1.2-vte-3.91` | Interactive terminal windows |

## Keyboard shortcuts

| Shortcut | Action |
|---|---|
| `Ctrl+Enter` | Run or rerun the current cell |
| `Shift+Enter` | Run and move to the next cell, creating one if needed |
| `Alt+Up` / `Alt+Down` | Move between cells |
| `Ctrl+N` | Add a cell |
| `Ctrl+S` | Save a Markdown recipe |
| `Ctrl+O` | Open a Markdown recipe |
| `Ctrl+Shift+H` | Toggle the Files and Help sidebar |

## Feedback

If something breaks, open a GitHub issue with your Linux distribution and version, the command you ran, and what you expected to happen. Use a short example with any private paths or values removed.

## Tests

With pytest installed, run:

```bash
python3 -m pytest -q
```

## TODO

- Distinguish password prompts from other prompts that disable terminal echo, such as APT's yes/no confirmation.
- When a cell redirects output to a file (for example, `ls > prueba.txt`), show a clickable file icon and filename that open the file in its default application.

## License

Lanimret is licensed under the [European Union Public Licence, version 1.2](LICENSE).
