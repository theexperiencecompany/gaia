// Package scripts runs the repository's own CI scripts against a fake GitHub
// API and remembers their answers. Nothing here is under check: it is the
// checked repository's code, in another language.
//
//tla:outside
package scripts

import (
	"bytes"
	"context"
	"crypto/sha256"
	_ "embed"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"
)

var (
	mu    sync.Mutex
	known = map[string]string{}
	// version tells apart checkouts at the same path.
	version = os.Getenv("PIPELINE_VERSION")
)

func remember(key string, answer func() string) string {
	mu.Lock()
	defer mu.Unlock()
	if v, ok := known[key]; ok {
		return v
	}
	// Workers are processes; a file each can read saves running a script twice.
	file := filepath.Join(os.TempDir(), fmt.Sprintf("pipeline-%x", sha256.Sum256([]byte(version+key))))
	data, err := os.ReadFile(file)
	if err != nil {
		data = []byte(answer())
		tmp := fmt.Sprintf("%s.%d", file, os.Getpid())
		if os.WriteFile(tmp, data, 0o600) == nil {
			_ = os.Rename(tmp, file)
		}
	}
	known[key] = string(data)
	return known[key]
}

// Turn is where a script stands: it asks GitHub something, or has ended.
type Turn struct {
	// Ask is the request, such as "GET repos/o/r/pulls/1"; "" at the end. A
	// request with a body has it after a space.
	Ask    string
	Failed bool
	Log    string
}

// Next runs a script that talks to GitHub up to its next request. The answers
// are what it was told so far, each a status code, a space and a body. The
// script is run again from its start every time, so between two of its
// requests anything else can happen, as in the real world.
func Next(repo string, args []string, env map[string]string, answers []string) Turn {
	key, err := json.Marshal([]any{repo, args, env, answers})
	if err != nil {
		panic(err)
	}
	out := remember("next "+string(key), func() string {
		var t Turn
		ctx, stop := context.WithCancel(context.Background())
		defer stop()
		n := 0
		srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if n < len(answers) {
				code, body, _ := strings.Cut(answers[n], " ")
				n++
				status, _ := strconv.Atoi(code)
				w.Header().Set("Content-Type", "application/json")
				w.WriteHeader(status)
				fmt.Fprint(w, body)
				return
			}
			body, _ := io.ReadAll(r.Body)
			if t.Ask == "" {
				t.Ask = strings.TrimSpace(r.Method + " " + strings.TrimPrefix(r.URL.RequestURI(), "/") + " " + string(body))
			}
			stop()
		}))
		defer srv.Close()
		full := map[string]string{"GITHUB_API_URL": srv.URL, "GITHUB_GRAPHQL_URL": srv.URL + "/graphql"}
		for k, v := range env {
			full[k] = v
		}
		log, err := command(ctx, repo, args, full)
		if t.Ask == "" {
			t.Failed = err != nil
			t.Log = log
		}
		data, err := json.Marshal(t)
		if err != nil {
			panic(err)
		}
		return string(data)
	})
	var t Turn
	if err := json.Unmarshal([]byte(out), &t); err != nil {
		panic(err)
	}
	return t
}

// Outputs runs a script step and returns what it wrote to GITHUB_OUTPUT.
func Outputs(repo string, args []string, env map[string]string) map[string]string {
	keys := make([]string, 0, len(env))
	for k, v := range env {
		keys = append(keys, k+"="+v)
	}
	sort.Strings(keys)
	out := remember(strings.Join(append(append([]string{repo}, args...), keys...), "\n"), func() string {
		f, err := os.CreateTemp("", "out")
		if err != nil {
			panic(err)
		}
		defer os.Remove(f.Name())
		e := map[string]string{"GITHUB_OUTPUT": f.Name()}
		for k, v := range env {
			e[k] = v
		}
		run(repo, args, e)
		data, err := os.ReadFile(f.Name())
		if err != nil {
			panic(err)
		}
		return string(data)
	})
	res := map[string]string{}
	for _, l := range strings.Split(out, "\n") {
		if k, v, ok := strings.Cut(l, "="); ok {
			res[k] = v
		}
	}
	return res
}

func run(repo string, args []string, env map[string]string) {
	if out, err := command(context.Background(), repo, args, env); err != nil {
		panic(fmt.Sprintf("%v: %v\n%s", args, err, out))
	}
}

//go:embed gh
var gh []byte

// bin is a directory with the stand-in for the gh command.
var bin = sync.OnceValue(func() string {
	dir, err := os.MkdirTemp("", "pipeline-bin")
	if err != nil {
		panic(err)
	}
	if err := os.WriteFile(filepath.Join(dir, "gh"), gh, 0o700); err != nil {
		panic(err)
	}
	return dir
})

func command(ctx context.Context, repo string, args []string, env map[string]string) (string, error) {
	cmd := exec.CommandContext(ctx, args[0], args[1:]...)
	cmd.Dir = repo
	// A script stopped at a request leaves its children to end by themselves.
	cmd.WaitDelay = time.Second
	cmd.Env = []string{"PATH=" + bin() + ":" + os.Getenv("PATH"), "HOME=" + os.Getenv("HOME")}
	for k, v := range env {
		cmd.Env = append(cmd.Env, k+"="+v)
	}
	var out bytes.Buffer
	cmd.Stdout, cmd.Stderr = &out, &out
	err := cmd.Run()
	return out.String(), err
}

var quoted = regexp.MustCompile(`"([^"]+)"`)

// Constant reads the strings of a set constant from a Python file.
func Constant(repo, file, name string) []string {
	data, err := os.ReadFile(filepath.Join(repo, file))
	if err != nil {
		return nil
	}
	_, after, ok := strings.Cut(string(data), "\n"+name+" = ")
	if !ok {
		return nil
	}
	body, _, _ := strings.Cut(after, ")")
	var out []string
	for _, m := range quoted.FindAllStringSubmatch(body, -1) {
		out = append(out, m[1])
	}
	return out
}

// Mentions reports whether a file of the repository contains a text.
func Mentions(repo, file, text string) bool {
	return remember("mentions "+repo+file+text, func() string {
		data, err := os.ReadFile(filepath.Join(repo, file))
		return fmt.Sprint(err == nil && strings.Contains(string(data), text))
	}) == "true"
}

// Wanted reports whether an environment variable, a comma-separated list, names
// something; an unset one names everything. It sets a known bug aside while
// looking for the next.
func Wanted(env, name string) bool {
	list := os.Getenv(env)
	return list == "" || strings.Contains(","+list+",", ","+name+",")
}
