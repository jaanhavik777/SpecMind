import re
from math import log1p
from collections import Counter, defaultdict
from pathlib import PurePosixPath
from threading import Lock

from database import init_db
from indexer import encode, load_index

STOP_WORDS = set("a an the of in do does did how what where when why which is are this that it to for from with and or can i me".split())
DOC_TERMS = {"readme", "docs", "documentation", "license", "changelog", "markdown"}
TEST_TERMS = {"test", "tests", "testing", "pytest", "fixture", "fixtures", "mock", "mocks"}
TEST_FOLDERS = {"test", "tests", "__tests__", "fixtures", "spec", "specs"}
TEST_FILENAME = re.compile(r"^(?:test_|conftest$)|(?:[._-](?:test|spec)|(?:Test|Tests))$")


def terms(text: str) -> set[str]:
    separated = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    return set(re.findall(r"[^\W_]+", (text + " " + separated).casefold())) - STOP_WORDS


def is_test_file(path: PurePosixPath) -> bool:
    return any(part.casefold() in TEST_FOLDERS for part in path.parts[:-1]) or bool(
        TEST_FILENAME.search(path.stem)
    )


def overlap(left: dict, right: dict) -> float:
    if left["file"] != right["file"]:
        return 0.0
    shared = min(left["end_line"], right["end_line"]) - max(left["start_line"], right["start_line"]) + 1
    shortest = min(left["end_line"] - left["start_line"], right["end_line"] - right["start_line"]) + 1
    return max(0, shared) / shortest


