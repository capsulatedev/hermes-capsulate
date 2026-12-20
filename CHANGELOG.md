# Changelog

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
