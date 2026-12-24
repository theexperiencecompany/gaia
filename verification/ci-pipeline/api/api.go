// Package api answers the requests CI's scripts send to GitHub from the state
// of the simulated Actions.
//
//tla:outside
package api

import (
	"encoding/json"
	"fmt"
	"net/url"
	"slices"
	"strconv"
	"strings"

	"github.com/theexperiencecompany/gaia/verification/ci-pipeline/gha"
	"github.com/theexperiencecompany/gaia/verification/ci-pipeline/scripts"
)

const root = "repos/o/r/"

// longAgo is when every job started: a wait that has a limit is over it. What
// a script does in the time before is not modelled.
const longAgo = "2020-01-01T00:00:00Z"

// GitHub is what the API knows beyond the runs.
type GitHub struct {
	Actions *gha.Engine
	// Head names a commit as the API does.
	Head func(r *gha.Run) string
	// Branch is the branch a run belongs to.
	Branch func(r *gha.Run) string
	// Refs lists the branches that exist.
	Refs func() []string
	// Entries lists the merge queue's entries, oldest first, by head commit.
	Entries func() []string
}

// Talk lets a job's script get one request further. It reports whether the
// script has ended, and how it failed if it did. A script that looks at the
// same things over and over is kept at one round of looking: only what it was
// told since its last change to anything counts.
func (g GitHub) Talk(j *gha.Job, args []string, env map[string]string) (ended bool, failure string) {
	answers := make([]string, 0, len(j.Talk)/2)
	for i := 1; i < len(j.Talk); i += 2 {
		answers = append(answers, j.Talk[i])
	}
	t := scripts.Next(gha.Repo(), args, env, answers)
	if t.Ask == "" {
		if t.Failed {
			lines := strings.Split(strings.TrimSpace(t.Log), "\n")
			failure = "failed: " + lines[len(lines)-1]
		}
		return true, failure
	}
	told := slices.Clone(j.Talk)
	for i := len(told) - 2; i >= 0 && strings.HasPrefix(told[i], "GET "); i -= 2 {
		if told[i] == t.Ask {
			told = told[:i]
			break
		}
	}
	j.Talk = append(told, t.Ask, g.Answer(t.Ask))
	return false, ""
}

// Answer carries a request out.
func (g GitHub) Answer(ask string) string {
	method, rest, _ := strings.Cut(ask, " ")
	uri, body, _ := strings.Cut(rest, " ")
	u, err := url.Parse(uri)
	if err != nil {
		panic(err)
	}
	path, q := strings.TrimPrefix(u.Path, root), u.Query()
	at := strings.Split(path, "/")
	switch {
	case u.Path == "graphql" && strings.Contains(body, "mergeQueue"):
		return ok(g.queue())
	case strings.HasPrefix(path, "rules/branches/"):
		return ok([]any{map[string]any{"type": "merge_queue", "parameters": map[string]any{"grouping_strategy": "HEADGREEN"}}})
	case strings.HasPrefix(path, "git/matching-refs/heads/"):
		list := []any{}
		for _, b := range g.Refs() {
			if strings.HasPrefix(b, strings.TrimPrefix(path, "git/matching-refs/heads/")) {
				list = append(list, map[string]any{"ref": "refs/heads/" + b})
			}
		}
		return ok(list)
	case method == "GET" && strings.HasPrefix(path, "actions/") && at[len(at)-1] == "runs":
		file := ""
		if at[1] == "workflows" {
			file = at[2]
		}
		return ok(map[string]any{"total_count": 1, "workflow_runs": g.runs(file, q)})
	case strings.HasPrefix(path, "actions/runs/"):
		id, _ := strconv.Atoi(at[2])
		r := g.Actions.Runs[id-1]
		switch {
		case len(at) == 3:
			return ok(g.run(r))
		case at[3] == "jobs":
			return ok(map[string]any{"total_count": 1, "jobs": jobs(r)})
		case at[3] == "pending_deployments":
			// The environment has no reviewers and no timer, as production has.
			gates := []any{}
			if status(r) == "waiting" {
				gates = append(gates, map[string]any{"wait_timer": 0, "reviewers": []any{}})
			}
			return ok(gates)
		case at[3] == "force-cancel" && r.Done, at[3] == "cancel" && r.Done:
			return "409 {}"
		case at[3] == "force-cancel":
			r.Killing = true
			return "202 {}"
		case at[3] == "cancel":
			g.Actions.Cancel(r)
			return "202 {}"
		case at[3] == "rerun" && !r.Done:
			return "403 {\"message\":\"This workflow is already running\"}"
		case at[3] == "rerun":
			g.Actions.Rerun(r)
			return "201 {}"
		}
	}
	panic("the simulated GitHub has no answer to " + ask)
}

