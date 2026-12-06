# ducky

Your rubber duck for the terminal.

When a command fails in Bash, type `??`. Ducky sends the failed command, exit status, and recent stderr to a local Ollama model. It prints a short explanation and a suggested next step. You decide whether to run any suggested command.

## Setup

Use interactive Bash 5.1 or newer (Git Bash on Windows) and Python 3.8 or newer, available as `python` in that shell. [Install Ollama](https://ollama.com/download) for your system.

From the ducky checkout, install the Python dependency and load the Bash integration.

```bash
python -m pip install -r requirements.txt
source ./ducky.bash
```

If you use a Python virtual environment, activate it before installing and whenever you use ducky so Bash picks up the same Python.

Start Ollama if it is not already running. Leave this running in another terminal.

```bash
ollama serve
```

Download ducky's default model once.

```bash
ollama pull qwen2.5-coder:3b
```

To enable ducky in future Bash sessions, add the following line to `~/.bashrc` with the absolute path to your checkout. For login shells, make sure your Bash login profile sources `~/.bashrc`.

```bash
source "/absolute/path/to/ducky/ducky.bash"
```

## Try it

Run the failing command and wait for Bash to return to the prompt.

```bash
cd /ducky-demo-nonexistent-directory
```

Then run ducky at the new prompt.

```bash
??
```

Ducky should explain that the directory is missing and suggest checking the path. Successful commands leave the last failure available until another command fails or you close the shell.

Type `?? --show` to see the captured command, exit status, and stderr. This works without Python dependencies or a running Ollama server.

Ducky uses Bash history to identify failed bare subshells and syntax errors. For syntax errors, it shows a diagnostic from Bash's syntax-only check of the recorded line.

## Troubleshooting

- **Ollama is unreachable.** Check that it is serving at `127.0.0.1:11434`.
- **The model is unavailable.** Run the suggested `ollama pull` command, or set `DUCKY_MODEL` to the name of an installed local model with `export DUCKY_MODEL='your-model:tag'`.
- **Stderr is empty.** Some commands exit unsuccessfully without writing stderr. If a command redirects stderr elsewhere, ducky captures only what reaches the shell's stderr. To surface failures from earlier stages of a pipeline, enable `set -o pipefail` before running it.
- **Ducky reports an existing DEBUG trap.** Use a Bash session without that trap to enable capture.
