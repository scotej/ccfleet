#!/usr/bin/env python3
"""Run every test, a few at a time in parallel: python3 tests/run.py [name ...]

Many tests drive real git, ccusage or a terminal and mostly wait, so running
them side by side takes seconds instead of minutes. A name picks the files that
contain it, e.g. `dashboard`. Plain unittest works too, only slower.
"""
import ast
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
PER_PROCESS = 4


def groups(names):
    for path in sorted(HERE.glob("test_*.py")):
        if names and not any(name in path.stem for name in names):
            continue
        for item in ast.parse(path.read_text(encoding="utf-8")).body:
            tests = [m.name for m in getattr(item, "body", []) if isinstance(m, ast.FunctionDef) and m.name.startswith("test")]
            if isinstance(item, ast.ClassDef) and tests:
                parts = -(-len(tests) // PER_PROCESS)
                for part in range(parts):
                    yield ["%s.%s.%s" % (path.stem, item.name, test) for test in tests[part::parts]]


def run(tests):
    done = subprocess.run([sys.executable, "-m", "unittest"] + tests, cwd=str(HERE), text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    count = re.search(r"^Ran (\d+) test", done.stdout, re.M)
    return done.returncode or not count, int(count.group(1)) if count else 0, done.stdout


def main():
    began, jobs = time.monotonic(), list(groups(sys.argv[1:]))
    if not jobs:
        sys.exit("no test files match")
    total = failed = 0
    with ThreadPoolExecutor(max(2, min(8, (os.cpu_count() or 2) // 2 + 1))) as pool:
        for bad, count, output in pool.map(run, jobs):
            total += count
            if bad:
                failed += 1
                print(output)
    print("%d tests in %.0f s, %s" % (total, time.monotonic() - began, "%d group(s) FAILED" % failed if failed else "all passed"))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
