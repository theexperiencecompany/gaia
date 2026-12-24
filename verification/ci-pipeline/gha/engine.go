package gha

import (
	"fmt"
	"maps"
	"slices"
	"strconv"
	"strings"
)

// Results of a job, as needs.<job>.result has them.
const (
	Success   = "success"
	Failure   = "failure"
	Cancelled = "cancelled"
	Skipped   = "skipped"
)

// What Enter answers.
const (
	Entered = "entered"
	Refused = "refused"
	Stuck   = "stuck"
)

// Job is one job of a run, or one call of a reusable workflow.
type Job struct {
	// State is waiting, blocked (on a concurrency group), running or done.
	State  string
	Result string
	// Step counts how far a running job got, for jobs that do several things.
	Step int
	// Talk is what a script of the job asked GitHub and was told, in turn.
	Talk []string
	Out  map[string]string
	In   map[string]string // inputs of a call
	Held []string          // groups it holds
}

// Run is one workflow run.
type Run struct {
	ID         int
	File       string // the workflow file
	Event, Ref string
	SHA        int
	Attempt    int
	// Payload is the event's, by dotted name; github.head_ref and base_ref too.
	Payload map[string]string
	// Killing: a force-cancel was accepted and has not taken effect yet.
	Killing    bool
	Jobs       map[string]*Job // by path: "trigger-build/deployment-plan"
	Cancelling bool
	Done       bool
	Held       []string
	Waiting    bool // blocked on the workflow's own group
	order      []string
	// touched: a job started or ended since the run was last settled.
	touched bool
}

// Slot is a concurrency group in use.
type Slot struct {
	Holder  string
	Pending []string
}

// Engine is the state of GitHub Actions for one repository.
type Engine struct {
	Runs   []*Run
	Groups map[string]*Slot
	Vars   map[string]string
	// Slow names the jobs whose end is a step of its own; every other job is
	// done, successfully, as soon as it starts.
	Slow func(r *Run, job string) bool
	// Late decides whether a group that others wait for is handed on only after
	// the next jobs of the same run asked for it. GitHub does either.
	Late func(group string) bool
	// Enter decides what happens to a job that asks for an environment: it
	// enters, is refused (and fails), or is stuck waiting to be let in.
	Enter func(r *Run, path, environment string) string
	// OnCancel hears of a running job that is stopped.
	OnCancel func(r *Run, path string, j *Job)
}

func (r *Run) root() *Workflow { return Load(r.File) }

// Start begins a run of a workflow file for an event.
func (e *Engine) Start(file, event, ref string, sha int, payload map[string]string) *Run {
	r := &Run{ID: len(e.Runs) + 1, File: file, Event: event, Ref: ref, SHA: sha, Payload: payload}
	e.Runs = append(e.Runs, r)
	e.begin(r)
	return r
}

// Rerun starts every job of a completed run again, as a new attempt.
func (e *Engine) Rerun(r *Run) {
	r.Done, r.Cancelling, r.order = false, false, nil
	e.begin(r)
}

func (e *Engine) begin(r *Run) {
	r.Attempt++
	r.touched = true
	r.Jobs = map[string]*Job{}
	for _, j := range r.root().Jobs {
		r.add(j.ID)
	}
	if g := r.root().Group; g != nil {
		sc := e.scope(r, "", nil)
		if !e.acquire(g, str(sc.fill(g.Name)), truthy(sc.fill(g.Cancel)) && str(sc.fill(g.Cancel)) != "false", owner(r, ""), &r.Held) {
			r.Waiting = true
		}
	}
	e.Settle()
}

func owner(r *Run, path string) string { return strconv.Itoa(r.ID) + ":" + path }

func (e *Engine) find(owner string) (*Run, *Job, string) {
	id, path, _ := strings.Cut(owner, ":")
	n, _ := strconv.Atoi(id)
	r := e.Runs[n-1]
	return r, r.Jobs[path], path
}

