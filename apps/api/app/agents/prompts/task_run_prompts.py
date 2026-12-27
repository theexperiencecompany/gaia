"""What a run of one of GAIA's tasks is told: why it woke, what it holds to, and how it ends and reports."""

from app.constants.agents import TASK_REARM_TAG, TASK_STAYS_TAG, TASK_WAKES_AGAIN_TAG
from app.constants.task_work import WakeReason

# Guidance shown to a task started by an event it listens to. Judge each fire: a listener that
# keeps waking the run on events that do not count is too loose and should be tightened.
TRIGGERED_RELEVANCE_GUIDANCE = (
    "Before you act, decide whether this event is actually the thing this task is "
    "waiting for. Treat a fire as a candidate to verify, not proof. If it is not "
    "relevant, do not act on it: leave the task as it is and say in the record's log what "
    "fired and why it did not qualify. If the recent activity shows "
    "this same start has now woken you on two or three things that did not qualify, it is "
    "too loose: tighten it so it stops costing a run on noise. When you set it yourself, "
    "stop_starting_task it and start_task_when again with narrower conditions keyed on what "
    "actually distinguishes the real thing (a specific sender domain, an order or invoice "
    "number, a subject token), and log what you tightened and why. When the user set it, "
    "suggest the change in your result instead."
)

# Heads the Standing rules a subtask's run inherits from its parent: the user's
# instructions, not past experience.
PARENT_STANDING_RULES_LABEL = (
    "Standing rules of the task this is part of: the user's instructions, which this run obeys "
    "like its own (where they conflict, this task's own Standing rules win):"
)

# Names the running task, so a run can pass its own id as a subtask's part_of.
TASK_ID_LINE = "This task's id: {task_id}."

# How every run of a task ends: what it leaves the next one is its record, never a file.
_END_WITH_A_RECORD = (
    "No action takes `then` here. End this run with finish_task alone, its record filled in: GAIA "
    "keeps the task's notes from it, so never write canvas.md or activity.md for that. When an app "
    "or a page kept you from the work itself, the record says failed, with why."
)
_ONLY_THE_USER_CAN = (
    "When only the user can clear what stops it (an app to connect, a page or database to share, "
    "a sign-in or a choice only they can make), never just try again next time: ask_user with the "
    "one thing they need to do. The task's runs then wait for their answer, which continues this "
    "run where it stopped."
)

# Ends a run whose task nothing else will start: it must finish the task or give it a new next step.
TASK_REARM_BRIEF = (
    f"{TASK_REARM_TAG}\n"
    "WHY YOU WOKE: {why}\n"
    f"{_END_WITH_A_RECORD} Nothing else will wake this task again, so check the canvas's Done "
    "when against its Evidence and say one of these: done, with the proof, when it is met or no "
    "longer worth doing; check_again ('3d' works) with waits_on and waiting_for when it is "
    f"still open; or failed. {_ONLY_THE_USER_CAN}"
)

# Ends a run of a task that listens for more until some run finishes it.
TASK_WAKES_AGAIN_BRIEF = (
    f"{TASK_WAKES_AGAIN_TAG}\n"
    f"{_END_WITH_A_RECORD} This task listens for more, so it needs no check_again. Do this run's "
    "part once. Say done, with the proof, only when Done when is met; otherwise leave done out "
    f"and finish with outcome schedule. {_ONLY_THE_USER_CAN}"
)

# Ends a run of a task no single run finishes: it repeats, or only the user starts it.
TASK_STAYS_BRIEF = (
    f"{TASK_STAYS_TAG}\n"
    f"{_END_WITH_A_RECORD} This task stays for its next run, so never say done and it needs no "
    "check_again. Do this run's part once. Only when what it repeats for is over for good, call "
    f"complete_tasks with stop_repeating before you finish. {_ONLY_THE_USER_CAN}"
)

# What woke a run, by WakeReason.
WAKE_REASON_TEXT: dict[WakeReason, str] = {
    WakeReason.SCHEDULED_CHECK: "it is time to look at it, as planned.",
    WakeReason.BACKUP_CHECK: (
        "your backup check came up and what this task waits for has not woken it. "
        "Look for it yourself. If it still has not happened, keep waiting with a new "
        "backup check, ask the user one question, or finish the task if it no longer matters."
    ),
    WakeReason.SUBTASK_CHECK: (
        "a subtask finished or your backup check came up. Read your subtasks and "
        "activity: when all the work is done, finish this task; otherwise set the next check."
    ),
    WakeReason.PLAN_IT: (
        "this task was captured without a plan and the time to plan it came up. Decide what "
        "it waits on and set it (waits_on plus check_again), ask the user one short "
        "question if only they can say, or finish it if it no longer matters."
    ),
}

# Heads a parent's subtasks in its run: they report here instead of to the user.
SUBTASKS_LABEL = (
    "Your subtasks. They report to you, so their news reaches the user through your "
    "report, except what an email thread's task told the user itself because it could not "
    "wait. Where each one stands:"
)

# Guidance for a task started by its own sandbox run (bash task_id). The event
# is the coding agent's raw hook payload: it finished a turn, wants input, or failed.
SANDBOX_RUN_EVENT_GUIDANCE = (
    "This event came from the coding agent (Claude Code or OpenCode) this task "
    "launched in the sandbox, or from GAIA about that sandbox. It is never noise: do "
    "not stop or tighten anything. It was already matched to "
    "this run; a session_id in the payload is the CLI's own id, not the run id. The "
    "agent works under ~/agents/work on the sandbox's local disk, outside /workspace, "
    "so read its work with bash there; its home is saved to an archive before every "
    "event it sends. Read the event, then tail the run's log with bash (pid "
    "and log path are on the canvas) and decide which one it is. The agent asked a "
    "question or needs permission: tell the user plainly what it needs. It finished: "
    "check Done when on the canvas, report the outcome, and finish the task. It stopped short of the goal: resume its session "
    "with a nudge via bash background=True (claude-code-run-task / opencode-run-task "
    "skills; source the run's lab-env first), then end your turn, since its next event "
    "wakes you. It failed: say what broke. sandbox_replaced: the sandbox was replaced "
    "and the agent's process stopped; its home came back from the save the event "
    "names, so relaunch with bash background=True and task_id set, resuming its "
    "session by id, and tell the user that work after that save is lost. save_failed: "
    "the agent's latest work is not saved; tell the user what failed. A question, "
    "completion, failure, replacement or failed save of this run is a result the user "
    "asked to hear every time: say so in your report. Never show the user run ids, "
    "session ids, or tokens."
)

# Added to a run whose task tells the user of its results. GAIA reads the run's final report and
# messages the user only when it matters, so the run neither notifies nor decides delivery.
DELIVERED_RESULT_RULES = (
    "REPORTING: never call send_notification for this run or change how this task tells the "
    "user. When this run proves the goal is fully achieved, never wait for the user to report it."
)

# The report's form for a task whose own guidance sets none. Placed last, it beat the
# Inbox desk's briefing form, so the desk gets the rules alone.
DELIVERED_REPORT_FORM = (
    "In your result, say when the user already knows an open question or asked to hear "
    "every result."
)

DELIVERED_RESULT_GUIDANCE = f"{DELIVERED_RESULT_RULES} {DELIVERED_REPORT_FORM}"

# The counterpart for a silent task: nothing is delivered, so a result the user
# needs has to be sent deliberately or it stays on the task alone.
SILENT_RUN_GUIDANCE = (
    "DELIVERY: this task is silent, so your final message is NOT sent to the user. "
    "If something genuinely needs them, send_notification is the only way to reach them."
)
