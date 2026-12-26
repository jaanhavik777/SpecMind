const field = (id) => document.getElementById(id);
let revision;
let rebuildRequested = false;
let buildRunning = false;
let queryRunning = false;
let refreshSequence = 0;
let monitorTimer;
let submissionError = "";
let accessToken = "";
let priorQuestions = [];
let pendingFocus = null;
let overviewPage = 1;
let overviewSearch = "";
let overviewSequence = 0;

async function api(path, payload) {
  if (window.location.protocol !== "https:" &&
      !(window.location.protocol === "http:" && ["localhost", "127.0.0.1", "[::1]"].includes(window.location.hostname))) {
    throw new Error("Open SpecMind over HTTPS before entering an access token.");
  }
  const headers = { "Authorization": `Bearer ${accessToken}` };
  if (payload !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetch(path, {
    cache: "no-store", redirect: "error", headers,
    ...(payload === undefined ? {} : { method: "POST", body: JSON.stringify(payload) }),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw Object.assign(
      new Error(typeof data.detail === "string" ? data.detail : `Request failed (${response.status}).`),
      { status: response.status },
    );
  }
  return data;
}

field("access-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.submitter ?? field("access-form").querySelector("button");
  if (button.disabled) return;
  button.disabled = true;
  const input = field("access-token");
  accessToken = input.value.trim();
  input.value = "";
  try {
    const { role, github_indexing = true, local_indexing = true } = await api("/access");
    field("github-source").disabled = !github_indexing;
    field("local-source").disabled = !local_indexing;
    field("source-kind").value = github_indexing ? "github" : "local";
    field("index-form").hidden = role !== "admin" || (!github_indexing && !local_indexing);
    updateIndexSource();
    field("access-panel").hidden = true;
    field("private-workspace").hidden = false;
    showStatus("access-status", "");
    await monitorIndex();
  } catch (error) {
    accessToken = "";
    showStatus("access-status", error.message, true);
    input.focus();
  } finally {
    button.disabled = false;
  }
});

field("lock-workspace").addEventListener("click", () => {
  accessToken = "";
  window.location.reload();
});

function showStatus(id, message, error = false) {
  const status = field(id);
  status.hidden = !message;
  if (status.textContent !== message) status.textContent = message;
  status.classList.toggle("error", error);
}

function clearResults() {
  ++overviewSequence;
  field("answer-panel").hidden = true;
  field("source-panel").hidden = true;
  field("trace-panel").hidden = true;
  field("coverage-panel").hidden = true;
  field("overview-panel").hidden = true;
}

function updateContext() {
  const mode = field("mode").value;
  field("follow-up").hidden = !priorQuestions.length || !["query", "walkthrough"].includes(mode);
  field("previous-question").textContent = priorQuestions.length
    ? `Previous question: ${priorQuestions.at(-1).question}` : "";
}

function updateButtons() {
  field("index-button").disabled = rebuildRequested || buildRunning;
  field("query-button").disabled = rebuildRequested || buildRunning || queryRunning;
  field("new-question").disabled = queryRunning;
}

async function refreshIndex() {
  const requested = ++refreshSequence;
  try {
    const [status, stats, health] = await Promise.all([
      api("/index/status"), api("/stats"), api("/health"),
    ]);
    if (requested !== refreshSequence) return buildRunning;
    const active = status.active_index;
    const nextRevision = active?.revision ?? null;
    if (revision !== undefined && revision !== nextRevision) {
      submissionError = "";
      priorQuestions = [];
      pendingFocus = null;
      updateContext();
      clearResults();
      showStatus("query-status", "Active repository changed. Run your search again.");
    }
    revision = nextRevision;
    field("active-repository").textContent = active?.source
      ?? (active ? `Existing index (includes ${active.sample_file})` : "No repository indexed");
    field("index-commit").hidden = !active?.commit_sha;
    field("index-commit").textContent = active?.commit_sha ? `Indexed commit ${active.commit_sha.slice(0, 12)}` : "";
    field("index-commit").title = active?.commit_sha ?? "";
    field("after-commit").placeholder = active?.commit_sha ?? "Full commit SHA";
    const message = status.running ? `Building index for ${status.last_path}…`
      : submissionError || (status.error ? `Rebuild failed: ${status.error}${active ? " The previous index is still active." : ""}`
      : active?.reused != null ? `Last build reused ${active.reused} chunk vectors and encoded ${active.embedded} unique inputs.`
      : status.chunks_indexed && active ? `Last rebuild finished with ${status.chunks_indexed} chunks.`
      : stats.total_chunks && !health.chunks_indexed ? "Rebuild the index to enable semantic search." : "");
    showStatus("index-status", message, !status.running && Boolean(submissionError || status.error || health.status === "degraded"));
    buildRunning = status.running;
    updateButtons();
    field("index-button").textContent = stats.total_chunks ? "Rebuild index" : "Build index";
    field("total_chunks").textContent = stats.total_chunks.toLocaleString();
    field("unique_files").textContent = stats.unique_files.toLocaleString();
    field("symbol_chunks").textContent = (stats.functions + stats.classes).toLocaleString();
    field("text_chunks").textContent = (stats.text_chunks ?? 0).toLocaleString();
    return status.running;
  } catch (error) {
    if (requested === refreshSequence) {
      showStatus("index-status", "Could not check index status.", true);
    }
    return buildRunning;
  }
}

async function monitorIndex() {
  window.clearTimeout(monitorTimer);
  const running = await refreshIndex();
  window.clearTimeout(monitorTimer);
  monitorTimer = window.setTimeout(monitorIndex, running ? 1500 : 5000);
}

function updateIndexSource() {
  const local = field("source-kind").value === "local";
  field("path-label").textContent = local ? "Directory path" : "GitHub repository URL";
  field("path").placeholder = local ? "path/to/project" : "https://github.com/owner/repo";
  field("path-help").textContent = local
    ? "Use a folder on the machine running SpecMind. For a private repo, use a local checkout."
    : "Use the public repository URL without credentials.";
}

field("source-kind").addEventListener("change", updateIndexSource);
field("index-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (rebuildRequested || buildRunning) return;
  const path = field("path").value.trim();
  if (!path) {
    submissionError = "Enter a repository path or public GitHub URL.";
    showStatus("index-status", submissionError, true);
    return;
  }
  const local = field("source-kind").value === "local";
  if (local === path.includes("://")) {
    submissionError = local ? "Enter a directory path on the server." : "Enter a public GitHub repository URL.";
    showStatus("index-status", submissionError, true);
    return;
  }
  rebuildRequested = true;
  submissionError = "";
  ++refreshSequence;
  window.clearTimeout(monitorTimer);
  updateButtons();
  showStatus("index-status", `Requesting a rebuild for ${path}…`);
  try {
    await api("/index", { path });
    buildRunning = true;
    await monitorIndex();
  } catch (error) {
    if (error.status === 409) {
      await monitorIndex();
    } else {
      submissionError = error.message;
      showStatus("index-status", submissionError, true);
      monitorTimer = window.setTimeout(monitorIndex, 5000);
    }
  } finally {
    rebuildRequested = false;
    updateButtons();
  }
});

