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

// Fixed refusals the server sends as `detail`, so they read in the UI language. A detail that
// carries ids or numbers is shown as sent.
export const SERVER_TEXT = [
  N_("the server has no model configured; ask an administrator to check its settings"),
  N_("days is 7, 30 or 90"),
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
  N_("you cannot remove yourself"),
  N_("you cannot take away your own admin role"),
  N_("your role may not do this"),
];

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
      if (typeof body.detail === "string") detail = t(body.detail);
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
