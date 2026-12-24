package gha

import (
	"encoding/json"
	"fmt"
	"math"
	"strconv"
	"strings"

	"github.com/rhysd/actionlint"
)

// scope is what an expression can read.
type scope struct {
	vars map[string]any
	// The status functions, which depend on the job being decided.
	success, failure, cancelled func() bool
}

// lazy is a context built when an expression first reads it.
type lazy func() any

// usesStatus reports whether an if condition calls a status function; one that
// does not gets an implicit success().
func usesStatus(src string) bool {
	found := false
	actionlint.VisitExprNode(parse(src), func(n, _ actionlint.ExprNode, entering bool) {
		if f, ok := n.(*actionlint.FuncCallNode); ok && entering {
			switch strings.ToLower(f.Callee) {
			case "success", "failure", "cancelled", "always":
				found = true
			}
		}
	})
	return found
}

func unwrap(src string) string {
	s := strings.TrimSpace(src)
	if strings.HasPrefix(s, "${{") && strings.HasSuffix(s, "}}") && strings.Count(s, "${{") == 1 {
		return s[3 : len(s)-2]
	}
	return s
}

// fill evaluates a string with ${{ }} parts; one that is a single expression
// keeps its type.
func (sc *scope) fill(src string) any {
	s := strings.TrimSpace(src)
	if strings.HasPrefix(s, "${{") && strings.HasSuffix(s, "}}") && strings.Count(s, "${{") == 1 {
		return sc.eval(parse(s[3 : len(s)-2]))
	}
	var out strings.Builder
	for {
		i := strings.Index(src, "${{")
		if i < 0 {
			out.WriteString(src)
			return out.String()
		}
		j := strings.Index(src[i:], "}}")
		out.WriteString(src[:i])
		out.WriteString(str(sc.eval(parse(src[i+3 : i+j]))))
		src = src[i+j+2:]
	}
}

func (sc *scope) eval(n actionlint.ExprNode) any {
	switch n := n.(type) {
	case *actionlint.NullNode:
		return nil
	case *actionlint.BoolNode:
		return n.Value
	case *actionlint.IntNode:
		return float64(n.Value)
	case *actionlint.FloatNode:
		return n.Value
	case *actionlint.StringNode:
		return n.Value
	case *actionlint.VariableNode:
		v, ok := sc.vars[strings.ToLower(n.Name)]
		if !ok {
			panic("the interpreter has no context " + n.Name)
		}
		if f, ok := v.(lazy); ok {
			v = f()
			sc.vars[strings.ToLower(n.Name)] = v
		}
		return v
	case *actionlint.ObjectDerefNode:
		return property(sc.eval(n.Receiver), n.Property)
	case *actionlint.ArrayDerefNode:
		m, _ := sc.eval(n.Receiver).(map[string]any)
		out := star{}
		for _, v := range m {
			out = append(out, v)
		}
		return out
	case *actionlint.IndexAccessNode:
		return property(sc.eval(n.Operand), str(sc.eval(n.Index)))
	case *actionlint.NotOpNode:
		return !truthy(sc.eval(n.Operand))
	case *actionlint.LogicalOpNode:
		l := sc.eval(n.Left)
		if n.Kind == actionlint.LogicalOpNodeKindAnd && !truthy(l) || n.Kind == actionlint.LogicalOpNodeKindOr && truthy(l) {
			return l
		}
		return sc.eval(n.Right)
	case *actionlint.CompareOpNode:
		return compare(n.Kind, sc.eval(n.Left), sc.eval(n.Right))
	case *actionlint.FuncCallNode:
		return sc.call(n)
	}
	panic(fmt.Sprintf("the interpreter cannot evaluate %T", n))
}

// star is what needs.* gives; a property of it is that property of each.
type star []any

func property(v any, name string) any {
	switch v := v.(type) {
	case map[string]any:
		for k, x := range v {
			if strings.EqualFold(k, name) {
				return x
			}
		}
	case star:
		out := []any{}
		for _, x := range v {
			out = append(out, property(x, name))
		}
		return out
	}
	return nil
}

func (sc *scope) call(n *actionlint.FuncCallNode) any {
	args := make([]any, len(n.Args))
	for i, a := range n.Args {
		args[i] = sc.eval(a)
	}
	switch strings.ToLower(n.Callee) {
	case "always":
		return true
	case "success":
		return sc.success()
	case "failure":
		return sc.failure()
	case "cancelled":
		return sc.cancelled()
	case "contains":
		if list, ok := args[0].([]any); ok {
			for _, x := range list {
				if looseEqual(x, args[1]) {
					return true
				}
			}
			return false
		}
		return strings.Contains(strings.ToLower(str(args[0])), strings.ToLower(str(args[1])))
	case "startswith":
		return strings.HasPrefix(strings.ToLower(str(args[0])), strings.ToLower(str(args[1])))
	case "endswith":
		return strings.HasSuffix(strings.ToLower(str(args[0])), strings.ToLower(str(args[1])))
	case "format":
		out := str(args[0])
		for i, a := range args[1:] {
			out = strings.ReplaceAll(out, "{"+strconv.Itoa(i)+"}", str(a))
		}
		return out
	case "fromjson":
		var v any
		if err := json.Unmarshal([]byte(str(args[0])), &v); err != nil {
			// A real run fails here too: the job's condition can't be read.
			panic(fmt.Sprintf("fromJSON(%q): %v", str(args[0]), err))
		}
		return v
	}
	panic("the interpreter has no function " + n.Callee)
}

func truthy(v any) bool {
	switch v := v.(type) {
	case nil:
		return false
	case bool:
		return v
	case string:
		return v != ""
	case float64:
		return v != 0 && !math.IsNaN(v)
	}
	return true
}

func str(v any) string {
	switch v := v.(type) {
	case nil:
		return ""
	case float64:
		return strconv.FormatFloat(v, 'f', -1, 64)
	}
	return fmt.Sprint(v)
}

func number(v any) float64 {
	switch v := v.(type) {
	case nil:
		return 0
	case bool:
		if v {
			return 1
		}
		return 0
	case float64:
		return v
	case string:
		if v == "" {
			return 0
		}
		if f, err := strconv.ParseFloat(v, 64); err == nil {
			return f
		}
	}
	return math.NaN()
}

// looseEqual is Actions' ==: strings ignore case, different types compare as
// numbers.
func looseEqual(a, b any) bool {
	x, ok1 := a.(string)
	y, ok2 := b.(string)
	if ok1 && ok2 {
		return strings.EqualFold(x, y)
	}
	if p, ok := a.(bool); ok {
		if q, ok := b.(bool); ok {
			return p == q
		}
	}
	return number(a) == number(b)
}

func compare(k actionlint.CompareOpNodeKind, a, b any) bool {
	switch k {
	case actionlint.CompareOpNodeKindEq:
		return looseEqual(a, b)
	case actionlint.CompareOpNodeKindNotEq:
		return !looseEqual(a, b)
	case actionlint.CompareOpNodeKindLess:
		return number(a) < number(b)
	case actionlint.CompareOpNodeKindLessEq:
		return number(a) <= number(b)
	case actionlint.CompareOpNodeKindGreater:
		return number(a) > number(b)
	case actionlint.CompareOpNodeKindGreaterEq:
		return number(a) >= number(b)
	}
	panic("unknown comparison")
}