const modes = {
  compare: ["Question", "How did error handling change?", "Compare logic"],
  walkthrough: ["Question", "How does a request go from input to response?", "Explain the logic"],
  query: ["Question", "How does indexing work?", "Ask SpecMind"],
  retrieve: ["Search query", "Where are routes configured?", "Find code"],
  symbols: ["Name or text", "router.get", "Search"],
};

function updateMode() {
  const mode = field("mode").value;
  const [label, placeholder, action] = modes[mode];
  field("question-label").textContent = label;
  field("question").placeholder = placeholder;
  field("question").maxLength = mode === "symbols" ? 200 : 2000;
  field("query-button").textContent = action;
  field("source-control").hidden = ["symbols", "walkthrough", "compare"].includes(mode);
  field("commit-fields").hidden = mode !== "compare";
  field("before-commit").required = field("after-commit").required = mode === "compare";
  updateContext();
}

function sourceLink(source, start, end = start) {
  const link = document.createElement("a");
  link.className = "citation source-note";
  if (source.source_url?.startsWith("https://github.com/")) {
    link.href = `${source.source_url}#L${start}${end !== start ? `-L${end}` : ""}`;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = "Open on GitHub";
  } else if (source.editor_path) {
    const path = source.editor_path.replaceAll("\\", "/").split("/").map(encodeURIComponent).join("/");
    link.href = `vscode://file/${path.replace(/^([A-Za-z])%3A/i, "$1:")}:${start}`;
    link.textContent = "Open in VS Code";
  } else {
    return null;
  }
  return link;
}

