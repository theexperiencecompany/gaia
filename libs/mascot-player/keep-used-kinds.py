"""Leave only the object kinds in used-kinds.txt in Rive's object factory, so the compiler drops the rest.

usage: keep-used-kinds.py < core_registry.hpp > slim_registry.hpp
"""

from pathlib import Path
import re
import sys

USED_KINDS = Path(__file__).with_name("used-kinds.txt")
FACTORY = "static Core* makeCoreInstance"
FACTORY_END = "return nullptr"
CASE = re.compile(r"\n\s*case (\w+)Base::typeKey:\s*return new \w+\(\);")


def only_used_kinds(registry: str) -> str:
    """Return the registry with the unused kinds gone; fail on a kind the factory does not make."""
    used = {line.split()[1] for line in USED_KINDS.read_text().splitlines()}
    start = registry.index(FACTORY)
    end = registry.index(FACTORY_END, start)
    factory = registry[start:end]
    unknown = used - set(CASE.findall(factory))
    if unknown:
        raise SystemExit(f"Rive's factory does not make: {', '.join(sorted(unknown))}")
    kept = CASE.sub(lambda case: case[0] if case[1] in used else "", factory)
    return registry[:start] + kept + registry[end:]


if __name__ == "__main__":
    sys.stdout.write(only_used_kinds(sys.stdin.read()))
