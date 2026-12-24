// Package deploys checks what the pipeline promises after a merge: what lands
// on master reaches production, only once it is green, never backwards, and
// no deploy is stopped halfway.
//
// The workflow files, their conditions and concurrency groups, and the scripts
// that cancel runs and decide the deploy are the repository's own.
package deploys

import (
	"encoding/json"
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

// Part is something production runs.
type Part string

const (
	API       Part = "api"
	Web       Part = "web"
	LinkPages Part = "link pages"
)

const (
	master = "refs/heads/master"
	// Script lines that talk to GitHub, in whichever job: one stops older runs,
	// the other frees deploys stuck at their environment.
	cancels  = "cancel-superseded"
	unwedges = "deploy.sh unwedge"
	// timer is the workflow that runs the second one on a schedule.
	timer = "deploy-unwedge.yml"
)

// size is how much happens in one search, set by PIPELINE_CASE.
type size struct {
	Merges, Dispatches, Stuck, Reruns int
	// Busy: the search begins with the first merge's backend deploy under way,
	// and the second's web deploy while its images still build.
	Busy bool
}

var limit = map[string]size{
	"":         {Merges: 3},
	"dispatch": {Merges: 1, Dispatches: 1},
	"stuck":    {Merges: 2, Stuck: 1},
	"rerun":    {Merges: 2, Reruns: 1},
	"busy":     {Merges: 3, Busy: true},
}[os.Getenv("PIPELINE_CASE")]

type world struct {
	Actions gha.Engine
	// Commits holds the part each master commit changes, from commit 1.
	Commits []Part
	// Live is the commit production runs of each part.
	Live map[Part]int
	// Shipped is the ci/shipped tag, 0 when the repository has none yet.
	Shipped int
	// Red holds the runs a check failed in.
	Red []int
	// Dispatched: somebody ran the workflow by hand on a branch.
	Dispatched bool
	// Reruns counts runs started again.
	Reruns int
	// Stuck holds the runs with a deploy GitHub never let into production.
	Stuck []int
	// Wrong lists what must never happen.
	Wrong []string
	// Stale lists the deploys that began for a commit master had already left.
	Stale []string
}

// Clone copies the state.
func (w *world) Clone() *world {
	c := *w
	c.Actions = w.Actions.Clone()
	c.Red, c.Stuck, c.Commits, c.Wrong, c.Stale, c.Live = slices.Clone(w.Red), slices.Clone(w.Stuck), slices.Clone(w.Commits), slices.Clone(w.Wrong), slices.Clone(w.Stale), maps.Clone(w.Live)
	return &c
}

//tla:env
var w = &world{}

// slow lists the jobs whose end can fall at any moment. The others only check
// or report, and are done at once.
func slow(r *gha.Run, job string) bool {
	// When the web build ends makes no difference to who waits for a deploy.
	if limit.Busy && job == "web-build/cf-build" {
		return false
	}
	return w.Actions.Has(r, job, cancels) || limit.Stuck > 0 && w.Actions.Has(r, job, unwedges) || slices.Contains([]string{
		"detect", "quality-gate", "web-build/cf-build", "build-images/docker-apps",
		// The plan is quick, but its call holds the group deploys share meanwhile.
		"trigger-build/deployment-plan", "trigger-build/trigger-deploy/deploy", "deploy-web/deploy-production", "deploy-usercontent-worker", "mark-shipped",
	}, job) || computes(job)
}

// computes lists the jobs that only work out values for others. They run as
// soon as they can: nothing outside sees when.
func computes(job string) bool {
	return strings.HasSuffix(job, "/affected") || strings.HasSuffix(job, "/docker-release")
}

// compute runs those that are due.
func compute() {
	for again := true; again; {
		again = false
		for _, r := range w.Actions.Runs {
			for _, path := range r.Paths() {
				if j := r.Jobs[path]; !r.Done && j.State == "running" && computes(path) {
					step(r, path, j)
					again = true
				}
			}
		}
	}
}

func Init() {
	w.Actions = gha.Engine{
		Groups: map[string]*gha.Slot{}, Vars: map[string]string{"USERCONTENT_WORKER_DEPLOY": "true"}, Slow: slow, OnCancel: cancelled, Late: late, Enter: enter,
	}
	w.Live = map[Part]int{API: 0, Web: 0, LinkPages: 0}
	if limit.Busy {
		merge(API)
		until(1, "trigger-build/trigger-deploy/deploy", "")
		merge(Web)
		until(2, "deploy-web/deploy-production", "build-images/docker-apps")
	}
}

func late(group string) bool { return tla.Maybe("the group is handed on late", group) }

// until lets the jobs of a run go on, all but one, until another is running or
// nothing is left.
func until(id int, running, but string) {
	r := w.Actions.Runs[id-1]
	for {
		if j := r.Jobs[running]; j != nil && j.State == "running" {
			return
		}
		all := slices.DeleteFunc(moves(r, nil), func(m move) bool { return m.job == but })
		if len(all) == 0 {
			return
		}
		step(r, all[0].job, r.Jobs[all[0].job])
		compute()
	}
}

func cancelled(r *gha.Run, path string, j *gha.Job) {
	if writes(path) != "" && j.Step == 1 {
		w.Wrong = append(w.Wrong, fmt.Sprintf("run %d's %s was stopped while writing production", r.ID, path))
	}
}

// writes returns the part a job deploys.
func writes(path string) Part {
	switch path {
	case "trigger-build/trigger-deploy/deploy":
		return API
	case "deploy-web/deploy-production":
		return Web
	case "deploy-usercontent-worker":
		return LinkPages
	}
	return ""
}

// Merge lands a commit on master.
func Merge(changes Part) {
	if len(w.Commits) < limit.Merges && scripts.Wanted("PIPELINE_PARTS", string(changes)) {
		merge(changes)
	}
}

func merge(changes Part) {
	w.Commits = append(slices.Clone(w.Commits), changes)
	w.Actions.Start(gha.Main(), "push", master, len(w.Commits), nil)
	compute()
}

// Dispatch runs the workflow by hand on a pull request's branch.
func Dispatch() {
	if limit.Dispatches == 0 || w.Dispatched {
		return
	}
	w.Dispatched = true
	w.Actions.Start(gha.Main(), "workflow_dispatch", "refs/heads/feature", 0, nil)
	compute()
}

// Rerun starts a cancelled master run again, as release.sh does when a merge
// superseded the run of a release commit (rerun_cancelled_gate).
//
//tla:values id 1 2
func Rerun(id int) {
	if w.Reruns == limit.Reruns || id > len(w.Actions.Runs) {
		return
	}
	if r := w.Actions.Runs[id-1]; r.Done && r.Cancelling {
		w.Reruns++
		w.Actions.Rerun(r)
		compute()
	}
}

// enter: production admits master only. GitHub once never released a job
// from an environment nobody has to approve (run 37507260357).
func enter(r *gha.Run, path, environment string) string {
	if environment == "production" && r.Ref != master {
		return gha.Refused
	}
	if len(w.Stuck) < limit.Stuck && writes(path) != "" && tla.Choose("GitHub lets it into "+environment, "at once", "never") == "never" {
		w.Stuck = append(slices.Clone(w.Stuck), r.ID)
		return gha.Stuck
	}
	return gha.Entered
}

// can lists what can happen next: a running job gets one step further. A
// force-cancel GitHub accepted takes effect within seconds, so at most one
// more step of that run fits in before it; nothing else does.
func can() (steps []move) {
	for _, r := range w.Actions.Runs {
		if r.Killing {
			return append(moves(r, nil), move{r, ""})
		}
	}
	looks := 0
	for _, r := range w.Actions.Runs {
		if !r.Done {
			steps = moves(r, steps)
		}
		if r.File == timer {
			looks++
		}
	}
	// The timer goes off again and again. Once per stuck deploy is enough here:
	// by then the deploy has waited past the limit.
	if stuck() && looks < len(w.Stuck) && gha.Exists(timer) {
		steps = append(steps, move{nil, timer})
	}
	return steps
}

func stuck() bool {
	return slices.ContainsFunc(w.Actions.Runs, func(r *gha.Run) bool {
		return !r.Done && slices.ContainsFunc(r.Paths(), func(p string) bool { return r.Jobs[p].State == gha.Stuck })
	})
}

type move struct {
	run *gha.Run
	job string
}

func (m move) String() string {
	if m.run == nil {
		return "the timer starts " + m.job
	}
	return fmt.Sprintf("run %d: %s", m.run.ID, m.job)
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
			names[i] = m.String()
		}
		m = all[slices.Index(names, tla.Choose("next", names...))]
	}
	if m.run == nil {
		w.Actions.Start(m.job, "schedule", master, 0, nil)
		return
	}
	if m.job != "" {
		step(m.run, m.job, m.run.Jobs[m.job])
	}
	if m.run.Killing {
		w.Actions.Kill(m.run)
	}
	compute()
}

