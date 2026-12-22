# rootq

A queue for root commands: an AI agent (or any unprivileged process) asks, a human approves, `sudo` runs it.

## Why

An agent sometimes needs the output of a root command, but should not hold root itself. With rootq it submits the command and a reason. You read each one in your own terminal and approve or reject it. The agent then reads the result.

## Requirements

A Unix system with `/usr/bin/python3`, `sudo`, `bash` and `timeout` (GNU coreutils). No Python packages.

## Install

```sh
sudo install -m755 rootq.py /usr/local/bin/rootq
```

Keep the installed copy owned by root. If the agent could edit the file, it could change what you are shown or what gets run.

## Usage

Run all three commands from the same directory, or give them the same `--dir`.

**Agent: submit a command.** This prints an ID, such as `0001`.

```sh
rootq submit --agent disk-checker --why "check disk health" 'smartctl -H /dev/sda'
```

Options: `--fix` marks a command that changes something, `--fresh` asks for a new run instead of an earlier result, and `--limit SEC` sets the time limit.

**You: review and run.** Do this as your normal user, in your own terminal.

```
$ rootq run
[1] 0001 read  disk-checker: check disk health
      | smartctl -H /dev/sda

all = run every read, or the only entry | 1,3-5 = run those | no 2 [reason] = reject | Enter = refresh | q
> 1
```

| Answer | Effect |
| --- | --- |
| `all` | run every command marked as a read; if a single fix is all that is queued, run that |
| `1,3-5` | run those entries |
| `no 2 reason` | reject entry 2; the reason is optional |
| Enter | refresh the list |
| `q` | quit |

In a terminal, reads are cyan and fixes are red. Set `NO_COLOR` to turn colour off. Command text follows `| `; a row starting with `: ` continues the same line, split only to fit the screen.

**Agent: wait for the result.**

```sh
rootq wait 0001 --timeout 60
```

This prints one JSON line per finished ID, with the exit code and the path of the output file, or the rejection and its reason. If anything is still pending at the timeout (default 100 seconds), it exits with code 3.

## How it works

Everything is plain files in the queue directory, `./audit/queue` by default. To change it, put `--dir` before the subcommand: `rootq --dir /path/to/queue run`.

- `sq.jsonl`: submitted commands
- `cq.jsonl`: completions and rejections
- `out/ID.out`: output of each command, stdout and stderr together

Commands run through `sudo` with `bash`, from `/`, with no input.

## Safety

- Control and invisible characters in the command, reason and agent name are shown escaped, such as `\x1b`, and highlighted in the command when colour is on. A line break in a command starts a new `| ` row.
- Only the entries on screen can run. The queue file is not read again between showing them and running them.
- `all` never runs a fix together with anything else. Commands marked `--fix` run one at a time.
- An identical read reuses the earlier entry, unless a fix was submitted in between or you pass `--fresh`.
- Each command has a time limit, 120 seconds by default. `--limit` accepts 1 to 7200; anything outside that falls back to 120.
- `rootq run` refuses to start as root, because it calls `sudo` itself.

"Read" and "fix" are the submitter's own labels. rootq does not check them, and an approved command runs with full root rights. Read every command before you approve it, including before you type `all`.
