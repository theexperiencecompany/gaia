"""Every function, class, singleton and import under apps/api/app, so a call resolves to what it reaches."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
import functools
from pathlib import Path

from _app_tree import parse_app
from _common import walk

FunctionNode = ast.FunctionDef | ast.AsyncFunctionDef


@dataclass
class Function:
    """One def: its module, qualified name, enclosing class and enclosing function."""

    module: str
    qualname: str
    node: FunctionNode
    cls: str | None
    parent: Function | None
    nested: dict[str, Function] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.module}::{self.qualname}"


@dataclass
class Module:
    """One file's top-level names: defs, classes, instances of its classes, and imports."""

    name: str
    path: Path
    tree: ast.Module
    functions: dict[str, Function] = field(default_factory=dict)
    classes: dict[str, ast.ClassDef] = field(default_factory=dict)
    instances: dict[str, ast.expr] = field(default_factory=dict)
    attributes: dict[str, dict[str, ast.expr]] = field(default_factory=dict)
    imports: dict[str, str] = field(default_factory=dict)


def _module_name(app_root: Path, path: Path) -> str:
    parts = ["app", *path.relative_to(app_root).with_suffix("").parts]
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def _absolute(module: Module, node: ast.ImportFrom) -> str:
    if not node.level:
        return node.module or ""
    package = module.name.split(".")
    if module.path.name != "__init__.py":
        package = package[:-1]
    base = package[: len(package) - (node.level - 1)]
    return ".".join([*base, node.module] if node.module else base)


def _record_imports(module: Module) -> None:
    for node in walk(module.tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    module.imports[alias.asname] = alias.name
                else:
                    root = alias.name.split(".")[0]
                    module.imports.setdefault(root, root)
        elif isinstance(node, ast.ImportFrom):
            source = _absolute(module, node)
            for alias in node.names:
                module.imports[alias.asname or alias.name] = f"{source}.{alias.name}"


def _record_function(
    module: Module, node: FunctionNode, prefix: str, cls: str | None, parent: Function | None
) -> Function:
    function = Function(module.name, f"{prefix}{node.name}", node, cls, parent)
    for child in walk(node):
        if (
            child is not node
            and isinstance(child, FunctionNode)
            and child.name not in function.nested
        ):
            inner = _record_function(module, child, f"{function.qualname}.", None, function)
            function.nested[child.name] = inner
    return function


def _instance_attributes(cls: ast.ClassDef) -> dict[str, ast.expr]:
    """Map each self.<attr> a method assigns to what names its type: a constructor called, or an annotated parameter."""
    out: dict[str, ast.expr] = {}
    for method in cls.body:
        if not isinstance(method, FunctionNode):
            continue
        params = {a.arg: a.annotation for a in method.args.args if a.annotation is not None}
        for node in walk(method):
            if not isinstance(node, ast.Assign | ast.AnnAssign):
                continue
            if isinstance(node.value, ast.Call):
                kind: ast.expr | None = node.value.func
            elif isinstance(node.value, ast.Name):
                kind = params.get(node.value.id)
            else:
                kind = None
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if (
                    kind is not None
                    and isinstance(target, ast.Attribute)
                    and isinstance(target.value, ast.Name)
                    and target.value.id == "self"
                ):
                    out[target.attr] = kind
    return out


def _read_module(app_root: Path, path: Path, tree: ast.Module) -> Module:
    module = Module(_module_name(app_root, path), path, tree)
    _record_imports(module)
    for node in tree.body:
        if isinstance(node, FunctionNode):
            module.functions[node.name] = _record_function(module, node, "", None, None)
        elif isinstance(node, ast.ClassDef):
            module.classes[node.name] = node
            module.attributes[node.name] = _instance_attributes(node)
            for item in node.body:
                if isinstance(item, FunctionNode):
                    qual = f"{node.name}.{item.name}"
                    module.functions[qual] = _record_function(
                        module, item, f"{node.name}.", node.name, None
                    )
        elif isinstance(node, ast.Assign | ast.AnnAssign) and isinstance(node.value, ast.Call):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name):
                    module.instances[target.id] = node.value.func
    return module


