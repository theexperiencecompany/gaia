// Package verdicts checks what CI promises a pull request and the merge
// queue: every commit somebody waits on gets a verdict, for the base it will
// land on, and a check is red only when something is wrong with the change.
//
// Pushes, a push GitHub reports twice, retargets, queue batches and their
// removal can fall at any moment. The workflow files and runner.py are the
// repository's own, runner.py one GitHub request at a time.
package verdicts

import (
	"fmt"
	"maps"
	"os"
	"slices"
	"strings"

	"github.com/theexperiencecompany/gaia/verification/ci-pipeline/api"
	"github.com/theexperiencecompany/gaia/verification/ci-pipeline/gha"
	"github.com/theexperiencecompany/gaia/verification/ci-pipeline/scripts"
	"github.com/theexperiencecompany/tla-go/tla"
)

// size is how much happens in one search. Work on one pull request, work in
// the queue, and a little of everything at once are three searches, set by
// PIPELINE_CASE: together they are far smaller than all of it at once.
type size struct{ PRs, Pushes, Retargets, Batches int }

var limit = map[string]size{
	"":      {2, 2, 1, 1},
	"pull":  {1, 3, 2, 0},
	"queue": {0, 0, 0, 2},
}[os.Getenv("PIPELINE_CASE")]

const (
	cancels = "cancel-superseded"
	rescope = "runner.py rescope"
)

// PR is a pull request: how often it was pushed, and what it merges into.
type PR struct {
	Head int
	Base string
}

// Verdict is the quality-gate a commit shows: the last one that ended.
type Verdict struct{ Result, Base string }

type world struct {
	Actions   gha.Engine
	PRs       []PR
	Pushed    int
	Retargets int
	// Batches holds the merge queue's batches; false once it dropped one.
	Batches []bool
	Gates   map[int]Verdict
	// Wrong lists what must never happen.
	Wrong []string
}

// Clone copies the state.
func (w *world) Clone() *world {
	c := *w
	c.Actions = w.Actions.Clone()
	c.PRs, c.Batches, c.Wrong, c.Gates = slices.Clone(w.PRs), slices.Clone(w.Batches), slices.Clone(w.Wrong), maps.Clone(w.Gates)
	return &c
}

//tla:env
var w = &world{}

func Init() {
	w.Actions = gha.Engine{Groups: map[string]*gha.Slot{}, Vars: map[string]string{}, Slow: slow}
	w.PRs = []PR{{Base: "pr-1"}, {Base: "master"}}[:limit.PRs]
	w.Gates = map[int]Verdict{}
}

// slow lists the jobs whose steps can fall at any moment: those that run a
// script under check, the one that reads the base, and the gate.
func slow(r *gha.Run, job string) bool {
	return w.Actions.Has(r, job, cancels) || w.Actions.Has(r, job, rescope) || job == "detect" || job == "quality-gate"
}

func headOf(p int) int { return 10*(p+1) + w.PRs[p].Head }

func batchHead(b int) int { return 100 + b }

// ours reports whether the queue is gitea-mq, which pushes its batches to
// branches; GitHub's own queue starts merge_group runs.
func ours() bool { return scripts.Mentions(gha.Repo(), ".github/workflows/ci.yml", "gitea-mq/**") }

func batchBranch(b int) string {
	if ours() {
		return fmt.Sprintf("gitea-mq/batch/%d", b)
	}
	return fmt.Sprintf("gh-readonly-queue/master/pr-%d", b)
}

func hub() api.GitHub {
	return api.GitHub{
		Actions: &w.Actions,
		Head:    func(r *gha.Run) string { return fmt.Sprintf("c%d", r.SHA) },
		Branch: func(r *gha.Run) string {
			if b := r.Payload["head_ref"]; b != "" {
				return b
			}
			return strings.TrimPrefix(r.Ref, "refs/heads/")
		},
		Refs: func() []string { return live(batchBranch) },
		Entries: func() []string {
			return live(func(b int) string { return fmt.Sprintf("c%d", batchHead(b)) })
		},
	}
}

func live(name func(b int) string) (out []string) {
	for b, on := range w.Batches {
		if on {
			out = append(out, name(b))
		}
	}
	return out
}

func payload(p int, more map[string]string) map[string]string {
	head := fmt.Sprintf("c%d", headOf(p))
	out := map[string]string{
		"head_ref": fmt.Sprintf("pr-%d", p), "base_ref": w.PRs[p].Base, "pull_request.number": fmt.Sprint(p), "pull_request.head.sha": head, "action": "synchronize",
	}
	maps.Copy(out, more)
	return out
}

// Push puts a new commit on a pull request. GitHub sends the event twice when
// one push moves a stacked pull request's base along.
//
//tla:values p 0 1
func Push(p int) {
	if w.Pushed == limit.Pushes || p >= limit.PRs {
		return
	}
	events := 1
	if w.PRs[p].Base != "master" && tla.Maybe("GitHub reports the push twice") {
		events = 2
	}
	w.Pushed++
	w.PRs[p].Head++
	for range events {
		w.Actions.Start("ci.yml", "pull_request", fmt.Sprintf("refs/pull/%d/merge", p), headOf(p), payload(p, nil))
	}
}