func ok(v any) string {
	data, err := json.Marshal(v)
	if err != nil {
		panic(err)
	}
	return "200 " + string(data)
}

func (g GitHub) runs(file string, q url.Values) []any {
	list := []any{}
	for _, r := range slices.Backward(g.Actions.Runs) {
		have := map[string]string{"branch": g.Branch(r), "event": r.Event, "status": status(r), "head_sha": g.Head(r)}
		match := file == "" || file == r.File
		for k, v := range have {
			match = match && (q.Get(k) == "" || q.Get(k) == v)
		}
		if match {
			list = append(list, g.run(r))
		}
	}
	if n, err := strconv.Atoi(q.Get("per_page")); err == nil && len(list) > n && n == 1 {
		list = list[:1]
	}
	return list
}

func (g GitHub) run(r *gha.Run) map[string]any {
	return map[string]any{"id": r.ID, "status": status(r), "head_branch": g.Branch(r), "event": r.Event, "head_sha": g.Head(r)}
}

func status(r *gha.Run) string {
	switch {
	case r.Done:
		return "completed"
	case r.Waiting:
		return "pending"
	case slices.ContainsFunc(r.Paths(), func(p string) bool { return r.Jobs[p].State == gha.Stuck }):
		return "waiting"
	}
	return "in_progress"
}

func jobs(r *gha.Run) []any {
	list := []any{}
	for _, p := range r.Paths() {
		// Live: a job is listed only once the jobs it needs are done.
		s := map[string]string{"blocked": "pending", "running": "in_progress", "done": "completed", gha.Stuck: "waiting"}[r.Jobs[p].State]
		// Live: the call of another workflow is not listed once its jobs are.
		calls := slices.ContainsFunc(r.Paths(), func(q string) bool { return strings.HasPrefix(q, p+"/") })
		if s != "" && !calls {
			list = append(list, map[string]any{"name": strings.ReplaceAll(p, "/", " / "), "status": s, "started_at": longAgo})
		}
	}
	return list
}

func (g GitHub) queue() any {
	nodes := []any{}
	for i, head := range g.Entries() {
		nodes = append(nodes, map[string]any{"position": i + 1, "state": "AWAITING_CHECKS", "headCommit": map[string]any{"oid": head}})
	}
	return map[string]any{"data": map[string]any{"repository": map[string]any{"mergeQueue": map[string]any{"entries": map[string]any{"totalCount": len(nodes), "nodes": nodes}}}}}
}

// Env is what every script of a run sees, beside its step's own env.
func (g GitHub) Env(r *gha.Run) map[string]string {
	return map[string]string{
		"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": "o/r", "GITHUB_RUN_ID": fmt.Sprint(r.ID), "GITHUB_RUN_ATTEMPT": fmt.Sprint(r.Attempt),
		"GITHUB_WORKFLOW_REF": "o/r/.github/workflows/" + r.File + "@" + r.Ref, "GITHUB_REF": r.Ref, "GITHUB_REF_NAME": strings.TrimPrefix(r.Ref, "refs/heads/"),
		"GITHUB_HEAD_REF": r.Payload["head_ref"], "GITHUB_BASE_REF": r.Payload["base_ref"], "GITHUB_EVENT_NAME": r.Event, "GITHUB_SHA": g.Head(r),
		"GITHUB_API_ATTEMPTS": "1", "GITHUB_OUTPUT": "/dev/null", "CANCEL_WAIT_SECS": "1000", "POLL_SECS": "0", "UNWEDGE_POLL_SECS": "0",
	}
}

// Command is the script line of a step of a job that contains a text, ready
// to run, with the env the files give it; nil when no step has it.
func (g GitHub) Command(r *gha.Run, path, text string) ([]string, map[string]string) {
	d, _ := g.Actions.Def(r, path)
	for _, s := range d.Steps {
		if !strings.Contains(s.Run, text) {
			continue
		}
		env := g.Env(r)
		for k, v := range g.Actions.StepEnv(r, path, s) {
			env[k] = v
		}
		return []string{"bash", "-c", s.Run}, env
	}
	return nil, nil
}