// acquire takes a concurrency group or waits for it. A group keeps one holder
// and one pending entry: a newcomer replaces the pending one, which GitHub
// cancels. With queue: max they all wait, first come first served.
func (e *Engine) acquire(def *Concurrency, name string, cancel bool, who string, held *[]string) bool {
	g := e.Groups[name]
	if g == nil {
		g = &Slot{}
		e.Groups[name] = g
	}
	if g.Holder == "" {
		g.Holder = who
		*held = append(*held, name)
		return true
	}
	if !def.All {
		old := g.Pending
		g.Pending = nil
		for _, o := range old {
			e.drop(o)
		}
	}
	g.Pending = append(slices.Clone(g.Pending), who)
	if cancel {
		e.drop(g.Holder)
	}
	return false
}

// drop cancels what an entry of a group stands for.
func (e *Engine) drop(who string) {
	r, j, path := e.find(who)
	if path == "" {
		if r.Waiting {
			r.Waiting = false
			e.Kill(r)
			return
		}
		e.Cancel(r)
		return
	}
	if j.State == "blocked" {
		e.finish(r, path, Cancelled)
		return
	}
	e.stop(r, path)
}

func (e *Engine) release(held *[]string, who string) {
	for _, name := range *held {
		g := e.Groups[name]
		if g.Holder != who {
			continue
		}
		g.Holder = ""
		if len(g.Pending) == 0 {
			delete(e.Groups, name)
			continue
		}
		next := g.Pending[0]
		g.Holder, g.Pending = next, slices.Clone(g.Pending[1:])
		r, j, path := e.find(next)
		if path == "" {
			r.Waiting, r.touched = false, true
			r.Held = append(r.Held, name)
		} else {
			j.Held = append(j.Held, name)
			e.admit(r, path)
		}
	}
	*held = nil
}

// Def returns the definition of the job at a path, with the workflow it is in.
func (e *Engine) Def(r *Run, path string) (*JobDef, *Workflow) {
	at := defs[r.File]
	if d, ok := at[path]; ok {
		return d.job, d.in
	}
	if at == nil {
		at = map[string]place{}
		defs[r.File] = at
	}
	w := r.root()
	parts := strings.Split(path, "/")
	for i, id := range parts {
		d := w.Job(id)
		if i == len(parts)-1 {
			p := place{job: d, in: w}
			for _, n := range d.Needs {
				p.waits = append(p.waits, join(parent(path), n))
			}
			at[path] = p
			break
		}
		w = Load(d.Uses)
	}
	return at[path].job, at[path].in
}

// place is where a job path leads in the files.
type place struct {
	job *JobDef
	in  *Workflow
	// waits lists the paths of the jobs it needs.
	waits []string
}

var defs = map[string]map[string]place{}

func parent(path string) string {
	if i := strings.LastIndex(path, "/"); i >= 0 {
		return path[:i]
	}
	return ""
}

func join(dir, id string) string {
	if dir == "" {
		return id
	}
	return dir + "/" + id
}

// ancestors lists every job a job waits for, directly or not.
func ancestors(w *Workflow, d *JobDef, seen map[string]bool) {
	for _, n := range d.Needs {
		if !seen[n] {
			seen[n] = true
			ancestors(w, w.Job(n), seen)
		}
	}
}

var above = map[*JobDef]map[string]bool{}

