// Implementation tab: stack, run, code browser and reports (spec 44 section 8.1).

import { append, badge, clear, empty, fmtTime, h, table } from "../dom.js";
import { serverText } from "../api.js";
import { N_, t } from "../i18n.js";

const LEVELS = ["UT", "IT", "ST"];
const RESULTS = ["passed", "failed", "error", "skipped", "manual", "not_run"];
const SLICE_BADGE = { done: "done", escalated: "escalated", pending: "not_started" };

// ---- pure helpers (tested without a DOM) ----

// The files grouped by their folder, folders and files sorted.
export function groupByFolder(files) {
  const groups = new Map();
  for (const file of files) {
    const cut = file.path.lastIndexOf("/");
    const folder = cut < 0 ? "." : file.path.slice(0, cut);
    if (!groups.has(folder)) groups.set(folder, []);
    groups.get(folder).push({ ...file, name: file.path.slice(cut + 1) });
  }
  return [...groups.keys()].sort().map((folder) => ({ folder, files: groups.get(folder).sort((a, b) => a.name.localeCompare(b.name)) }));
}

export function formatSize(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

// One row per level: the level and the count of each result.
export function levelRows(totals) {
  return LEVELS.filter((level) => totals?.[level]).map((level) => [level, ...RESULTS.map((result) => totals[level][result] ?? 0)]);
}

// Coverage per layer and per context against the stack's minimum.
export function coverageRows(report) {
  const min = report.coverage_min ?? 0;
  const rows = (kind, values) => Object.entries(values ?? {}).sort(([a], [b]) => a.localeCompare(b)).map(([name, value]) => ({ kind, name, value, ok: value >= min }));
  return [...rows("layer", report.coverage_layers), ...rows("context", report.coverage_contexts)];
}

// The latest run that can be resumed, if any.
export function resumableRun(runs) {
  return runs.find((run) => run.resumable) ?? null;
}

export function isActive(job) {
  return Boolean(job) && ["queued", "running"].includes(job.status);
}

// The stack to save before a run: what the user picked, else the saved choice, else none.
export function chosenStack(state, picked) {
  if (picked?.profile) return { profile: picked.profile, options: { ...(picked.options ?? {}) } };
  return state.choice ?? null;
}

export function optionsOf(profile, saved) {
  return Object.entries(profile.options ?? {}).map(([key, option]) => ({ key, label: option.label, values: option.values, value: saved?.options?.[key] ?? option.values[0] }));
}

// Spec 45 section 4: the reason a run stopped, shown with what a person can do.
export const STOP_REASONS = {
  budget: N_("Token budget"),
  unreachable: N_("Sandbox or model unreachable"),
  credential: N_("Missing key or credential"),
  safety_limit: N_("Safety limit"),
  no_progress: N_("No progress"),
  requested: N_("Stopped on request"),
};

export function stopLine(result) {
  if (!result?.stop_reason) return null;
  return { reason: t(STOP_REASONS[result.stop_reason] ?? result.stop_reason), advice: result.advice ? serverText(result.advice) : "" };
}

// ---- views ----

function jobPanel(job) {
  if (!job) return null;
  return h(
    "section",
    { class: "panel", "aria-labelledby": "code-job-title" },
    h("div", { class: "vcard-head" }, h("h2", { id: "code-job-title" }, t("Job · {what}", { what: t("Implementation") })), badge(job.status)),
    h("p", { class: "muted" }, job.finished ? t("Started {start}, finished {end}", { start: fmtTime(job.started), end: fmtTime(job.finished) }) : t("Started {start}", { start: fmtTime(job.started) })),
    job.error ? h("p", { class: "error", role: "alert" }, job.error) : null,
    job.result?.escalations?.length ? h("div", {}, h("h3", {}, t("Escalated because")), h("ul", {}, job.result.escalations.map((e) => h("li", {}, e)))) : null,
    stopPanel(stopLine(job.result), job.result?.known_gap),
    h("pre", { class: "log", tabindex: "0", "aria-label": t("Job log") }, job.log.length ? job.log.join("\n") : t("Waiting for the first message…")),
  );
}

function stopPanel(stop, gap) {
  if (!stop) return null;
  return h("div", { class: "notice", role: "status" },
    h("p", {}, h("strong", {}, t("Stop reason: {reason}", { reason: stop.reason }))),
    gap ? h("p", {}, t("Known gap: {gap}", { gap })) : null,
    stop.advice ? h("p", { class: "muted" }, t("What you can do: {advice}", { advice: stop.advice })) : null);
}

// Spec 45 section 2.2: the Decision Records MasterBA made itself, reviewed after the run.
function decisionsPanel(pid, decisions) {
  if (!decisions.length) return null;
  const rows = decisions.map((d) => [
    h("a", { href: `#/p/${pid}/drs/${d.dr_id}` }, h("code", {}, d.dr_id)),
    badge(d.status), d.decision ?? d.description, d.rationale ?? "", d.source ?? "",
  ]);
  return h("section", { class: "panel", "aria-labelledby": "decisions-title" },
    h("h2", { id: "decisions-title" }, t("Decisions made by MasterBA")),
    h("p", { class: "muted" }, t("MasterBA settled these design gaps itself during a run; review them and change them with a new record if needed.")),
    table([t("Record"), t("Status"), t("Decision"), t("Rationale"), t("Raised by run")], rows, t("Decisions made by MasterBA")));
}

function stackPanel(state, picked, canAct, redraw) {
  const locked = state.locked;
  const cards = state.profiles.map((profile) => {
    const selected = (picked.profile ?? state.choice?.profile) === profile.id;
    const options = optionsOf(profile, state.choice?.profile === profile.id ? state.choice : picked.profile === profile.id ? picked : null);
    const radio = h("input", { type: "radio", name: "stack", id: `stack-${profile.id}`, checked: selected, disabled: !canAct || locked, onChange: () => { picked.profile = profile.id; picked.options = {}; redraw(); } });
    const selects = options.map((option) =>
      h("label", { class: "field" }, h("span", {}, option.label),
        h("select", { disabled: !canAct || locked || !selected, onChange: (event) => { picked.options = { ...picked.options, [option.key]: event.target.value }; } },
          option.values.map((value) => h("option", { value, selected: value === option.value }, value)))),
    );
    return h("div", { class: `vcard${selected ? " selected" : ""}` },
      h("label", { for: `stack-${profile.id}`, class: "vcard-head" }, radio, h("h3", {}, profile.title)),
      h("p", { class: "muted" }, profile.description),
      h("p", {}, profile.languages.map((language) => h("code", { class: "chip" }, language))),
      selects);
  });
  return h("section", { class: "panel", "aria-labelledby": "stack-title" },
    h("h2", { id: "stack-title" }, t("Technology stack")),
    locked ? h("p", { class: "muted" }, t("The stack is fixed once the project has code.")) : h("p", { class: "muted" }, t("Pick a stack; MasterBA chooses the model for each role.")),
    h("div", { class: "card-grid" }, cards));
}

// Propagated Decision Records that change what the code was built from (spec 44 section 10.1).
export function changeLine(change) {
  const slices = change.affected.length ? change.affected.join(", ") : "-";
  return change.uncovered.length ? `${slices} (${change.uncovered.join(", ")})` : slices;
}

function changesPanel(changes, canAct, busy, apply) {
  if (!changes.length) return null;
  const rows = changes.map((c) => [
    h("code", {}, c.dr_id), c.description, changeLine(c),
    c.uncovered.length ? t("Needs a new run: the architect does not re-plan yet.") : h("button", { type: "button", disabled: !canAct || busy, onClick: () => apply(c.dr_id) }, t("Apply to the code")),
  ]);
  return h("section", { class: "panel", "aria-labelledby": "changes-title" },
    h("h2", { id: "changes-title" }, t("Decision records waiting for the code")),
    h("p", { class: "muted" }, t("Only the slices a record affects are run again.")),
    table([t("Record"), t("Change"), t("Affected slices"), ""], rows, t("Decision records waiting for the code")));
}

function sliceTable(run) {
  if (!run?.slices?.length) return empty(t("No slices yet. The architect plans them at the start of a run."));
  const rows = run.slices.map((s) => [
    h("code", {}, s.id), s.title, badge(SLICE_BADGE[s.state] ?? "not_started"),
    `${s.red_attempts} / ${s.green_attempts}`, s.review_rounds, s.questions, s.gate_failures,
    s.upgraded.length ? s.upgraded.join(", ") : "",
  ]);
  return table([t("Slice"), t("Title"), t("State"), t("Red / green tries"), t("Review rounds"), t("Questions"), t("Gate failures"), t("Moved to the strong model")], rows, t("Slices of the run"));
}

function codeBrowser({ pid, api, files, runs, toast, pidPath }) {
  const viewer = h("div", { class: "code-view", "aria-live": "polite" }, empty(t("Choose a file.")));
  const list = h("div", { class: "code-tree" });
  async function open(path) {
    try {
      const file = await api.get(`${pidPath}/code/file?path=${encodeURIComponent(path)}`);
      append(clear(viewer), [
        h("h3", {}, h("code", {}, file.path)),
        file.unit ? h("p", {}, h("code", { class: "chip" }, file.unit.id), ` ${file.unit.kind} · ${file.unit.layer}`) : null,
        file.unit?.design_refs.length ? h("p", {}, t("Design items"), ": ", file.unit.design_refs.map((ref) => h("a", { href: `#/p/${pid}/documents/${ref.split("#")[0]}`, class: "chip" }, ref))) : null,
        file.unit?.test_ids.length ? h("p", {}, t("Test cases"), ": ", file.unit.test_ids.map((id) => h("code", { class: "chip" }, id))) : null,
        file.truncated ? h("p", { class: "muted" }, t("Only the start of the file is shown.")) : null,
        h("pre", { class: "code", tabindex: "0", "aria-label": file.path }, file.text),
      ]);
    } catch (error) {
      toast(error.message, "error");
    }
  }
  for (const group of groupByFolder(files)) {
    list.append(h("details", { open: group.files.length <= 12 },
      h("summary", {}, h("code", {}, group.folder), ` (${group.files.length})`),
      h("ul", {}, group.files.map((file) => h("li", {}, h("button", { type: "button", class: "link", onClick: () => open(file.path) }, file.name), file.unit ? h("code", { class: "chip" }, file.unit.id) : null, h("span", { class: "muted" }, ` ${formatSize(file.size)}`))))));
  }
  const latest = runs[0];
  const diffs = latest?.slices?.filter((s) => s.state === "done") ?? [];
  const diffBox = h("div", { "aria-live": "polite" });
  const diffRow = diffs.length
    ? h("div", { class: "toolbar" }, h("span", {}, t("Diff of a slice"), ": "),
        diffs.map((s) => h("button", { type: "button", onClick: async () => {
          try {
            const diff = await api.get(`${pidPath}/code/slice-diff?run=${latest.run_id}&slice=${s.id}`);
            clear(diffBox).append(h("h3", {}, h("code", {}, diff.subject)), h("pre", { class: "code", tabindex: "0", "aria-label": diff.subject }, diff.patch));
          } catch (error) {
            toast(error.message, "error");
          }
        } }, s.id)))
    : null;
  return h("section", { class: "panel", "aria-labelledby": "browser-title" },
    h("h2", { id: "browser-title" }, t("Code")),
    h("div", { class: "split" }, list, viewer), diffRow, diffBox);
}

function reportPanel({ report, model, api, pidPath, hasCode }) {
  const body = [];
  body.push(h("div", { class: "toolbar" },
    hasCode ? h("a", { class: "button", href: api.url(`${pidPath}/code/zip`), download: "" }, t("Download code (zip)")) : null,
    report ? h("a", { class: "button", href: api.url(`${pidPath}/code/report.xlsx`), download: "" }, t("Download report (Excel)")) : null));
  if (!report) {
    body.push(empty(t("No report yet. A run that reaches done writes one.")));
  } else {
    body.push(
      h("p", { class: "muted" }, `${report.run_id} · ${report.profile} · ${fmtTime(report.run_at)}`),
      h("h3", {}, t("Tests per level")),
      table([t("Level"), t("Passed"), t("Failed"), t("Error"), t("Skipped"), t("Manual"), t("Not run")], levelRows(report.totals), t("Tests per level")),
      h("h3", {}, t("Coverage")),
      table([t("Scope"), t("Name"), t("Line coverage"), t("Minimum")],
        coverageRows(report).map((row) => [row.kind === "layer" ? t("Layer") : t("Context"), row.name, h("span", {}, badge(row.ok ? "done" : "failed"), ` ${row.value.toFixed(1)}%`), `${report.coverage_min}%`]),
        t("Coverage")),
      h("h3", {}, t("Trace matrix")),
      table([t("Requirements"), t("Design items"), t("Code"), t("Test case"), t("Result")],
        report.rtm.map((row) => [row.requirements.join(", "), row.design_refs.join(", "), row.code_units.join(", "), h("code", {}, row.test_id), row.result]),
        t("Trace matrix"), { dense: true }),
    );
  }
  if (model) body.push(h("details", {}, h("summary", {}, t("Domain model")), h("pre", { class: "code", tabindex: "0", "aria-label": t("Domain model") }, model.markdown)));
  return h("section", { class: "panel", "aria-labelledby": "report-title" }, h("h2", { id: "report-title" }, t("Reports")), body);
}

export async function render({ main, api, params, me, toast }) {
  const pid = params.pid;
  const pidPath = `/projects/${pid}`;
  const canAct = ["approver", "admin"].includes(me.role);
  const picked = { profile: null, options: {} };
  let timer = null;
  let stopped = false;
  const root = h("div", { class: "code-tab" });
  main.replaceChildren(root);

  async function load() {
    const [state, runs, jobs] = await Promise.all([
      api.get(`${pidPath}/code/stack`),
      api.get(`${pidPath}/code/runs`),
      api.get(`${pidPath}/jobs`),
    ]);
    const job = jobs.find((j) => j.kind === "stage:impl") ?? null;
    const files = await api.get(`${pidPath}/code/tree`);
    const changes = await api.get(`${pidPath}/code/changes`).catch(() => []);
    const report = await api.get(`${pidPath}/code/report`).catch(() => null);
    const model = await api.get(`${pidPath}/code/domain-model`).catch(() => null);
    const decisions = await api.get(`${pidPath}/code/decisions`).catch(() => []);
    return { state, runs, job, files, report, model, changes, decisions };
  }

  async function applyChange(drId) {
    try {
      await api.post(`${pidPath}/stages/impl/run`, { from_dr: drId });
      toast(t("Started {phase}", { phase: t("Implementation") }));
      await refresh();
    } catch (error) {
      toast(error.message, "error");
    }
  }

  async function start(resume) {
    const stack = chosenStack(data.state, picked);
    if (!resume && !stack) return toast(t("Pick a stack first."), "error");
    try {
      if (!resume && !data.state.locked) await api.put(`${pidPath}/code/stack`, stack);
      await api.post(`${pidPath}/stages/impl/run`, resume ? { resume } : {});
      toast(t("Started {phase}", { phase: t("Implementation") }));
      await refresh();
    } catch (error) {
      toast(error.message, "error");
    }
  }

  let data = null;
  function draw() {
    const active = isActive(data.job);
    const resumable = resumableRun(data.runs);
    const reason = data.state.reason ? serverText(data.state.reason) : "";
    const blocked = !data.state.can_start && !resumable;
    const button = resumable
      ? h("button", { type: "button", disabled: !canAct || active, onClick: () => start(resumable.run_id) }, t("Resume {run}", { run: resumable.run_id }))
      : h("button", { type: "button", disabled: !canAct || active || blocked, onClick: () => start(null) }, t("Start implementation"));
    append(clear(root), [
      h("div", { class: "page-actions" }, button),
      !canAct ? h("p", { class: "muted" }, t("Only an approver can start a run.")) : null,
      blocked && !resumable && reason ? h("p", { class: "muted", role: "status" }, reason) : null,
      changesPanel(data.changes, canAct, active, applyChange),
      !data.job && data.runs[0] ? stopPanel(stopLine(data.runs[0]), null) : null,
      decisionsPanel(pid, data.decisions),
      stackPanel(data.state, picked, canAct, draw),
      jobPanel(data.job),
      h("section", { class: "panel", "aria-labelledby": "slices-title" }, h("h2", { id: "slices-title" }, t("Slices")), sliceTable(data.runs[0])),
      data.files.length ? codeBrowser({ pid, api, files: data.files, runs: data.runs, toast, pidPath }) : null,
      reportPanel({ report: data.report, model: data.model, api, pidPath, hasCode: data.files.length > 0 }),
    ]);
    clearTimeout(timer);
    if (active && !stopped) timer = setTimeout(() => refresh().catch((error) => toast(error.message, "error")), 3000);
  }

  async function refresh() {
    data = await load();
    if (!stopped) draw();
  }

  await refresh();
  return () => {
    stopped = true;
    clearTimeout(timer);
  };
}
