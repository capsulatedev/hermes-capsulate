# Changelog

## 0.1.1

- A command never runs twice. When the network dropped the answer of a command that had already ended, the retry
  started it again (the finished job's folder was gone, so the job looked never started). A finished job now leaves a
  small tombstone in the capsule (its exit code, removed after a day), and a start that reaches a job already there
  only reports on it. A command whose answer was lost fails with a message giving its exit code instead of running
  again.
- Settings come from the plugin alone. The client no longer falls back to `CAPSULATE_BASE_URL`, `CAPSULATE_TEAM_ID`,
  `CAPSULATE_ALLOW_INSECURE_BASE_URL` or `CAPSULATE_TOKEN` in the process environment, which every Hermes profile in
  the process shares: the address is the `base_url` setting (else `https://api.capsulate.dev`), plain http only to a
  loopback address, and the key is this profile's `CAPSULATE_API_KEY`.
- The README says that Hermes skips its dangerous-command approval prompts on this backend.

## 0.1.0

First release, for Hermes Agent 0.23.0 and later (tested with 1.0.6).

- `capsulate` terminal backend: Hermes's terminal, file and code tools run in a Capsulate capsule, one per session,
  removed when the session ends.
- Commands of any length run as jobs in the capsule; a timeout stops the command's process group and returns the
  output so far; stopping a command in Hermes stops it in the capsule.
- Large output, stdin and scripts go through the capsule's files API.
- A capsule that ends under a session (minute 60 on Free) is replaced before the next command, and Hermes is told.
- `persistent`: keep each task's capsule between sessions, asleep when idle (plans with persistent computers).
- Licensed under MIT.
