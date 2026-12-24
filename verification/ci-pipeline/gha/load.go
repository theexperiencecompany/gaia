// Package gha runs GitHub Actions workflow files: events, jobs, needs, if,
// concurrency groups, reusable workflows and cancelling. It reads the real
// files; only what a job's steps do is supplied by the model.
//
//tla:outside
package gha

import (
	"fmt"
	"os"
	"path/filepath"
	"slices"
	"strings"

	"github.com/rhysd/actionlint"
	"gopkg.in/yaml.v3"
)

// Workflow is one parsed file. It never changes, so it is not state.
type Workflow struct {
	File    string
	Name    string
	Group   *Concurrency
	Jobs    []*JobDef
	Outputs map[string]string // of a reusable workflow
	Inputs  map[string]any    // defaults
	Env     map[string]string
}

// Concurrency is a group; with All, every waiting entry keeps its place
// (queue: max), else only the newest does.
type Concurrency struct {
	Name, Cancel string
	All          bool
}

type JobDef struct {
	ID, If, Uses, Environment string
	Needs                     []string
	With                      map[string]any
	Group                     *Concurrency
	Steps                     []Step
	// cond is If without ${{ }}; status: it calls a status function.
	cond   string
	status bool
}

type Step struct {
	ID, If, Run string
	Env         map[string]string
}

var loaded = map[string]*Workflow{}

// Repo is the checkout whose workflows and scripts are under check.
func Repo() string {
	dir := os.Getenv("PIPELINE_REPO")
	if dir == "" {
		panic("set PIPELINE_REPO to the checkout to check, or use check.py")
	}
	return dir
}

// Main is the file name of the main workflow, by the names it has had.
func Main() string {
	for _, f := range []string{"ci.yml", "main.yml"} {
		if Exists(f) {
			return f
		}
	}
	panic("no main workflow in " + Repo())
}

// Exists reports whether the repository has a workflow file.
func Exists(file string) bool {
	_, err := os.Stat(filepath.Join(Repo(), ".github/workflows", file))
	return err == nil
}

// Load reads a workflow by file name.
func Load(file string) *Workflow {
	if w, ok := loaded[file]; ok {
		return w
	}
	data, err := os.ReadFile(filepath.Join(Repo(), ".github/workflows", file))
	if err != nil {
		panic(err)
	}
	var doc map[string]any
	if err := yaml.Unmarshal(data, &doc); err != nil {
		panic(fmt.Sprintf("%s: %v", file, err))
	}
	w := &Workflow{File: file, Name: text(doc["name"]), Group: concurrency(doc["concurrency"]), Outputs: map[string]string{}, Inputs: map[string]any{}, Env: texts(doc["env"])}
	if on, ok := doc["on"].(map[string]any); ok {
		if call, ok := on["workflow_call"].(map[string]any); ok {
			for name, out := range object(call["outputs"]) {
				w.Outputs[name] = text(object(out)["value"])
			}
			for name, in := range object(call["inputs"]) {
				w.Inputs[name] = object(in)["default"]
			}
		}
	}
	for id, j := range object(doc["jobs"]) {
		w.Jobs = append(w.Jobs, job(id, object(j)))
	}
	slices.SortFunc(w.Jobs, func(a, b *JobDef) int { return strings.Compare(a.ID, b.ID) })
	loaded[file] = w
	return w
}

func job(id string, j map[string]any) *JobDef {
	d := &JobDef{ID: id, If: text(j["if"]), Uses: filepath.Base(text(j["uses"])), With: object(j["with"]), Group: concurrency(j["concurrency"])}
	if text(j["uses"]) == "" {
		d.Uses = ""
	}
	switch n := j["needs"].(type) {
	case string:
		d.Needs = []string{n}
	case []any:
		for _, x := range n {
			d.Needs = append(d.Needs, text(x))
		}
	}
	switch e := j["environment"].(type) {
	case string:
		d.Environment = e
	case map[string]any:
		d.Environment = text(e["name"])
	}
	d.cond = unwrap(d.If)
	d.status = d.cond != "" && usesStatus(d.cond)
	steps, _ := j["steps"].([]any)
	for _, s := range steps {
		m := object(s)
		st := Step{ID: text(m["id"]), If: text(m["if"]), Run: text(m["run"]), Env: texts(m["env"])}
		d.Steps = append(d.Steps, st)
	}
	return d
}

func concurrency(v any) *Concurrency {
	switch c := v.(type) {
	case string:
		return &Concurrency{Name: c}
	case map[string]any:
		return &Concurrency{text(c["group"]), text(c["cancel-in-progress"]), text(c["queue"]) == "max"}
	}
	return nil
}

func texts(v any) map[string]string {
	out := map[string]string{}
	for k, x := range object(v) {
		out[k] = text(x)
	}
	return out
}

func object(v any) map[string]any { m, _ := v.(map[string]any); return m }

func text(v any) string {
	if v == nil {
		return ""
	}
	return fmt.Sprint(v)
}

// Job finds a job by id.
func (w *Workflow) Job(id string) *JobDef {
	for _, j := range w.Jobs {
		if j.ID == id {
			return j
		}
	}
	return nil
}

var parsed = map[string]actionlint.ExprNode{}

func parse(src string) actionlint.ExprNode {
	if n, ok := parsed[src]; ok {
		return n
	}
	n, err := actionlint.NewExprParser().Parse(actionlint.NewExprLexer(src + "}}"))
	if err != nil {
		panic(fmt.Sprintf("expression %q: %v", src, err))
	}
	parsed[src] = n
	return n
}