// scope builds what expressions of a job (or, with d nil, of the workflow
// called at dir) can read.
func (e *Engine) scope(r *Run, dir string, d *JobDef) *scope {
	gh := lazy(func() any {
		branch := strings.TrimPrefix(r.Ref, "refs/heads/")
		return map[string]any{
			"event_name": r.Event, "ref": r.Ref, "ref_name": branch, "sha": fmt.Sprintf("c%d", r.SHA), "head_ref": r.Payload["head_ref"], "base_ref": r.Payload["base_ref"],
			"run_id": strconv.Itoa(r.ID), "workflow": r.root().Name, "token": "t", "repository_owner": "o", "repository": "o/r", "actor": "bot",
			"event": event(r.Payload),
		}
	})
	inputs := lazy(func() any {
		if dir == "" {
			return none
		}
		return anys(r.Jobs[dir].In)
	})
	vars := lazy(func() any { return anys(e.Vars) })
	sc := &scope{vars: map[string]any{
		"github": gh, "inputs": inputs, "vars": vars, "needs": none, "secrets": none, "runner": none,
		"env": none, "matrix": none, "steps": none, "job": none,
	}}
	sc.cancelled = func() bool { return r.Cancelling }
	if d == nil {
		return sc
	}
	sc.vars["needs"] = lazy(func() any {
		needs := map[string]any{}
		for _, n := range d.Needs {
			j := r.Jobs[join(dir, n)]
			out := map[string]any{}
			for k, v := range j.Out {
				out[k] = v
			}
			needs[n] = map[string]any{"result": j.Result, "outputs": out}
		}
		return needs
	})
	_, w := e.Def(r, join(dir, d.ID))
	all, ok := above[d]
	if !ok {
		all = map[string]bool{}
		ancestors(w, d, all)
		above[d] = all
	}
	// success() looks at every ancestor, not only the direct needs: a skipped
	// one anywhere above makes it false.
	sc.success = func() bool {
		for n := range all {
			if r.Jobs[join(dir, n)].Result != Success {
				return false
			}
		}
		return !r.Cancelling
	}
	sc.failure = func() bool {
		for n := range all {
			if r.Jobs[join(dir, n)].Result == Failure {
				return true
			}
		}
		return false
	}
	return sc
}

var none = map[string]any{}

func anys(m map[string]string) map[string]any {
	out := make(map[string]any, len(m))
	for k, v := range m {
		out[k] = v
	}
	return out
}

// event turns the dotted names of a payload into nested objects.
func event(payload map[string]string) map[string]any {
	out := map[string]any{}
	for name, v := range payload {
		at, parts := out, strings.Split(name, ".")
		for _, p := range parts[:len(parts)-1] {
			next, ok := at[p].(map[string]any)
			if !ok {
				next = map[string]any{}
				at[p] = next
			}
			at = next
		}
		at[parts[len(parts)-1]] = v
	}
	return out
}

// Has reports whether a step of a job runs a script line with a text.
func (e *Engine) Has(r *Run, path, text string) bool {
	d, _ := e.Def(r, path)
	return slices.ContainsFunc(d.Steps, func(s Step) bool { return strings.Contains(s.Run, text) })
}

// StepEnv is what a job's step sees of the env the files give it.
func (e *Engine) StepEnv(r *Run, path string, s Step) map[string]string {
	_, w := e.Def(r, path)
	env := map[string]string{}
	for _, from := range []map[string]string{w.Env, s.Env} {
		for k, v := range from {
			env[k] = e.Eval(r, path, v)
		}
	}
	return env
}

// Eval evaluates a string of a job's definition, such as a step's env.
func (e *Engine) Eval(r *Run, path, src string) string {
	d, _ := e.Def(r, path)
	return str(e.scope(r, parent(path), d).fill(src))
}

// Settle starts, skips and completes everything that can happen by itself.
func (e *Engine) Settle() {
	for changed := true; changed; {
		changed = false
		for _, r := range e.Runs {
			if r.Done || r.Waiting || !r.touched {
				continue
			}
			r.touched = false
			for _, path := range r.Paths() {
				j := r.Jobs[path]
				switch {
				case j == nil || j.State == "done":
				case j.State == "waiting" && e.ready(r, path):
					e.decide(r, path)
				case j.State == "running":
					e.complete(r, path)
				}
			}
			changed = changed || r.touched
			if !r.touched && !slices.ContainsFunc(r.Paths(), func(p string) bool { return r.Jobs[p].State != "done" }) {
				r.Done, changed = true, true
				e.release(&r.Held, owner(r, ""))
			}
		}
	}
}

