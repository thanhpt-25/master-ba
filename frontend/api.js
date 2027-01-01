// JSON client for /api. Every state-changing call carries the CSRF header.

import { usageLimitText } from "./dom.js";
import { N_, t } from "./i18n.js";

export class ApiError extends Error {
  constructor(status, detail, data = null) {
    super(detail);
    this.status = status;
    this.data = data; // the structured detail, e.g. a usage limit (spec 23)
  }
}

// FastAPI validation errors (422) as one readable sentence: which field, and what is wrong.
export function validationText(errors) {
  return errors.map((error) => {
    const field = (error.loc ?? []).filter((part) => part !== "body").join(".");
    const what = error.type === "string_pattern_mismatch"
      ? t("uses characters that are not allowed")
      : error.type === "missing" ? t("is required") : String(error.msg ?? "");
    return field ? t("{field} {what}", { field, what }) : what;
  }).join(" ");
}

// Fixed refusals the server sends as `detail`, so they read in the UI language (spec 19 section 15).
export const SERVER_TEXT = [
  N_("the server has no model configured; ask an administrator to check its settings"),
  N_("choose a stack first"),
  N_("days is 7, 30 or 90"),
  N_("no checkpoint for this slice"),
  N_("no code yet"),
  N_("nothing to re-run"),
  // spec 45 section 4: the advice of a stopped implementation run (impl/stops.py ADVICE)
  N_("raise the limit the stop names (impl_token_budget, impl_slice_token_limit, impl_slice_average_limit or impl_system_token_limit) in the project settings; a running run reads them again at its next model call, a stopped one goes on when resumed"),
  N_("check the sandbox, Docker and the model gateway with `masterba doctor`, then resume the run"),
  N_("give the project the key or credential the step needs, then resume the run"),
  N_("review the known gap and the decisions made by MasterBA in the run report; approve a Decision Record yourself or raise autonomous_dr_limit, then resume the run"),
  N_("the team made no progress, after a re-plan where one was possible; review the run's log and where it stopped, then resume the run"),
  N_("the run stopped where it was asked to; resume it when it should go on"),
  N_("no domain model yet"),
  N_("no such file"),
  N_("no such slice"),
  N_("the code is larger than 100 MB"),
  N_("the project already has code; the stack is fixed"),
  N_("no approved Decision Record to propagate"),
  N_("no such document type"),
  N_("no such document"),
  N_("no such intake file"),
  N_("no such job"),
  N_("no such node"),
  N_("no such project"),
  N_("no such requirement"),
  N_("no such run"),
  N_("no such stage"),
  N_("no such template set"),
  N_("no such user"),
  N_("no such version"),
  N_("only an administrator may switch masking off"),
  N_("only an approved version is re-issued; drafts render anyway"),
  N_("only the owner of the set may change this"),
  N_("render a preview first"),
  N_("run is not resumable"),
  N_("sign in first"),
  N_("sign-in failed"),
  N_("the audit log is unavailable"),
  N_("the file must be UTF-8 text"),
  N_("the record history is unavailable"),
  N_("the sample is larger than 5 MB"),
  N_("this version was never rendered"),
  N_("upload a .txt, .md, .docx, .pdf or .xlsx file; a text file needs a plain name"),
  N_("upload an .xlsx workbook"),
  N_("upload an intake first and name it"),
  N_("you cannot disable yourself"),
  N_("you cannot remove yourself"),
  N_("you cannot sign out yourself"),
  N_("you cannot take away your own admin role"),
  N_("your role may not do this"),
];