class Retriever:
    def __init__(self):
        init_db()
        self._lock = Lock()
        self._revision = None
        self._index = None
        self._metadata = []
        self._symbols = []

    def _snapshot(self):
        with self._lock:
            snapshot = load_index(self._revision)
            if snapshot is not None:
                self._revision, self._index, self._metadata = snapshot
                self._symbols = [
                    (
                        terms(chunk["name"]),
                        terms(" ".join((
                            chunk["file"], chunk["docstring"] or "",
                            chunk["code"][:24000],
                        ))),
                    )
                    for chunk in self._metadata
                ]
            return self._index, self._metadata, self._symbols

    def count(self) -> int:
        index, _, _ = self._snapshot()
        return index.ntotal if index is not None else 0

    def retrieve(self, query: str, top_k: int = 3, *, trace: bool = False,
                 walkthrough: bool = False, focus: tuple[str, int] | None = None) -> list[dict]:
        index, metadata, symbols = self._snapshot()
        if index is None or not index.ntotal:
            return []

        focused = None
        if focus:
            file, line = focus
            positions = [position for position, chunk in enumerate(metadata)
                         if chunk["file"] == file and chunk["start_line"] <= line <= chunk["end_line"]]
            if not positions:
                raise LookupError("Source line is not indexed.")
            focused = min(positions, key=lambda pos: metadata[pos]["end_line"] - metadata[pos]["start_line"])
        candidates = min(max(top_k * 4, 20), index.ntotal)
        distances, indices = index.search(encode([query]), k=candidates)
        semantic = dict(zip(indices[0], distances[0]))
        query_terms = terms(query)
        architecture = walkthrough and not focus and bool(re.search(
            r"\b(?:whole system|entire system|entry points?|main components|system architecture|how does this system work)\b",
            query.partition("\nEarlier topic:")[0].casefold(),
        ))
        entry = None
        if architecture:
            from tracing import python_entry_points

            for guard_position, chunk in enumerate(metadata):
                if chunk["type"] != "text" or not chunk["file"].endswith(".py") or "__main__" not in chunk["code"]:
                    continue
                for name, line in python_entry_points(chunk["code"]):
                    target = next((pos for pos, candidate in enumerate(metadata)
                                   if candidate["file"] == chunk["file"] and candidate["name"] == name
                                   and candidate["type"] == "function"), None)
                    if target is not None:
                        entry = (target, guard_position, chunk["start_line"] + line - 1)
                        break
                if entry:
                    break
        asks_for_docs = bool(query_terms & DOC_TERMS)
        asks_for_tests = bool(query_terms & TEST_TERMS)
        exact = query.strip().casefold()
        frequencies = Counter(term for _, context in symbols for term in query_terms & context)
        weights = {term: log1p(len(metadata) / (1 + frequencies[term])) for term in query_terms}
        keyword = []
        name_matches = {}
        context_matches = {}
        for position, (name_terms, context_terms) in enumerate(symbols):
            name = metadata[position]["name"].casefold()
            name_matches[position] = name_terms & query_terms
            context_matches[position] = (context_terms & query_terms) - name_matches[position]
            score = 4 * sum(weights[term] for term in name_matches[position])
            score += sum(weights[term] for term in context_matches[position])
            if name == exact:
                score += 12
            if score:
                keyword.append((position, score))
        keyword.sort(key=lambda match: -match[1])

        # Fuse ranks so lexical relevance and vector distances need no shared scale.
        ranked = defaultdict(float)
        for rank, position in enumerate(semantic, start=1):
            ranked[position] += 1 / (60 + rank)
        for rank, (position, _) in enumerate(keyword[:candidates], start=1):
            ranked[position] += 1 / (60 + rank)

        for position in ranked:
            chunk = metadata[position]
            path = PurePosixPath(chunk["file"].replace("\\", "/"))
            if path.suffix.lower() in {".md", ".mdx", ".rst", ".txt"} and not asks_for_docs:
                ranked[position] *= 0.35
            elif not asks_for_tests and is_test_file(path):
                ranked[position] *= 0.35
            elif chunk["type"] in {"function", "class"}:
                ranked[position] *= 1.2

        if focused is not None:
            ranked.setdefault(focused, 0)
        if entry:
            ranked.setdefault(entry[0], 0)
        winners = []
        file_counts = Counter()
        while ranked and len(winners) < top_k:
            position = max(ranked, key=lambda pos: (
                pos == focused,
                bool(entry and pos == entry[0]),
                metadata[pos]["name"].casefold() == exact,
                ranked[pos] / (1 + 0.25 * file_counts[metadata[pos]["file"]]
                               + 1.4 * max((overlap(metadata[pos], metadata[other]) for other in winners), default=0)),
            ))
            winners.append(position)
            file_counts[metadata[position]["file"]] += 1
            del ranked[position]
        edges = []
        architectural_calls = []
        call_paths = {}
        if trace and winners:
            from tracing import CallGraph

            with self._lock:
                graph = getattr(self, "_graph", None)
                if graph is None or graph.chunks is not metadata:
                    graph = self._graph = CallGraph(metadata)
            visited = {winners[0]}
            pending = [(winners[0], 0)]
            targets = []
            edge_limit = 40 if architecture else 12 if walkthrough else 6
            max_depth = 4 if architecture else 3 if walkthrough else 2
            while pending and len(edges) < edge_limit:
                caller, depth = pending.pop(0)
                for callee, line, kind in graph.edges(caller):
                    if callee in visited:
                        continue
                    visited.add(callee)
                    if entry:
                        call_paths[callee] = [*call_paths.get(caller, []), (caller, callee, line)]
                    targets.append(callee)
                    edges.append({"caller": metadata[caller]["name"], "file": metadata[caller]["file"],
                                  "line": line, "callee": metadata[callee]["name"], "kind": kind,
                                  "target_file": metadata[callee]["file"],
                                  "target_line": metadata[callee]["start_line"]})
                    if entry and metadata[caller]["file"] != metadata[callee]["file"] and kind == "call":
                        architectural_calls.append((caller, callee, line))
                    if depth + 1 < max_depth:
                        pending.append((callee, depth + 1))
                    if len(edges) == edge_limit:
                        break
            if targets and top_k > 1:
                cross_file = [pos for pos in targets if metadata[pos]["file"] != metadata[winners[0]]["file"]]
                if entry:
                    leaders = sorted(targets, key=lambda pos: (
                        -sum(metadata[other]["file"] != metadata[pos]["file"] for other, _, _ in graph.edges(pos)),
                        -len(graph.edges(pos)),
                    ))
                    remaining = [pos for pos in cross_file if pos not in leaders[:2]]
                    suggested = [entry[1], *dict.fromkeys(leaders[:2] + remaining + leaders)][:top_k - 1]
                elif walkthrough:
                    suggested = targets[:max(1, top_k - 2)]
                elif query_terms & {"flow", "trace", "walkthrough", "steps"}:
                    suggested = targets[:min(2, top_k - 1)]
                else:
                    suggested = (cross_file or targets)[:1]
                winners = ([winners[0], *suggested] + [pos for pos in winners[1:] if pos not in suggested])[:top_k]
        if entry and top_k > 1:
            winners = [winners[0], entry[1], *(pos for pos in winners[1:] if pos != entry[1])][:top_k]
        results = [
            {
                **metadata[position],
                "score": float(semantic[position]) if position in semantic else None,
                "matched_name": sorted(name_matches[position]),
                "matched_context": sorted(context_matches[position]),
                **({"focus_line": focus[1]} if focused == position else {}),
                **({"entry_call": metadata[entry[0]]["name"], "focus_line": entry[2]}
                   if entry and position == entry[1] else {}),
                **({"trace": edges} if position == winners[0] and edges else {}),
            }
            for position in winners
        ]
        if not entry or top_k < 4:
            return results

        # Preserve real call-site lines as discrete evidence rather than relying on
        # a single excerpt from a long entry-point function.
        chosen = sorted(architectural_calls,
                        key=lambda item: -(metadata[item[1]]["end_line"] - metadata[item[1]]["start_line"]))
        selected = []
        for _, callee, _ in chosen:
            path = call_paths[callee]
            additions = [step for step in path if step not in selected]
            if len(selected) + len(additions) <= top_k - 2:
                selected.extend(additions)
        selected.sort(key=lambda item: tuple(line for _, _, line in call_paths[item[1]]))
        calls = []
        for caller, callee, line in selected:
            source = metadata[caller]
            rows = source["code"].splitlines()
            offset = line - source["start_line"]
            start, stop = max(0, offset - 1), min(len(rows), offset + 4)
            if not start <= offset < stop:
                continue
            calls.append({
                **source, "code": "\n".join(rows[start:stop]),
                "start_line": source["start_line"] + start, "end_line": source["start_line"] + stop - 1,
                "focus_line": line, "confirmed_call": metadata[callee]["name"],
            })
        return [*results[:2], *calls, *results[2:]][:top_k]
