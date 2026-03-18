# chatjson

Simple ChatJSON to Markdown conversion tools with both GUI and CLI entry points.

## Requirements

- Python 3.9 to 3.12
- `uv`
- `tkinter` available in the selected Python interpreter for GUI mode
- `python3.12` is recommended for GUI on macOS

## Setup

```bash
uv venv --python "$(which python3.12)" .venv
uv pip install --python .venv/bin/python setuptools wheel
uv pip install --python .venv/bin/python --no-build-isolation -e .
```

## Run

GUI:

```bash
uv run --no-sync --python .venv/bin/python chatjson-gui
```

CLI help:

```bash
uv run --no-sync --python .venv/bin/python chatjson-cli --help
```

Direct script fallback:

```bash
.venv/bin/python chatjson2md_v8_6_gui.py
.venv/bin/python chatjson2md_v8_6_patched.py --help
```

This setup was verified locally with Python 3.12 because the machine's Python 3.9 `tkinter`
runtime could import successfully but could not open a GUI window.
