"""A met wait resumes its waiter once per ask, and a newer ask is never lost to an older job.

Rules: (1) however many resume jobs race for one wait, each ask is resumed at most once;
(2) a job's settle drops only the ask it resumed: a repeat ask that arrived meanwhile stays on file
for the next job; (3) the repeat ask clears the lease, so the next job can claim it.
Why: the waiter is a chat, a tracked todo or a workflow; resuming it twice runs the agent twice and
tells the user the same news twice, and losing the newer ask strands a waiter that asked again.

Code, one Postgres statement per step (apps/api/app/workers/tasks/wait_tasks.py resume_waiter :108 and
apps/api/app/db/repositories/waits.py; each repository call is its own unit of work: statement, then COMMIT):
  claim    wait_tasks.py:115 -> waits.py:161 UPDATE waits SET claimed_by, claimed_at WHERE id AND user AND live AND
           (claimed_by IS NULL OR = job OR lease expired) RETURNING        claimc: COMMIT; no row -> the job ends
  resume   wait_tasks.py:119 _resume: the waiter is picked back up (a stub that counts)
  settle   wait_tasks.py:135 -> waits.py:195 DELETE FROM waits WHERE id AND claimed_by = job   settlec: COMMIT
  keep     waits.py:86 (:103 ON CONFLICT) INSERT ... ON CONFLICT DO UPDATE SET ..., claimed_by = NULL, claimed_at = NULL   keepc: COMMIT
Actors j1 and j2 are two resume jobs of one wait, k a repeat ask of it. A write meeting another's
uncommitted row waits for its COMMIT only when the committed row matches its WHERE (a row it
does not match is skipped without waiting), then re-checks its WHERE on the new version of the row. Not modelled:
faults, expiry and the lease running out (hours), a job retrying (job_try).
"""

from typing import Literal

Actor = Literal["j1", "j2", "k"]

exists = True
row_id = 1  # the stored row's id: the one the jobs carry is 1; a repeat ask after a settle inserts a new row
ask = 1  # the stored ask's generation: the repeat ask makes it 2
claimed = ""  # "" | j1 | j2: the lease holder
holder = ""  # the actor whose open transaction holds the row's lock
resumes_1 = 0  # times the first ask was resumed
resumes_2 = 0
wrongly_settled = False

phase: dict[str, str] = {"j1": "idle", "j2": "idle", "k": "idle"}
staged: dict[str, bool] = {"j1": False, "j2": False, "k": False}
got: dict[str, int] = {"j1": 0, "j2": 0, "k": 0}  # the ask a job's claim leased


def _claim_stmt(actor: str) -> None:
    global holder
    matches = exists and row_id == 1 and (claimed == "" or claimed == actor)
    if matches and holder != "":
        phase[actor] = "waiting_claim"
        return
    staged[actor] = matches
    if matches:
        holder = actor
    phase[actor] = "claimc"


def _settle_stmt(actor: str) -> None:
    global holder
    matches = exists and row_id == 1 and claimed == actor
    if matches and holder != "":
        phase[actor] = "waiting_settle"
        return
    staged[actor] = matches
    if matches:
        holder = actor
    phase[actor] = "settlec"


def _keep_stmt(actor: str) -> None:
    global holder
    if holder != "":
        phase[actor] = "waiting_keep"
        return
    staged[actor] = True
    holder = actor
    phase[actor] = "keepc"


def _wake() -> None:
    """Run on the first waiting statement once the row's holder ended: it locks the new version of the row.

    A waiting UPDATE or DELETE re-checks its WHERE on that version and keeps the lock to its COMMIT
    even when the re-check fails (Postgres's EvalPlanQual), writing nothing.
    """
    global holder
    for waiter in ("j1", "j2", "k"):
        if holder != "":
            return
        if phase[waiter] == "waiting_claim":
            holder = waiter
            staged[waiter] = exists and row_id == 1 and (claimed == "" or claimed == waiter)
            phase[waiter] = "claimc"
        elif phase[waiter] == "waiting_settle":
            holder = waiter
            staged[waiter] = exists and row_id == 1 and claimed == waiter
            phase[waiter] = "settlec"
        elif phase[waiter] == "waiting_keep":
            holder = waiter
            staged[waiter] = True
            phase[waiter] = "keepc"


def start(actor: Actor) -> None:
    if phase[actor] != "idle":
        return
    phase[actor] = "keep" if actor == "k" else "claim"


def claim(actor: Actor) -> None:
    if phase[actor] != "claim":
        return
    _claim_stmt(actor)


def claimc(actor: Actor) -> None:
    global claimed, holder
    if phase[actor] != "claimc":
        return
    if staged[actor]:
        claimed = actor
        got[actor] = ask
        staged[actor] = False
        holder = ""
        phase[actor] = "resume"
        _wake()
        return
    if holder == actor:
        holder = ""
    phase[actor] = "done"
    _wake()


def resume(actor: Actor) -> None:
    global resumes_1, resumes_2
    if phase[actor] != "resume":
        return
    if got[actor] == 1:
        resumes_1 += 1
    else:
        resumes_2 += 1
    phase[actor] = "settle"


def settle(actor: Actor) -> None:
    if phase[actor] != "settle":
        return
    _settle_stmt(actor)


def settlec(actor: Actor) -> None:
    global exists, claimed, holder, wrongly_settled
    if phase[actor] != "settlec":
        return
    if staged[actor]:
        if ask != got[actor]:
            wrongly_settled = True
        exists = False
        claimed = ""
        staged[actor] = False
        holder = ""
        phase[actor] = "done"
        _wake()
        return
    if holder == actor:
        holder = ""
    phase[actor] = "done"
    _wake()


def keep(actor: Actor) -> None:
    if phase[actor] != "keep":
        return
    _keep_stmt(actor)


def keepc(actor: Actor) -> None:
    global exists, row_id, ask, claimed, holder
    if phase[actor] != "keepc":
        return
    if not exists:
        row_id += 1
    exists = True
    ask += 1
    claimed = ""
    staged[actor] = False
    holder = ""
    phase[actor] = "done"
    _wake()


def each_ask_is_resumed_at_most_once() -> bool:
    return resumes_1 <= 1 and resumes_2 <= 1


def a_settle_never_drops_a_newer_ask() -> bool:
    return not wrongly_settled