function displayTrace(trace = []) {
  const list = field("trace");
  list.replaceChildren(...trace.map((edge) => {
    const item = document.createElement("li");
    item.textContent = `${edge.caller} (${edge.file}:${edge.line}) → ${edge.callee} (${edge.target_file}:${edge.target_line})${edge.kind === "event handler" ? " · event handler" : ""}`;
    return item;
  }));
  field("trace-panel").hidden = !trace.length;
}

function displaySources(references, evidence = []) {
  field("sources").replaceChildren(...references.map((source, position) => {
    const details = document.createElement("details");
    details.id = `source-${position + 1}`;
    details.open = position === 0 || (position === 1 && Boolean(source.version));
    const summary = document.createElement("summary");
    summary.textContent = `[${position + 1}] ${source.version ? source.version + " · " : ""}${source.function}`;
    const location = document.createElement("small");
    location.textContent = `${source.file} · lines ${source.line}–${source.end_line}${source.commit_sha ? " · " + source.commit_sha.slice(0, 12) : ""}`;
    summary.append(location);
    details.append(summary);
    const original = sourceLink(source, source.line, source.end_line);
    if (original) details.append(original);
    const matches = [...new Set([...(source.matched_name ?? []), ...(source.matched_context ?? [])])];
    if (matches.length) {
      const reason = document.createElement("small");
      reason.className = "source-note";
      reason.textContent = `Matched query terms: ${matches.slice(0, 8).join(", ")}`;
      details.append(reason);
    }
    for (const item of evidence.filter((entry) => entry.source === position + 1)) {
      const label = document.createElement("small");
      label.id = `evidence-${item.source}-${item.line}`;
      label.tabIndex = -1;
      label.textContent = item.line === item.end_line
        ? `Cited code · line ${item.line}` : `Cited code · lines ${item.line}–${item.end_line}`;
      const quote = document.createElement("pre");
      quote.className = "evidence";
      quote.textContent = item.text;
      details.append(label, quote);
      if (revision && !source.version) {
        const explain = document.createElement("button");
        explain.type = "button";
        explain.textContent = "Explain this line";
        explain.addEventListener("click", () => {
          if (field("query-button").disabled) return;
          pendingFocus = {file: source.file, line: item.line};
          field("mode").value = "walkthrough";
          updateMode();
          field("question").value = "When does this line run, what does it do, and what happens next?";
          field("query-form").requestSubmit();
        });
        details.append(explain);
      }
      const originalEvidence = sourceLink(source, item.line, item.end_line);
      if (originalEvidence) details.append(originalEvidence);
    }
    const pre = document.createElement("pre");
    pre.tabIndex = 0;
    if (source.excerpt_start_line !== undefined &&
        (source.excerpt_start_line !== source.line || source.excerpt_end_line !== source.end_line)) {
      const range = document.createElement("small");
      range.className = "source-note";
      range.textContent = `Excerpt · lines ${source.excerpt_start_line}–${source.excerpt_end_line}`;
      details.append(range);
    }
    const code = document.createElement("code");
    code.textContent = source.excerpt;
    pre.append(code);
    details.append(pre);
    return details;
  }));
  field("sources-heading").textContent = `Sources (${references.length})`;
  field("source-panel").hidden = !references.length;
}

