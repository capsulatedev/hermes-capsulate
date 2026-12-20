# Capsulate terminal backend for Hermes Agent

Run [Hermes Agent](https://github.com/NousResearch/hermes-agent)'s terminal, file and code tools in a
[Capsulate](https://capsulate.dev) capsule instead of on your machine. A capsule is a KVM virtual machine with its own
kernel, not a container, started in about two seconds from a warm pool and reached only through the Capsulate API
with your team's API key.

This plugin is made by Capsulate, the company that runs the service it connects to.

## Install

```bash
hermes plugins install https://github.com/capsulatedev/hermes-capsulate
hermes plugins enable capsulate
```

Hermes asks before it installs the plugin's one Python dependency, the [`capsulate`](https://pypi.org/project/capsulate/)
SDK (it needs `httpx`, which Hermes already has).

## Configure

1. Sign up at [capsulate.dev](https://capsulate.dev) (Linux capsules need no invite and no card) and create an API
   key with the scopes `capsule:create`, `capsule:read`, `capsule:exec` and `capsule:destroy` (dashboard, Settings,
   API & Keys).
2. Put it in your profile's `.env` (or a Hermes secret source) as `CAPSULATE_API_KEY`.
3. Select the backend:

```bash
hermes config set terminal.backend capsulate
```

`hermes doctor` shows whether the key is set. Optional settings
(`hermes config set plugins.entries.capsulate.settings.<key> <value>`):

| Setting | Default | Meaning |
|---|---|---|
| `template` | `ubuntu-22.04-headless` | Template each new capsule starts from. On a headless template commands run as `root`; on a Linux desktop template as the `capsulate` user, which has passwordless administrator rights. |
| `size` | `1c2g` (every plan runs it) | Capsule size, such as `1c2g`, `2c4g` or `4c8g`. Hermes's `container_cpu` and `container_memory` are not used. |
| `region` | any | Region id. |
| `persistent` | `false` | Keep each task's capsule between sessions (below). |
| `idle_minutes` | `15` | With `persistent`, minutes without use before the capsule sleeps (5 to 1440). |
| `base_url` | `https://api.capsulate.dev` | API address (https; plain http only to a loopback address). |

The plugin reads its settings and the key of the active profile only. `CAPSULATE_BASE_URL`, `CAPSULATE_TEAM_ID`,
`CAPSULATE_ALLOW_INSECURE_BASE_URL` and `CAPSULATE_TOKEN` in the process environment are ignored, so one profile's
values never reach another's capsules.

A per-task image from a batch run (`<backend>_image`) is used as the template for that task.

## How it behaves

- Each Hermes session gets its own capsule, started when the first command needs it and removed when the session
  ends. Commands start in `/workspace`, made when the capsule starts.
- Every command is a bash script that runs as a job inside the capsule: a command of any length works, and its
  output (stdout and stderr merged) comes back when it ends. A timeout stops the command's whole process group a
  few seconds before Hermes's own deadline, so the output so far comes back with exit code 124. Stopping a command
  in Hermes stops it in the capsule within 15 seconds.
- Hermes's shell session works as on its built-in backends: the working directory and exported variables carry over
  between commands, and the file tools (read, write, patch, search) run through the same shell. Output over 1 MiB,
  large file contents and long scripts travel through the capsule's files API instead of the exec call.
- A command never runs twice. When the network drops an answer, the plugin asks the capsule about the job before
  anything else: a job that is running or done answers with its output, and one whose answer was lost after it ended
  fails with a message giving its exit code instead of running again.
- **Approval prompts.** The backend declares itself a container (its own filesystem and kernel, away from this
  machine), and Hermes skips its dangerous-command approval prompts on container backends. So commands the model
  writes, `rm -rf` and `sudo` included, run in the capsule without asking you first. They cannot touch this machine,
  but they act on everything in the capsule: its files, and whatever the capsule can reach on the network with
  credentials you put there.
- On the Free plan a capsule ends at minute 60. The next command then starts a new capsule and Hermes tells the
  model its environment was recreated: files written in the old capsule are gone.

### Keeping a capsule (`persistent`)

With `persistent: true` (and Hermes's `terminal.container_persistent`, on by default), a task's capsule is launched
as a persistent computer: Hermes keeps it at the end of the session, it sleeps after `idle_minutes` without use, and
the next session of the same task wakes it with its files. Only its disk and memory are billed while it sleeps. This
needs a plan that includes persistent computers; on other plans the session fails with a message saying so. Delete a
kept capsule in the dashboard when you no longer need it.

## What it sends and stores

- Every command, its stdin and the files Hermes moves go to the Capsulate API over HTTPS
  (`https://api.capsulate.dev` unless `base_url` says otherwise), authenticated with `CAPSULATE_API_KEY`.
- The key is read through Hermes's secret scope and listed in `strip_env_keys`, so no command Hermes runs (here or on
  this machine) can read it. The plugin never writes it anywhere.
- With `persistent`, the plugin stores each task's capsule id in its Hermes plugin state (a hash of the task id
  names the entry). Nothing else is stored on this machine.

## The install scan

Hermes's install scan reports `caution` for this plugin, with these findings:

- `sudo_usage` in `_shell.py` (three lines). They are part of the job script that runs inside the capsule, never on
  this machine: on a desktop template, where commands run as the `capsulate` user, it uses that user's passwordless
  `sudo -n` to create the working directory and to read a file it staged through the files API. The third line runs
  a command as another user, which this plugin never asks for (other Capsulate integrations share the script). On a
  headless template (the default) commands run as root and none of these lines run `sudo`.
- `python_subprocess` in `tests/fake_api.py`: the test stand-in for the Capsulate API runs each command on the test
  machine. Hermes never loads the tests.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Issues and pull requests are welcome.

## License

MIT