// Retarget changes what a pull request merges into.
//
//tla:values p 0 1
func Retarget(p int) {
	if w.Retargets == limit.Retargets || p >= limit.PRs || w.PRs[p].Head == 0 {
		return
	}
	w.Retargets++
	was := w.PRs[p].Base
	w.PRs[p].Base = map[string]string{"master": "pr-1", "pr-1": "master"}[was]
	w.Actions.Start("pr-title.yml", "pull_request", fmt.Sprintf("refs/pull/%d/merge", p), headOf(p), payload(p, map[string]string{"action": "edited", "changes.base": was}))
}

// Batch is the merge queue testing a new combination.
func Batch() {
	if len(w.Batches) == limit.Batches {
		return
	}
	b := len(w.Batches)
	w.Batches = append(slices.Clone(w.Batches), true)
	event, more := "merge_group", map[string]string{"merge_group.base_ref": "refs/heads/master"}
	if ours() {
		event, more = "push", nil
	}
	w.Actions.Start("ci.yml", event, "refs/heads/"+batchBranch(b), batchHead(b), more)
}

// Drop is the queue giving a batch up; its branch goes.
//
//tla:values b 0 1 2
func Drop(b int) {
	if b < len(w.Batches) {
		w.Batches[b] = false
	}
}

type move struct {
	run *gha.Run
	job string
}

// can lists what can happen next. A force-cancel GitHub accepted takes effect
// within seconds, so at most one more step of that run fits in before it.
func can() (steps []move) {
	for _, r := range w.Actions.Runs {
		if r.Killing {
			return append(moves(r, nil), move{r, ""})
		}
	}
	for _, r := range w.Actions.Runs {
		if !r.Done {
			steps = moves(r, steps)
		}
	}
	return steps
}

func moves(r *gha.Run, to []move) []move {
	for _, path := range r.Paths() {
		if r.Jobs[path].State != "running" {
			continue
		}
		if d, _ := w.Actions.Def(r, path); d.Uses == "" {
			to = append(to, move{r, path})
		}
	}
	return to
}

// Continue makes one of them happen.
func Continue() {
	all := can()
	if len(all) == 0 {
		return
	}
	m := all[0]
	if len(all) > 1 {
		names := make([]string, len(all))
		for i, m := range all {
			names[i] = fmt.Sprintf("run %d: %s", m.run.ID, m.job)
		}
		m = all[slices.Index(names, tla.Choose("next", names...))]
	}
	if m.job != "" {
		step(m.run, m.job, m.run.Jobs[m.job])
	}
	if m.run.Killing {
		w.Actions.Kill(m.run)
	}
}

func step(r *gha.Run, path string, j *gha.Job) {
	a := &w.Actions
	switch {
	case j.Step == 0 && (a.Has(r, path, cancels) || a.Has(r, path, rescope)):
		h, line := hub(), cancels
		if a.Has(r, path, rescope) {
			line = rescope
		}
		args, env := h.Command(r, path, line)
		ended, failed := h.Talk(j, args, env)
		if ended {
			j.Talk, j.Step = nil, 1
		}
		if failed != "" {
			w.Wrong = append(w.Wrong, fmt.Sprintf("run %d of %s: %s %s", r.ID, r.File, line, failed))
		}
		a.Settle()
	case path == "detect":
		a.End(r, path, gha.Success, detect(r))
	case path == "quality-gate":
		gate(r)
	default:
		a.End(r, path, gha.Success, nil)
	}
}

func detect(r *gha.Run) map[string]string {
	base := "master"
	if r.Event == "pull_request" {
		// changes.sh base reads it from the API, not from the event.
		base = w.PRs[r.SHA/10-1].Base
	}
	return map[string]string{
		"tier": "fast", "ci_event": r.Event, "base_ref": base, "tasks": "[]", "jobs": "[]", "job_tasks": "{}", "mutation_count": "0",
		"engine_slices": "[]", "python_slices": "[]", "queue_run_url": "", "has_web": "false",
	}
}

// gate is verdict.py consolidate: red as soon as a lane it waits for was
// stopped instead of passing or being skipped.
func gate(r *gha.Run) {
	d, _ := w.Actions.Def(r, "quality-gate")
	result := gha.Success
	for _, n := range d.Needs {
		if got := r.Jobs[n].Result; got != gha.Success && got != gha.Skipped {
			result = gha.Failure
		}
	}
	w.Gates[r.SHA] = Verdict{result, r.Jobs["detect"].Out["base_ref"]}
	w.Actions.End(r, "quality-gate", result, nil)
}

// NothingWrong: CI's own scripts never fail, which would show as a red check
// on a change that did nothing wrong.
func NothingWrong() bool {
	return len(w.Wrong) == 0 || !scripts.Wanted("PIPELINE_RULES", "NothingWrong")
}

// EveryoneGetsAVerdict: once every run has ended, each pull request's newest
// commit and each batch the queue still holds have a green gate, given for
// the base they will land on. No check fails here, so a red one is false.
//
//tla:atrest
func EveryoneGetsAVerdict() bool {
	if !scripts.Wanted("PIPELINE_RULES", "EveryoneGetsAVerdict") || slices.ContainsFunc(w.Actions.Runs, func(r *gha.Run) bool { return !r.Done }) {
		return true
	}
	for p, pr := range w.PRs {
		if pr.Head > 0 && w.Gates[headOf(p)] != (Verdict{gha.Success, pr.Base}) {
			return false
		}
	}
	for b, on := range w.Batches {
		if on && w.Gates[batchHead(b)].Result != gha.Success {
			return false
		}
	}
	return true
}