func step(r *gha.Run, path string, j *gha.Job) {
	a := &w.Actions
	end := func(out map[string]string) { a.End(r, path, gha.Success, out) }
	switch last := path[strings.LastIndex(path, "/")+1:]; {
	case j.Step == 0 && (a.Has(r, path, cancels) || a.Has(r, path, unwedges)):
		h, line := hub(), cancels
		if a.Has(r, path, unwedges) {
			line = unwedges
		}
		args, env := h.Command(r, path, line)
		ended, failed := h.Talk(j, args, env)
		if failed != "" {
			w.Wrong = append(w.Wrong, fmt.Sprintf("run %d: %s %s", r.ID, line, failed))
		}
		if ended {
			j.Talk, j.Step = nil, 1
		}
		a.Settle()
	case path == "detect":
		end(detect(r))
	case path == "quality-gate":
		if tla.Maybe("a check failed in run", r.ID) {
			w.Red = append(slices.Clone(w.Red), r.ID)
			a.End(r, path, gha.Failure, nil)
			return
		}
		a.End(r, path, gate(r), nil)
	case last == "affected":
		end(affected(r))
	case last == "docker-release":
		// Older versions asked nx in this job, not in one of its own.
		api := fmt.Sprint(slices.Contains(changed(r, "build.yml"), API))
		if ask := r.Jobs[strings.TrimSuffix(path, "docker-release")+"affected"]; ask != nil {
			api = ask.Out["api"]
		}
		end(map[string]string{"api_affected": api, "bots_affected": "false", "images_published": api, "apps_tag": fmt.Sprintf("c%d", r.SHA)})
	case last == "deployment-plan":
		end(plan(r, path))
	case writes(path) != "":
		deploy(r, path, j)
	case path == "mark-shipped":
		if r.SHA == len(w.Commits) {
			w.Shipped = r.SHA
		}
		end(nil)
	default:
		end(nil)
	}
}