def _shape(node: FunctionNode) -> tuple[tuple[str, ...], bool]:
    """Return a method's parameter names and whether it takes *args: what structural typing matches on."""
    return tuple(a.arg for a in node.args.args), node.args.vararg is not None


def _is_abstract(node: FunctionNode) -> bool:
    """Whether a method is declared @abstractmethod: an override always runs in its place."""
    return any(
        (d.id if isinstance(d, ast.Name) else d.attr if isinstance(d, ast.Attribute) else "")
        == "abstractmethod"
        for d in node.decorator_list
    )


# eq=False: an index is itself, so what a rule derives from one can be kept by it.
@dataclass(eq=False)
class CallIndex:
    """The whole app tree, and name resolution across its modules."""

    modules: dict[str, Module]
    _subclasses: dict[str, list[str]] | None = None
    _by_key: dict[str, Function] | None = None
    _dispatched: dict[tuple[str, str], list[Function]] = field(default_factory=dict)
    _implemented_by: dict[str, list[str]] = field(default_factory=dict)

    @classmethod
    @functools.cache
    def read(cls, app_root: Path) -> CallIndex:
        """Index the app once per process; every rule that follows calls shares it."""
        modules: dict[str, Module] = {}
        for path, tree in parse_app(app_root).items():
            module = _read_module(app_root, path, tree)
            modules[module.name] = module
        return cls(modules)

    def functions(self) -> list[Function]:
        out: list[Function] = []
        stack = [f for module in self.modules.values() for f in module.functions.values()]
        while stack:
            function = stack.pop()
            out.append(function)
            stack.extend(function.nested.values())
        return out

    def is_async(self, key: str) -> bool:
        """Whether the function key names is a coroutine function."""
        if self._by_key is None:
            self._by_key = {f.key: f for f in self.functions()}
        function = self._by_key.get(key)
        return function is not None and isinstance(function.node, ast.AsyncFunctionDef)

    def symbol(self, dotted: str, depth: int = 0) -> str:
        """Follow re-exports until dotted names the module that defines it, or leaves the app."""
        if depth > 8 or dotted in self.modules:
            return dotted
        module_name, _, name = dotted.rpartition(".")
        module = self.modules.get(module_name)
        if module is None or name in module.functions or name in module.classes:
            return dotted
        if name in module.instances:
            return dotted
        if name in module.imports:
            return self.symbol(module.imports[name], depth + 1)
        return dotted

    def name_in(self, module: Module, name: str) -> str | None:
        """Return the dotted target a bare name in module refers to, or None for a builtin or local."""
        if name in module.functions or name in module.classes or name in module.instances:
            return f"{module.name}.{name}"
        if name in module.imports:
            return self.symbol(module.imports[name])
        return None

    def split(self, dotted: str) -> tuple[Module, str] | None:
        module_name, _, name = dotted.rpartition(".")
        module = self.modules.get(module_name)
        return (module, name) if module is not None else None

    def method(self, class_dotted: str, name: str, depth: int = 0) -> Function | None:
        """Find the method name on the class class_dotted names, looking through its bases in the app."""
        found = self.split(class_dotted)
        if found is None or depth > 8:
            return None
        module, cls = found
        node = module.classes.get(cls)
        if node is None:
            return None
        own = module.functions.get(f"{cls}.{name}")
        if own is not None:
            return own
        for base in node.bases:
            base_expr = base.value if isinstance(base, ast.Subscript) else base
            if isinstance(base_expr, ast.Name):
                target = self.name_in(module, base_expr.id)
                if target is not None:
                    hit = self.method(target, name, depth + 1)
                    if hit is not None:
                        return hit
        return None

    def bases(self, class_dotted: str) -> list[str]:
        """Return the app classes class_dotted directly inherits from."""
        found = self.split(class_dotted)
        if found is None or found[1] not in found[0].classes:
            return []
        module, cls = found
        out: list[str] = []
        for base in module.classes[cls].bases:
            base_expr = base.value if isinstance(base, ast.Subscript) else base
            if isinstance(base_expr, ast.Name) and (target := self.name_in(module, base_expr.id)):
                out.append(target)
        return out

    def dispatch(self, class_dotted: str, name: str) -> list[Function]:
        """Return every method a call of name on an instance of class_dotted may run: its own and its subclasses' overrides."""
        kept = self._dispatched.get((class_dotted, name))
        if kept is None:
            kept = self._dispatched[class_dotted, name] = self._dispatch(class_dotted, name)
        return kept

    def _dispatch(self, class_dotted: str, name: str) -> list[Function]:
        if self._subclasses is None:
            self._subclasses = {}
            for module in self.modules.values():
                for cls in module.classes:
                    for base in self.bases(f"{module.name}.{cls}"):
                        self._subclasses.setdefault(base, []).append(f"{module.name}.{cls}")
        found: dict[str, Function] = {}
        pending, seen = [class_dotted], set()
        while pending:
            cls = pending.pop()
            if cls in seen:
                continue
            seen.add(cls)
            method = None if self.is_protocol(cls) else self.method(cls, name)
            if method is not None and not _is_abstract(method.node):
                found.setdefault(method.key, method)
            pending.extend(self._subclasses.get(cls, []))
            if cls not in self._implemented_by:
                self._implemented_by[cls] = self._implementers(cls)
            pending.extend(self._implemented_by[cls])
        return list(found.values())

    def _implementers(self, class_dotted: str) -> list[str]:
        """Return the app classes that structurally implement a Protocol: they define all its methods with its parameters."""
        found = self.split(class_dotted)
        if found is None or not self.is_protocol(class_dotted):
            return []
        module, cls = found
        node = module.classes[cls]
        required = {
            m.name: _shape(m)
            for m in node.body
            if isinstance(m, FunctionNode) and not m.name.startswith("_")
        }
        out: list[str] = []
        for other in self.modules.values():
            for name in other.classes:
                if f"{other.name}.{name}" == class_dotted or not required:
                    continue
                if all(
                    (f := other.functions.get(f"{name}.{method}")) is not None
                    and _shape(f.node) == shape
                    for method, shape in required.items()
                ):
                    out.append(f"{other.name}.{name}")
        return out

    def is_protocol(self, class_dotted: str) -> bool:
        """Whether class_dotted names an app Protocol, whose method bodies never run."""
        found = self.split(class_dotted)
        if found is None or found[1] not in found[0].classes:
            return False
        bases = found[0].classes[found[1]].bases
        return any(isinstance(b, ast.Name) and b.id == "Protocol" for b in bases)

    def class_of(self, module: Module, annotation: ast.expr | None) -> str | None:
        """Return the app class an annotation names, unwrapping X | None, Optional[X] and generics."""
        if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
            try:
                annotation = ast.parse(annotation.value, mode="eval").body
            except SyntaxError:
                return None
        if isinstance(annotation, ast.BinOp):
            return self.class_of(module, annotation.left) or self.class_of(module, annotation.right)
        if isinstance(annotation, ast.Subscript):
            return self.class_of(module, annotation.value)
        if isinstance(annotation, ast.Name):
            target = self.name_in(module, annotation.id)
            if (
                target is not None
                and (hit := self.split(target))
                and target.rpartition(".")[2] in hit[0].classes
            ):
                return target
        return None

    def attribute_class(self, class_dotted: str, attr: str) -> str | None:
        """Return the app class of the instance a class's methods store on self.<attr>."""
        found = self.split(class_dotted)
        if found is None:
            return None
        module, cls = found
        return self.class_of(module, module.attributes.get(cls, {}).get(attr))

    def instance_class(self, dotted: str) -> str | None:
        """Return the app class a module-level singleton is an instance of."""
        found = self.split(dotted)
        if found is None:
            return None
        module, name = found
        func = module.instances.get(name)
        if isinstance(func, ast.Name):
            target = self.name_in(module, func.id)
            if (
                target is not None
                and (hit := self.split(target))
                and target.rpartition(".")[2] in hit[0].classes
            ):
                return target
        return None