function displayCoverage(coverage, comparison) {
  if (!coverage && !comparison) return;
  let summary = coverage
    ? `${coverage.cited_sources} of ${coverage.retrieved_sources} excerpts cited.` : "";
  if (comparison) {
    summary += ` ${comparison.changed_files} changed files. ${comparison.reviewed_windows} of ${comparison.available_windows} inspected change regions sent to the model.`;
    if (coverage?.cited_versions.length) summary += ` Versions cited: ${coverage.cited_versions.join(", ")}.`;
  }
  const gaps = [...(coverage?.gaps ?? [])];
  if (comparison?.unread_files) gaps.push(`${comparison.unread_files} changed files were outside the file or format limits.`);
  if (comparison && coverage?.cited_versions.length === 1) gaps.push("The explanation cites only one version. Check both excerpts for a direct comparison.");
  if (comparison && coverage?.cited_versions.length === 2 && !coverage.paired_statements) {
    gaps.push("Both versions were cited separately. No individual claim cites both versions.");
  }
  if (!gaps.length) gaps.push("No specific gaps were reported. The answer covers only the cited excerpts.");
  field("coverage-summary").textContent = summary.trim();
  const parts = coverage?.parts ?? [];
  const answered = parts.filter((part) => part.answered).map((part) => `Cited answer: ${part.question}`);
  field("coverage-gaps").replaceChildren(...[...answered, ...gaps].map((gap) => {
    const item = document.createElement("li");
    item.textContent = gap;
    return item;
  }));
  field("coverage-panel").hidden = false;
}

function prepareWalkthrough(question) {
  field("mode").value = "walkthrough";
  field("use-context").checked = false;
  updateMode();
  field("question").value = question.slice(0, 2000);
  field("question").focus();
}

field("explain-system").addEventListener("click", () => {
  prepareWalkthrough("How does this system work? Explain its entry points, main components, and how data moves between them.");
});

async function loadOverview(page = 1, search = "") {
  const requestedRevision = revision;
  const sequence = ++overviewSequence;
  try {
    const map = await api(`/overview?page=${page}&search=${encodeURIComponent(search)}`);
    if (requestedRevision !== revision || sequence !== overviewSequence) return;
    overviewPage = map.page;
    overviewSearch = search;
    field("overview-count").textContent = `${map.file_count} indexed files. Showing up to 30 directories.`;
    field("overview-page").textContent = `Page ${map.page} · ${map.matched_files} matching files`;
    field("overview-previous").disabled = map.page <= 1;
    field("overview-next").disabled = map.page * 30 >= map.matched_files;
    field("overview-directories").replaceChildren(...map.directories.map(({path, files}) => {
      const item = document.createElement("li");
      item.textContent = `${path} · ${files} files`;
      return item;
    }));
    field("overview-files").replaceChildren(...map.files.map(({label, symbols}) => {
      const item = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = `Explain ${label}`;
      button.addEventListener("click", () => {
        prepareWalkthrough(`What role does ${label} play in this system, and how does it connect to other files?`);
      });
      item.append(button, ` · ${symbols} symbol chunks`);
      return item;
    }));
    field("overview-panel").hidden = false;
  } catch (error) {
    if (sequence === overviewSequence) showStatus("query-status", error.message, true);
  }
}

field("open-overview").addEventListener("click", () => {
  field("overview-search").value = "";
  loadOverview();
});
field("overview-filter").addEventListener("submit", (event) => {
  event.preventDefault();
  loadOverview(1, field("overview-search").value.trim());
});
field("overview-previous").addEventListener("click", () => loadOverview(overviewPage - 1, overviewSearch));
field("overview-next").addEventListener("click", () => loadOverview(overviewPage + 1, overviewSearch));

function displayAnswer(answer, statements = [], walkthrough = false) {
  const container = field("answer");
  container.replaceChildren();
  if (statements.length) {
    const steps = walkthrough && statements.length > 1 ? document.createElement("ol") : null;
    for (const [index, statement] of statements.entries()) {
      const parent = steps && index > 0 ? steps : container;
      const paragraph = document.createElement(parent === steps ? "li" : "p");
      paragraph.append(statement.text);
      for (const item of statement.citations) {
        const link = document.createElement("a");
        const label = field(`evidence-${item.source}-${item.line}`);
        const source = field(`source-${item.source}`);
        if (!label || !source) continue;
        link.className = "citation";
        link.textContent = `[${item.source}:${item.line}]`;
        link.href = `#${label.id}`;
        link.addEventListener("click", () => {
          source.open = true;
          label.focus();
        });
        paragraph.append(" ", link);
      }
      parent.append(paragraph);
    }
    if (steps) container.append(steps);
    return;
  }
  for (const part of answer.split(/(\[\d+\])/g)) {
    const citation = /^\[(\d+)\]$/.exec(part);
    const source = citation && field(`source-${citation[1]}`);
    if (!source) {
      container.append(part);
      continue;
    }
    const link = document.createElement("a");
    link.className = "citation";
    link.textContent = part;
    link.href = `#${source.id}`;
    link.addEventListener("click", () => {
      source.open = true;
      source.querySelector("summary").focus();
    });
    container.append(link);
  }
}