// gate is verdict.py consolidate: red when a job it waits for did not pass.
func gate(r *gha.Run) string {
	d, _ := w.Actions.Def(r, "quality-gate")
	for _, n := range d.Needs {
		if got := r.Jobs[n].Result; got != gha.Success && got != gha.Skipped {
			return gha.Failure
		}
	}
	return gha.Success
}

func hub() api.GitHub {
	return api.GitHub{
		Actions: &w.Actions, Head: func(r *gha.Run) string { return fmt.Sprintf("c%d", r.SHA) },
		Branch: func(r *gha.Run) string { return strings.TrimPrefix(r.Ref, "refs/heads/") },
		Refs:   func() []string { return []string{"master"} }, Entries: func() []string { return nil },
	}
}

// changed lists the parts changed since the base a master run diffs against:
// the last green run, or the shipped mark when that is older.
func changed(r *gha.Run, file string) []Part {
	base := 0
	for _, x := range w.Actions.Runs {
		if x.Done && x.SHA < r.SHA && x.Conclusion() == gha.Success {
			base = max(base, x.SHA)
		}
	}
	if scripts.Mentions(gha.Repo(), ".github/workflows/"+file, "changes.sh shipped-base") {
		base = min(base, w.Shipped)
	}
	var out []Part
	for i := base; i < r.SHA; i++ {
		out = append(out, w.Commits[i])
	}
	return out
}

var tasks = map[Part][]string{API: {"api:docker:build", "api:test"}, Web: {"web:build"}, LinkPages: {"usercontent-worker:build"}}

// detect's outputs: a commit the merge queue tested keeps only what ships.
func detect(r *gha.Run) map[string]string {
	list := []string{}
	for _, p := range changed(r, r.File) {
		list = append(list, tasks[p]...)
	}
	if r.Event == "workflow_dispatch" {
		// Run by hand, everything counts as changed.
		list = slices.Concat(tasks[API], tasks[Web], tasks[LinkPages])
	}
	tier := "verified"
	if !limit.Busy {
		tier = tla.Choose(fmt.Sprintf("commit %d was tested by the merge queue", r.SHA), "verified", "full")
	}
	if tier == "verified" {
		ships := scripts.Constant(gha.Repo(), "scripts/ci/lib/nx_affected.py", "SHIPPED_TASKS")
		// Older versions kept every task.
		if ships != nil {
			list = slices.DeleteFunc(list, func(t string) bool { return !slices.Contains(ships, t) })
		}
	}
	all, err := json.Marshal(list)
	if err != nil {
		panic(err)
	}
	jobs := "[]"
	if slices.Contains(list, "web:build") {
		jobs = `["web-build"]`
	}
	return map[string]string{
		"tier": tier, "tasks": string(all), "jobs": jobs, "job_tasks": "{}", "mutation_count": "0", "engine_slices": "[]", "ci_event": r.Event,
		"python_slices": "[]", "queue_run_url": "", "has_web": fmt.Sprint(slices.Contains(list, "web:build")),
		"has_python": "true", "has_typescript": "true",
	}
}

