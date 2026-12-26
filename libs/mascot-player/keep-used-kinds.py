"""Leave only the object kinds in used-kinds.txt in Rive's object factory, so the compiler drops the rest.

usage: keep-used-kinds.py <core_registry.hpp> <used-kinds.txt>
"""

from pathlib import Path
import re
import sys

FACTORY = "static Core* makeCoreInstance"
FACTORY_END = "return nullptr"
CASE = re.compile(r"\n\s*case (\w+)Base::typeKey:\s*return new \w+\(\);")


def main(registry: Path, used_kinds: Path) -> None:
    """Rewrite the registry in place; fail on a kind the factory does not make."""
    used = {line.split()[1] for line in used_kinds.read_text().splitlines()}
    source = registry.read_text()
    start = source.index(FACTORY)
    end = source.index(FACTORY_END, start)
    factory = source[start:end]
    unknown = used - set(CASE.findall(factory))
    if unknown:
        raise SystemExit(f"Rive's factory does not make: {', '.join(sorted(unknown))}")
    kept = CASE.sub(lambda case: case[0] if case[1] in used else "", factory)
    registry.write_text(source[:start] + kept + source[end:])


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
