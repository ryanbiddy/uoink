"""Check a staged Uoink payload against the files that define it."""
import argparse
import ast
import re
import sys
import tempfile
from pathlib import Path

DASHBOARD_IN_PYTHON = (
    re.compile(r'"/dashboard/([\w.-]+\.(?:js|css|html))"'),
    re.compile(r'"dashboard"\s*/\s*"([\w.-]+\.(?:js|css|html))"'),
    re.compile(r'\(\s*"([\w.-]+\.(?:js|css|html))"\s*,\s*"text/'),
)
DASHBOARD_IN_PAGES = re.compile(r'["\'](?:/dashboard)?/([\w.-]+\.(?:js|css|html))["\']')
CORE_STRING = re.compile(r"uoink_core\.(\w+)[\w.]*")
MIGRATION = re.compile(r"(\d{4})_[\w.-]+\.sql")
RECEIPT_MIGRATION = re.compile(r'"migrations/(\d{4}_[\w.-]+\.sql)"')


def python_files(stage):
    files = sorted(stage.glob("*.py"))
    core = stage / "uoink_core"
    if core.is_dir():
        files += sorted(p for p in core.rglob("*.py") if "__pycache__" not in p.parts)
    return files


def core_imports(path, stage):
    tree = ast.parse(path.read_text(encoding="utf-8-sig"), str(path))
    in_core = path.parent == stage / "uoink_core"
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("uoink_core."):
                    yield alias.name.split(".")[1]
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if (node.level == 0 and module == "uoink_core") or (node.level == 1 and in_core and not module):
                for alias in node.names:
                    if alias.name != "*":
                        yield alias.name
            elif node.level == 0 and module.startswith("uoink_core."):
                yield module.split(".")[1]
            elif node.level == 1 and in_core and module:
                yield module.split(".")[0]
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            match = CORE_STRING.fullmatch(node.value)
            if match:
                yield match.group(1)


def dashboard_refs(stage):
    refs = {}
    for path in python_files(stage):
        text = path.read_text(encoding="utf-8-sig")
        for pattern in DASHBOARD_IN_PYTHON:
            for name in pattern.findall(text):
                refs.setdefault(name, path.relative_to(stage).as_posix())
    dash = stage / "assets" / "dashboard"
    for path in sorted(dash.glob("*.html")) + sorted(dash.glob("*.js")):
        for name in DASHBOARD_IN_PAGES.findall(path.read_text(encoding="utf-8-sig")):
            refs.setdefault(name, path.relative_to(stage).as_posix())
    return refs


def schema_target(receipt):
    tree = ast.parse((receipt / "constants.py").read_text(encoding="utf-8-sig"))
    for node in tree.body:
        if (isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
                and type(node.value.value) is int
                and any(isinstance(t, ast.Name) and t.id == "CURRENT_SCHEMA_TARGET" for t in node.targets)):
            return node.value.value
    raise SystemExit("payload: CURRENT_SCHEMA_TARGET not found in the install receipt constants")


def source_files(source):
    for folder, pattern in (("uoink_core", "*.py"), ("migrations", "*.sql"), ("assets/dashboard", "*")):
        for path in sorted((source / folder).rglob(pattern)):
            if path.is_file() and "__pycache__" not in path.parts:
                yield path.relative_to(source).as_posix()


def check(stage, receipt, source=None, open_db=False):
    problems = []
    core = stage / "uoink_core"
    modules = set()
    for path in python_files(stage):
        for name in sorted(set(core_imports(path, stage))):
            modules.add(name)
            if not ((core / (name + ".py")).is_file() or (core / name / "__init__.py").is_file()):
                problems.append("missing uoink_core/%s.py (imported by %s)" % (name, path.relative_to(stage).as_posix()))
    refs = dashboard_refs(stage)
    for name, user in sorted(refs.items()):
        if not (stage / "assets" / "dashboard" / name).is_file():
            problems.append("missing assets/dashboard/%s (named by %s)" % (name, user))
    target = schema_target(receipt)
    staged = {}
    for path in (stage / "migrations").glob("*.sql"):
        match = MIGRATION.fullmatch(path.name)
        if match:
            staged[path.name] = int(match.group(1))
    newest = max(staged.values(), default=0)
    if newest != target:
        problems.append("newest staged migration is %04d but the install receipt targets %d" % (newest, target))
    listed = set(RECEIPT_MIGRATION.findall((receipt / "launcher.py").read_text(encoding="utf-8-sig")))
    if not listed:
        problems.append("the install receipt lists no migrations")
    for name in sorted(listed - set(staged)):
        problems.append("missing migrations/%s (listed by the install receipt)" % name)
    if source is not None:
        for rel in source_files(source):
            if not (stage / rel).is_file():
                problems.append("not staged: %s" % rel)
    if open_db and not problems:
        sys.path.insert(0, str(stage))
        import index
        with tempfile.TemporaryDirectory(prefix="uoink-stage-") as temp:
            idx = index.Index.open(Path(temp) / "payload.db")
            try:
                applied = {int(row[0]) for row in idx._conn.execute("SELECT version FROM schema_version")}
            finally:
                idx.close()
        if max(applied, default=0) != target:
            problems.append("a new database reached schema %s, not the receipt target %d" % (max(applied, default=0), target))
        for version in sorted(set(staged.values()) - applied):
            problems.append("migration %04d did not apply to a new database" % version)
    summary = "schema %d, %d migrations, %d uoink_core modules, %d dashboard files" % (
        target, len(staged), len(modules), len(refs))
    return problems, summary


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage", required=True, type=Path)
    parser.add_argument("--receipt", required=True, type=Path)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--open-db", action="store_true")
    args = parser.parse_args(argv)
    problems, summary = check(args.stage.resolve(), args.receipt.resolve(),
                              args.source.resolve() if args.source else None, args.open_db)
    for problem in problems:
        print("payload: " + problem, file=sys.stderr)
    if problems:
        return 1
    print("payload: OK, " + summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