func affected(r *gha.Run) map[string]string {
	api := fmt.Sprint(slices.Contains(changed(r, "build.yml"), API))
	return map[string]string{
		"api": api, "bots": "false", "web": "false", "api_image": api, "web_image": "false", "postgres_image": "false", "bots_image": "false",
		"cli_release": "false", "image_tag": fmt.Sprintf("c%d", r.SHA),
	}
}

// plan runs the step that decides what to deploy, with the env it is given.
func plan(r *gha.Run, path string) map[string]string {
	d, _ := w.Actions.Def(r, path)
	for _, s := range d.Steps {
		if s.ID != "plan" {
			continue
		}
		env := map[string]string{}
		for k, v := range s.Env {
			env[k] = w.Actions.Eval(r, path, v)
		}
		out := scripts.Outputs(gha.Repo(), []string{"bash", "-c", s.Run}, env)
		out["apps_image_tag"] = w.Actions.Eval(r, path, "${{ inputs.phase == 'deploy' && inputs.apps_image_tag || '' }}")
		return out
	}
	panic("no step with the id plan in " + path)
}

// deploy checks that the run is still master's tip, writes, and ends.
func deploy(r *gha.Run, path string, j *gha.Job) {
	part := writes(path)
	d, _ := w.Actions.Def(r, path)
	guarded := slices.ContainsFunc(d.Steps, func(s gha.Step) bool { return strings.Contains(s.Run, "deploy.sh freshness") })
	if j.Step == 0 {
		if guarded && r.SHA != len(w.Commits) {
			w.Actions.End(r, path, gha.Success, map[string]string{"stale": "true"})
			return
		}
		j.Step = 1
		if r.SHA != len(w.Commits) {
			w.Stale = append(w.Stale, fmt.Sprintf("run %d began to deploy %s of commit %d when master was at %d", r.ID, part, r.SHA, len(w.Commits)))
		}
		if g := r.Jobs["quality-gate"]; g.Result != gha.Success {
			w.Wrong = append(w.Wrong, fmt.Sprintf("run %d deployed %s and its gate was %q", r.ID, part, g.Result))
		}
		return
	}
	if r.SHA < w.Live[part] {
		w.Wrong = append(w.Wrong, fmt.Sprintf("%s went back from commit %d to %d", part, w.Live[part], r.SHA))
	}
	w.Live[part] = r.SHA
	w.Actions.End(r, path, gha.Success, map[string]string{"stale": "false"})
}

// NothingWrong: production is written only by a green run, never goes back to
// an older commit, and is never left half written.
func NothingWrong() bool {
	return len(w.Wrong) == 0 || !scripts.Wanted("PIPELINE_RULES", "NothingWrong")
}

// NoWastedDeploy: a deploy that begins is of master's newest commit. An older
// one costs minutes and puts production where the next deploy replaces it.
//
//tla:atrest
func NoWastedDeploy() bool {
	return len(w.Stale) == 0 || !scripts.Wanted("PIPELINE_RULES", "NoWastedDeploy")
}

// EverythingShips: once nothing more can happen, production runs the newest
// change to each part, unless the newest run shows that it does not: it is
// red, or GitHub does not let its own deploy in.
//
//tla:atrest
func EverythingShips() bool {
	if len(w.Actions.Runs) == 0 || len(can()) > 0 || !scripts.Wanted("PIPELINE_RULES", "EverythingShips") {
		return true
	}
	var last *gha.Run
	for _, r := range w.Actions.Runs {
		if r.Ref == master && r.File != timer {
			last = r
		}
	}
	if last == nil {
		return true
	}
	if slices.Contains(w.Stuck, last.ID) || slices.Contains(w.Red, last.ID) || len(w.Red) > 0 && last.Conclusion() != gha.Success {
		return true
	}
	for i, part := range w.Commits {
		if w.Live[part] < i+1 {
			return false
		}
	}
	return true
}

// NoFalseRed: a run in which every check passed does not end red.
//
//tla:atrest
func NoFalseRed() bool {
	return !scripts.Wanted("PIPELINE_RULES", "NoFalseRed") || !slices.ContainsFunc(w.Actions.Runs, func(r *gha.Run) bool {
		return r.Done && !r.Cancelling && !slices.Contains(w.Red, r.ID) && r.Conclusion() == gha.Failure
	})
}