func (r *Run) Paths() []string { return r.order }

// add gives the run a job; the order stays sorted.
func (r *Run) add(path string) {
	r.Jobs[path] = &Job{State: "waiting"}
	i, _ := slices.BinarySearch(r.order, path)
	r.order = slices.Insert(slices.Clone(r.order), i, path)
}

func (e *Engine) ready(r *Run, path string) bool {
	e.Def(r, path)
	for _, n := range defs[r.File][path].waits {
		if r.Jobs[n].State != "done" {
			return false
		}
	}
	return true
}

// decide evaluates a job's if, and starts it or takes its place in a group.
func (e *Engine) decide(r *Run, path string) {
	d, _ := e.Def(r, path)
	sc := e.scope(r, parent(path), d)
	cond := d.cond
	run := true
	if cond != "" {
		run = truthy(sc.eval(parse(cond)))
	}
	if !d.status {
		run = run && sc.success()
	}
	if !run {
		result := Skipped
		if r.Cancelling {
			result = Cancelled
		}
		e.finish(r, path, result)
		return
	}
	j := r.Jobs[path]
	groups := []*Concurrency{d.Group}
	if d.Uses != "" {
		w := Load(d.Uses)
		j.In = map[string]string{}
		for k, v := range w.Inputs {
			j.In[k] = text(v)
		}
		for k, v := range d.With {
			j.In[k] = str(sc.fill(text(v)))
		}
		groups = append(groups, w.Group)
	}
	admitted := true
	for i, g := range groups {
		if g == nil {
			continue
		}
		at := sc
		if i == 1 {
			at = e.scope(r, path, nil)
		}
		cancel := str(at.fill(g.Cancel))
		if !e.acquire(g, str(at.fill(g.Name)), cancel == "true", owner(r, path), &j.Held) {
			admitted = false
			break
		}
	}
	if !admitted {
		j.State = "blocked"
		return
	}
	e.admit(r, path)
}

// admit lets a job run.
func (e *Engine) admit(r *Run, path string) {
	d, _ := e.Def(r, path)
	j := r.Jobs[path]
	r.touched = true
	if name := e.Eval(r, path, d.Environment); name != "" && e.Enter != nil {
		switch e.Enter(r, path, name) {
		case Refused:
			e.finish(r, path, Failure)
			return
		case Stuck:
			j.State = Stuck
			return
		}
	}
	j.State = "running"
	if d.Uses != "" {
		for _, c := range Load(d.Uses).Jobs {
			r.add(join(path, c.ID))
		}
	}
}

// complete ends a call whose jobs are all done, and a quick job at once.
func (e *Engine) complete(r *Run, path string) bool {
	d, _ := e.Def(r, path)
	if d.Uses == "" {
		if e.Slow(r, path) {
			return false
		}
		e.finish(r, path, Success)
		return true
	}
	w := Load(d.Uses)
	result, jobs := Success, map[string]any{}
	for _, c := range w.Jobs {
		k := r.Jobs[join(path, c.ID)]
		if k.State != "done" {
			return false
		}
		out := map[string]any{}
		for n, v := range k.Out {
			out[n] = v
		}
		jobs[c.ID] = map[string]any{"result": k.Result, "outputs": out}
		switch {
		case k.Result == Failure:
			result = Failure
		case k.Result == Cancelled && result != Failure:
			result = Cancelled
		}
	}
	sc := e.scope(r, path, nil)
	sc.vars["jobs"] = jobs
	out := map[string]string{}
	for n, src := range w.Outputs {
		out[n] = str(sc.fill(src))
	}
	r.Jobs[path].Out = out
	e.finish(r, path, result)
	return true
}

