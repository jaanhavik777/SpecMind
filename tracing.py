"""Conservative static call tracing over indexed Python and JS/TS chunks."""

import ast
import posixpath
import re
import textwrap
from collections import defaultdict
from pathlib import PurePosixPath

from parser import JS_SUFFIXES, javascript_language


def python_entry_points(code):
    try:
        tree = ast.parse(textwrap.dedent(code))
    except SyntaxError:
        return []
    entries = []
    for node in tree.body:
        if not isinstance(node, ast.If) or not isinstance(node.test, ast.Compare):
            continue
        check = node.test
        if len(check.ops) != 1 or not isinstance(check.ops[0], ast.Eq):
            continue
        operands = [check.left, *check.comparators]
        if not (any(isinstance(item, ast.Name) and item.id == "__name__" for item in operands)
                and any(isinstance(item, ast.Constant) and item.value == "__main__" for item in operands)):
            continue
        for statement in node.body:
            if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call):
                target = statement.value.func
                if isinstance(target, ast.Name):
                    entries.append((target.id, statement.lineno))
    return entries


def python_facts(code):
    try:
        tree = ast.parse(textwrap.dedent(code))
    except SyntaxError:
        return {}, []
    imports = {}
    calls = []
    shadowed = set()
    pending = [(node, True) for node in reversed(tree.body)]
    while pending:
        node, top_level = pending.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if not top_level:
                shadowed.add(node.name)
                continue
            if not isinstance(node, ast.ClassDef):
                shadowed.update(arg.arg for arg in ast.walk(node.args) if isinstance(arg, ast.arg))
            pending.extend((child, False) for child in reversed(node.body))
            continue
        if isinstance(node, ast.Lambda):
            continue
        pending.extend((child, False) for child in reversed(list(ast.iter_child_nodes(node))))
        if isinstance(node, ast.ImportFrom):
            module = "." * node.level + (node.module or "")
            imports.update((item.asname or item.name, (module, item.name)) for item in node.names)
        elif isinstance(node, ast.Import):
            for item in node.names:
                binding = item.asname or item.name.split(".")[0]
                imports[binding] = (item.name if item.asname else binding, None)
        elif isinstance(node, ast.Call):
            target = node.func
            if isinstance(target, ast.Name):
                calls.append((target.id, None, node.lineno, "call"))
            elif isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name):
                calls.append((target.value.id, target.attr, node.lineno, "call"))
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            shadowed.add(node.id)
    return imports, [call for call in calls if call[0] not in shadowed]


def javascript_facts(code, suffix):
    from tree_sitter import Parser

    dialect = "tsx" if suffix == ".tsx" else "typescript" if suffix in {".ts", ".mts", ".cts"} else "javascript"
    raw = code.encode("utf-8")
    root = Parser(javascript_language(dialect)).parse(raw).root_node
    imports = {}
    calls = []
    pending = [root]
    while pending:
        node = pending.pop()
        pending.extend(reversed(node.named_children))
        if node.type == "import_statement":
            source = node.child_by_field_name("source")
            if source is None:
                continue
            module = source.text.decode("utf-8")[1:-1]
            clause = next((child for child in node.named_children if child.type == "import_clause"), None)
            for child in clause.named_children if clause else ():
                if child.type == "named_imports":
                    for specifier in child.named_children:
                        name = specifier.child_by_field_name("name")
                        alias = specifier.child_by_field_name("alias") or name
                        if name and alias:
                            imports[alias.text.decode("utf-8")] = (module, name.text.decode("utf-8"))
                elif child.type == "namespace_import" and child.named_children:
                    imports[child.named_children[-1].text.decode("utf-8")] = (module, None)
        elif node.type in {"call_expression", "new_expression"}:
            target = node.child_by_field_name("function") or node.child_by_field_name("constructor")
            if target and target.type == "identifier":
                calls.append((target.text.decode("utf-8"), None, node.start_point.row + 1, "call"))
            elif target and target.type == "member_expression":
                receiver = target.child_by_field_name("object")
                member = target.child_by_field_name("property")
                if receiver and receiver.type == "identifier" and member and member.type == "property_identifier":
                    calls.append((receiver.text.decode("utf-8"), member.text.decode("utf-8"),
                                  node.start_point.row + 1, "call"))
        elif node.type == "jsx_attribute" and len(node.named_children) == 2:
            prop, expression = node.named_children
            targets = expression.named_children
            if (re.match(rb"on[A-Z]", prop.text) and expression.type == "jsx_expression"
                    and len(targets) == 1 and targets[0].type == "identifier"):
                calls.append((targets[0].text.decode("utf-8"), None, node.start_point.row + 1, "event handler"))
    return imports, calls


def resolve_module(file, module, paths, python):
    if python:
        if module.startswith("."):
            suffix = module.lstrip(".").replace(".", "/")
            levels = len(module) - len(module.lstrip("."))
            root = posixpath.dirname(file)
            for _ in range(levels - 1):
                root = posixpath.dirname(root)
            target = posixpath.join(root, suffix).rstrip("/")
            return [path for path in paths if path in {target + ".py", target + "/__init__.py"}]
        target = module.replace(".", "/")
        names = (target + ".py", target + "/__init__.py")
        return [path for path in paths if any(path == name or path.endswith("/" + name) for name in names)]
    if not module.startswith("."):
        return []
    target = posixpath.normpath(posixpath.join(posixpath.dirname(file), module))
    return [path for path in paths if path == target or
            PurePosixPath(path).with_suffix("").as_posix() in {target, target + "/index"}]


class CallGraph:
    def __init__(self, chunks):
        self.chunks = chunks
        self.paths = [chunk["file"].replace(chr(92), "/") for chunk in chunks]
        self.symbols = defaultdict(list)
        self.imports = defaultdict(dict)
        self.local_imports = {}
        self.calls = {}
        self.by_file = defaultdict(set)
        for index, (file, chunk) in enumerate(zip(self.paths, chunks)):
            suffix = PurePosixPath(file).suffix.lower()
            if suffix not in JS_SUFFIXES and suffix not in {".py", ".pyi"}:
                continue
            if suffix in JS_SUFFIXES:
                bindings, calls = javascript_facts(chunk["code"], suffix)
            else:
                bindings, calls = python_facts(chunk["code"])
            if chunk["type"] == "text":
                self.imports[file].update(bindings)
            if chunk["type"] != "text":
                self.symbols[file, chunk["name"]].append(index)
            self.by_file[file].add(index)
            self.local_imports[index] = bindings
            self.calls[index] = calls

    def edges(self, index):
        file = self.paths[index]
        chunk = self.chunks[index]
        bindings = self.imports[file] | self.local_imports.get(index, {})
        result = []
        for root, member, offset, kind in sorted(self.calls.get(index, ()), key=lambda call: call[2]):
            if root in bindings:
                module, imported = bindings[root]
                name = member if imported is None else imported if member is None else None
                paths = resolve_module(file, module, self.by_file, PurePosixPath(file).suffix in {".py", ".pyi"})
            else:
                name, paths = (root if member is None else None), [file]
            candidates = [other for path in paths for other in self.symbols.get((path, name), ())]
            if len(candidates) != 1 or candidates[0] == index:
                continue
            target = candidates[0]
            line = chunk["start_line"] + offset - 1
            if line <= chunk["end_line"]:
                result.append((target, line, kind))
        return list(dict.fromkeys(result))
