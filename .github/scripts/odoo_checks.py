#!/usr/bin/env python3
"""
Incipient Odoo standards checker.

Covers the checklist items that off the shelf linters do not catch well:
  1. ORM calls (search, browse, read, search_read) inside a loop, the N plus 1 shape
  2. Deprecated attrs and states attributes on XML views (removed v17 and later)
  3. tree tags in XML that should be list in v19
  4. sudo calls that need a justification comment
  5. Global JavaScript monkey patching of core objects

Findings are printed as GitHub Actions annotations so they show inline on the PR.
A short summary is written to the job summary. Exit code stays 0 so the pilot
does not block merges. Flip STRICT to True later to make it blocking.
"""

import ast
import os
import re
import sys

STRICT = False  # set True to fail the check when findings exist

findings = []  # (level, file, line, message)


def annotate(level, path, line, msg):
    findings.append((level, path, line, msg))
    gh_level = "error" if level == "error" else "warning"
    print(f"::{gh_level} file={path},line={line}::{msg}")


# ---------------------------------------------------------------- Python (AST)
ORM_CALLS = {"search", "browse", "read", "search_read", "search_count"}


class LoopVisitor(ast.NodeVisitor):
    def __init__(self, path):
        self.path = path
        self.loop_depth = 0

    def visit_For(self, node):
        self.loop_depth += 1
        self.generic_visit(node)
        self.loop_depth -= 1

    def visit_While(self, node):
        self.loop_depth += 1
        self.generic_visit(node)
        self.loop_depth -= 1

    def visit_Call(self, node):
        if self.loop_depth > 0 and isinstance(node.func, ast.Attribute):
            if node.func.attr in ORM_CALLS:
                annotate(
                    "warning", self.path, node.lineno,
                    f"ORM call .{node.func.attr}() inside a loop, possible N plus 1. "
                    f"Move it out of the loop or batch with read_group or search_read.",
                )
        self.generic_visit(node)


def check_python(path, text):
    # AST based loop check
    try:
        tree = ast.parse(text)
        LoopVisitor(path).visit(tree)
    except SyntaxError:
        pass

    for i, line in enumerate(text.splitlines(), start=1):
        # sudo without a justification comment on the same line
        if ".sudo(" in line and "#" not in line:
            annotate(
                "warning", path, i,
                "sudo() call without a justification comment. Add a short comment "
                "explaining why elevated access is safe here.",
            )
        # raw cr.execute with f-string or percent formatting
        if re.search(r"\.execute\(\s*(f['\"]|['\"].*%)", line):
            annotate(
                "error", path, i,
                "Raw SQL built with string formatting in cr.execute, SQL injection risk. "
                "Use query parameters instead.",
            )


# ------------------------------------------------------------------- XML views
def check_xml(path, text):
    for i, line in enumerate(text.splitlines(), start=1):
        if re.search(r"\battrs\s*=", line):
            annotate("warning", path, i,
                     "attrs attribute is removed in Odoo 17 and later. "
                     "Use direct attributes with domain expressions.")
        if re.search(r"\bstates\s*=", line):
            annotate("warning", path, i,
                     "states attribute is removed in Odoo 17 and later. "
                     "Use invisible with a domain on state instead.")
        if re.search(r"<tree\b", line):
            annotate("warning", path, i,
                     "tree tag is renamed to list in Odoo 19 views.")


# -------------------------------------------------------------------- JS checks
JS_GLOBAL_PATCH = re.compile(r"\.prototype\.\w+\s*=|window\.\w+\s*=\s*function")


def check_js(path, text):
    for i, line in enumerate(text.splitlines(), start=1):
        if JS_GLOBAL_PATCH.search(line):
            annotate("warning", path, i,
                     "Possible global JavaScript monkey patch. Use the supported "
                     "patch helper and component extension pattern instead.")


# ------------------------------------------------------------------------- main
def main(paths):
    for path in paths:
        if not os.path.isfile(path):
            continue
        try:
            text = open(path, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        if path.endswith(".py"):
            check_python(path, text)
        elif path.endswith(".xml"):
            check_xml(path, text)
        elif path.endswith(".js"):
            check_js(path, text)

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    lines = ["## Incipient Odoo standards, custom checks", ""]
    if not findings:
        lines.append("No custom-check findings on the changed files.")
    else:
        lines.append(f"Found {len(findings)} item(s) on changed files.")
        lines.append("")
        lines.append("| Level | File | Line | Finding |")
        lines.append("| -- | -- | -- | -- |")
        for level, path, line, msg in findings:
            lines.append(f"| {level} | {path} | {line} | {msg} |")
    out = "\n".join(lines) + "\n"
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(out)
    else:
        print(out)

    errors = [f for f in findings if f[0] == "error"]
    if STRICT and errors:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
