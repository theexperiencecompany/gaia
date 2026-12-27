---
name: gaia-delegate-long-work
description: Hand long-running sandbox work to a task that the run itself starts. Read before starting any task that outlives this turn.
target: executor
---

# Handing Long-Running Work to a Task

You do not supervise long work. The task does. Your job is bootstrap + handoff, then you finish.

## Rule

One-shot commands run direct. Anything an LLM runs (Claude Code, OpenCode), or anything someone may need to observe or steer after this turn, belongs to a task of GAIA's.

## Bootstrap (the only active turn)

1. `create_tasks(tasks=[{"who": "gaia", ...}])` with the goal in `details`, `done_when` as its done-checks, and an hourly schedule in `starts` as the safety net while the run is live. Put the standing request in its Key Details with `notes`: "Tell the user whenever the agent asks something, finishes, or fails." Delivery always sends results the user asked to hear every time, and Key Details is where it looks.
2. Launch with `bash(command, background=True, task_id=<the task>)`. Never foreground; it dies with your turn. Passing the task's id has it listen to the run: every event the agent reports (finished, needs input, error) starts the task with that event attached. The tool also injects the run env (`GAIA_LAB_*`, `OPENCODE_CONFIG_DIR`). Run the CLI from the project's folder under `~/agents/work/` (local disk, outside `/workspace`: read it with bash; saved to an archive with every event); see `claude-code-run-task` / `opencode-run-task` for the launch line.
3. Keep the returned pid, log path and run workdir on the task: `update_tasks(changes=[{"task_ids": [...], "record": {"log": "Launched the agent", "details": {"pid": "...", "log path": "...", "workdir": "..."}}}])`. A later run starts in a fresh conversation and only finds the log through them.
4. Tell the user it is underway, in plain words, and FINISH.

## When the task runs

- **Woken by a run event.** The prompt carries the agent's raw hook payload, or GAIA's own `sandbox_replaced` / `save_failed` about the sandbox. Tail the log, then: relay a question to the user, report and finish the task on done, resume with a nudge if it stopped short, say what failed, or after `sandbox_replaced` relaunch with `task_id` and resume the session by id. Every resume is `bash(..., background=True)`: finish the turn with its new log path in the record's `details`; the resumed agent's next event starts the task again.
- **Woken by its schedule (no event).** Check the pid and the log's age. Alive and moving: stay silent. Dead with the goal unmet: resume once; if that fails, tell the user with the last output.

## Steering from any surface

To answer "how is it going", read the canvas and tail the log. To pass the user's answer on, keep it on the task with `update_tasks`'s record, then source the run's lab-env and resume the agent's session in the background (claude-code-run-task / opencode-run-task), and finish. If the resume fails, say so.

## Transparency

Every state change lands in the task's log, one line each: the watch starting, every event, every question and answer, resumes, failures, completion. Nothing about a run lives only in a chat transcript. Never show the user run ids, session ids or tokens.