func (e *Engine) finish(r *Run, path, result string) {
	j := r.Jobs[path]
	j.State, j.Result, r.touched = "done", result, true
	who := owner(r, path)
	if slices.ContainsFunc(j.Held, func(n string) bool {
		return e.Groups[n].Holder == who && len(e.Groups[n].Pending) > 0 && e.Late != nil && e.Late(n)
	}) {
		// Ends the calls this job was the last of, then starts what they held up.
		for again := true; again; {
			again = false
			for _, p := range r.Paths() {
				if k := r.Jobs[p]; k.State == "waiting" && e.ready(r, p) {
					e.decide(r, p)
					again = true
				}
			}
		}
	}
	e.release(&j.Held, who)
}

// End is a slow job ending.
func (e *Engine) End(r *Run, path, result string, out map[string]string) {
	r.Jobs[path].Out = out
	e.finish(r, path, result)
	e.Settle()
}

// stop ends a running job early.
func (e *Engine) stop(r *Run, path string) {
	for _, p := range r.Paths() {
		if j := r.Jobs[p]; (p == path || strings.HasPrefix(p, path+"/")) && j.State != "done" {
			if d, _ := e.Def(r, p); j.State == "running" && d.Uses == "" && e.OnCancel != nil {
				e.OnCancel(r, p, j)
			}
			e.leave(owner(r, p))
			e.finish(r, p, Cancelled)
		}
	}
}

// leave gives up a place in a queue for a group.
func (e *Engine) leave(who string) {
	for _, g := range e.Groups {
		g.Pending = slices.DeleteFunc(slices.Clone(g.Pending), func(p string) bool { return p == who })
	}
}

// Cancel is the plain cancel: running jobs stop, and jobs whose if says
// always() or cancelled() still run. It does not free a job stuck at its
// environment: run 37507260357 held one for days while every push cancelled it.
func (e *Engine) Cancel(r *Run) {
	if r.Done || r.Cancelling {
		return
	}
	r.Cancelling, r.touched = true, true
	for _, p := range r.Paths() {
		d, _ := e.Def(r, p)
		if j := r.Jobs[p]; d.Uses == "" && (j.State == "running" || j.State == "blocked") {
			e.stop(r, p)
		}
	}
	e.Settle()
}

// Kill is the force-cancel: nothing of the run goes on.
func (e *Engine) Kill(r *Run) {
	if r.Done {
		return
	}
	r.Cancelling = true
	for _, p := range r.Paths() {
		if !strings.Contains(p, "/") {
			e.stop(r, p)
		}
	}
	r.Done, r.Killing, r.Waiting, r.touched = true, false, false, false
	e.release(&r.Held, owner(r, ""))
	e.leave(owner(r, ""))
	e.Settle()
}

// Conclusion is what the run ended as.
func (r *Run) Conclusion() string {
	out := Success
	for _, p := range r.Paths() {
		if strings.Contains(p, "/") {
			continue
		}
		switch r.Jobs[p].Result {
		case Failure:
			return Failure
		case Cancelled:
			out = Cancelled
		}
	}
	return out
}

// Clone copies the whole state.
func (e *Engine) Clone() Engine {
	c := *e
	c.Runs = slices.Clone(e.Runs)
	for i, r := range e.Runs {
		k := *r
		k.Held = slices.Clone(r.Held)
		k.Jobs = make(map[string]*Job, len(r.Jobs))
		for p, j := range r.Jobs {
			x := *j
			x.Out, x.In, x.Held, x.Talk = maps.Clone(j.Out), maps.Clone(j.In), slices.Clone(j.Held), slices.Clone(j.Talk)
			k.Jobs[p] = &x
		}
		c.Runs[i] = &k
	}
	c.Groups = make(map[string]*Slot, len(e.Groups))
	for n, g := range e.Groups {
		c.Groups[n] = &Slot{g.Holder, slices.Clone(g.Pending)}
	}
	return c
}