// Refusals that carry ids, names or numbers. The whole detail must match; `{name}` matches any
// text, which is passed to t() as a variable. More specific templates come first.
export const SERVER_PATTERNS = [
  N_("{docs}; approve the {phase} phase first: {command} --by NAME"),
  N_("{docs}; only a phase in review can be approved or rejected"),
  N_("{doc} already exists; changing a document goes through a Decision Record"),
  N_("{doc} does not exist; run the {stage} stage first"),
  N_("{project} is taken; choose another project id"),
  N_("{id} is taken; choose another id"),
  N_("a job is already running for {project}"),
  N_("answer or withdraw blocker questions first: {ids}"),
  N_("resume {run} after answering blocker questions: {ids}"),
  N_("only approved records can be propagated: {ids}"),
  N_("{dr} waits for {older}, which is approved but not yet propagated and also changes {docs}; propagate {older} first"),
  N_("{older} is approved but not yet propagated and changes {docs}; propagate {older} before rejecting the phase"),
  N_("{ids} are not active items of the {stage} phase"),
  N_("the comments reach {ids} outside the phase"),
  N_("{ids} are documents; name a requirement or an item"),
  N_("{dr} is {status}; only a {wanted} DR can {action}"),
  N_("{run} is {status}; only an escalated run needs a DR"),
  N_("{id} is not a QA objection; only those can be waived"),
  N_("an answer has at most {limit} characters"),
  N_("an answer may not contain a secret ({kind})"),
  N_("longer than {limit} characters"),
  N_("a password needs at least {limit} characters"),
  N_("a title has at most {limit} characters"),
  N_("role must be one of {roles}"),
  N_("a member role is one of {roles}"),
  N_("{name} is not a member of {project}"),
  N_("{name} owns {project}"),
  N_("no such user: {names}"),
  N_("user {name} does not exist"),
  N_("user {name} already exists"),
  N_("project {project} already exists"),
  N_("template set {set} already exists"),
  N_("no template set {set}"),
  N_("{file}: the same content is already stored as {twin}"),
  N_("{file}: same content as {twin}"),
  N_("{id} does not exist"),
  N_("{id} already exists"),
];

const ESCAPE = /[.*+?^${}()|[\]\\]/g;
const COMPILED = SERVER_PATTERNS.map((template) => {
  const names = [];
  const source = template.split(/(\{\w+\})/).map((part) => {
    const name = /^\{(\w+)\}$/.exec(part);
    if (!name) return part.replace(ESCAPE, "\\$&");
    names.push(name[1]);
    return "(.+?)";
  }).join("");
  return { template, names, regex: new RegExp(`^${source}$`, "s") };
});

// A server `detail` in the UI language: a fixed text, a matching template, or as sent.
export function serverText(detail) {
  if (SERVER_TEXT.includes(detail)) return t(detail);
  for (const { template, names, regex } of COMPILED) {
    const found = regex.exec(detail);
    if (found) return t(template, Object.fromEntries(names.map((name, i) => [name, found[i + 1]])));
  }
  return t(detail);
}

async function request(method, path, { json, form } = {}) {
  const headers = { "X-MasterBA": "1" };
  let body;
  if (json !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(json);
  } else if (form) {
    body = form;
  }
  const response = await fetch(`/api${path}`, { method, headers, body, credentials: "same-origin" });
  if (!response.ok) {
    let detail = response.statusText;
    let data = null;
    try {
      const body = await response.json();
      if (typeof body.detail === "string") detail = serverText(body.detail);
      else if (body.detail?.code === "usage_limit") {
        data = body.detail;
        detail = usageLimitText(body.detail);
      } else if (Array.isArray(body.detail)) detail = validationText(body.detail);
      else detail = JSON.stringify(body.detail);
    } catch {
      /* keep the status text */
    }
    throw new ApiError(response.status, detail, data);
  }
  return response.json();
}

export const api = {
  get: (path) => request("GET", path),
  post: (path, json = {}) => request("POST", path, { json }),
  put: (path, json = {}) => request("PUT", path, { json }),
  patch: (path, json = {}) => request("PATCH", path, { json }),
  del: (path) => request("DELETE", path),
  upload: (path, file, method = "POST") => {
    const form = new FormData();
    form.append("file", file, file.name);
    return request(method, path, { form });
  },
  // A plain link the browser can follow (downloads rely on the session cookie).
  url: (path) => `/api${path}`,
};