field("mode").addEventListener("change", updateMode);
field("new-question").addEventListener("click", () => {
  priorQuestions = [];
  pendingFocus = null;
  field("use-context").checked = true;
  field("question").value = "";
  updateContext();
  clearResults();
  field("question").focus();
});
field("query-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (field("query-button").disabled) return;
  const question = field("question").value.trim();
  if (!question) {
    showStatus("query-status", "Enter a question or search term.", true);
    return;
  }
  const mode = field("mode").value;
  const queryRevision = revision;
  const comparing = mode === "compare";
  const generating = mode === "query" || mode === "walkthrough";
  const before = field("before-commit").value.trim().toLowerCase();
  const after = field("after-commit").value.trim().toLowerCase();
  if (comparing && (!queryRevision || ![before, after].every((sha) => /^[0-9a-f]{40}$/.test(sha)))) {
    showStatus("query-status", "Index a repository and enter two full commit SHAs.", true);
    return;
  }
  const focus = pendingFocus;
  pendingFocus = null;
  const continueThread = generating && queryRevision && field("use-context").checked;
  queryRunning = true;
  updateButtons();
  field("mode").disabled = true;
  clearResults();
  showStatus("query-status", generating ? "Finding sources and generating an explanation…" : "Searching…");
  try {
    if (mode === "symbols") {
      const { chunks } = await api(`/chunks/search?name=${encodeURIComponent(question)}&limit=50`);
      if (queryRevision !== undefined && queryRevision !== revision) return;
      displaySources(chunks.map((chunk) => ({
        function: chunk.name, file: chunk.file, line: chunk.start_line,
        end_line: chunk.end_line, excerpt: chunk.code,
      })));
      showStatus("query-status", chunks.length === 50 ? "Showing the first 50 matches."
        : chunks.length ? "" : "No matches found.");
    } else {
      const result = await api(comparing ? "/compare" : generating ? "/query" : "/retrieve", comparing ? {
        before, after, question, revision: queryRevision,
      } : {
        question, top_k: mode === "walkthrough" ? 8 : Number(field("top-k").value),
        walkthrough: mode === "walkthrough",
        ...(generating && queryRevision ? { revision: queryRevision } : {}),
        ...(continueThread ? { prior_questions: priorQuestions.map(({question, symbols}) =>
          (symbols ? `${question} (previously cited: ${symbols})` : question).slice(0, 500)) } : {}),
        ...(generating && focus ? { focus } : {}),
      });
      if (queryRevision !== undefined && queryRevision !== revision) return;
      displaySources(result.references, result.evidence);
      displayTrace(result.trace);
      if (generating || comparing) {
        displayCoverage(result.coverage, result.comparison);
        field("answer-heading").textContent = comparing ? "Logic changes" : result.walkthrough ? "Logic walkthrough" : "Answer";
        field("answer-scope").hidden = !result.walkthrough;
        displayAnswer(result.answer, result.statements, result.walkthrough);
        field("answer-panel").hidden = false;
        if (generating && queryRevision && result.statements?.length) {
          const topic = focus ? `Explain the logic at ${focus.file}:${focus.line}` : question;
          const cited = [...new Set(result.evidence.map(({source}) => source))].slice(0, 3);
          const symbols = cited.map((source) => {
            const ref = result.references[source - 1];
            return `${ref.function} (${ref.file})`;
          }).join(", ");
          priorQuestions = [...(continueThread ? priorQuestions : []), {question: topic.slice(0, 320), symbols}].slice(-3);
          updateContext();
        }
      }
      showStatus("query-status", "");
    }
  } catch (error) {
    if (queryRevision === undefined || queryRevision === revision) showStatus("query-status", error.message, true);
  } finally {
    queryRunning = false;
    updateButtons();
    field("mode").disabled = false;
  }
});

updateMode();
