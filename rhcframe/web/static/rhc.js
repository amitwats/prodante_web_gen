// rhc.js: call RHCs from page JavaScript (section 9.4). Plain ES module, no dependencies.
//
//   import { rhc, RhcError } from "/static/rhc.js";
//   const result = await rhc.call("orders.create", { product_id: "p1", quantity: 2 });
//
// Sends JSON with the page's CSRF token and same-origin credentials. On an error envelope it
// throws RhcError. On `auth_required` it first navigates to the sign-in page (returning here
// afterwards); on `approval_pending` it navigates to the pending page.

function meta(name) {
  const el = document.querySelector(`meta[name="${name}"]`);
  return el ? el.getAttribute("content") : null;
}

export class RhcError extends Error {
  constructor({ code, message, details = [], requestId = null, status = 0 }) {
    super(message || code || "Request failed");
    this.name = "RhcError";
    this.code = code;
    this.details = details;
    this.requestId = requestId;
    this.status = status;
  }
}

function prefix() {
  return meta("rhc-prefix") || "/rhc";
}

function currentLocation() {
  return window.location.pathname + window.location.search;
}

function toQuery(data) {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(data || {})) {
    if (value === undefined || value === null) continue;
    if (Array.isArray(value)) value.forEach((v) => params.append(key, String(v)));
    else params.append(key, String(value));
  }
  const text = params.toString();
  return text ? `?${text}` : "";
}

async function call(rhcId, data = {}, { method = "POST" } = {}) {
  method = method.toUpperCase();
  const headers = { Accept: "application/json" };
  const csrf = meta("rhc-csrf");
  if (csrf) headers["X-CSRF-Token"] = csrf;
  let url = `${prefix()}/${encodeURIComponent(rhcId)}`;
  const init = { method, headers, credentials: "same-origin" };
  if (method === "GET" || method === "DELETE") {
    url += toQuery(data);
  } else {
    headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(data || {});
  }

  const response = await fetch(url, init);
  const requestId = response.headers.get("X-Request-ID");
  let body = null;
  const type = response.headers.get("Content-Type") || "";
  if (type.includes("application/json")) {
    body = await response.json();
  } else if (!response.ok) {
    throw new RhcError({ code: "http_error", message: `HTTP ${response.status}`, requestId, status: response.status });
  } else {
    return await response.text();
  }

  if (body && typeof body === "object" && body.error && !response.ok) {
    const err = body.error;
    const error = new RhcError({
      code: err.code, message: err.message, details: err.details || [],
      requestId: err.request_id || requestId, status: response.status,
    });
    if (err.code === "auth_required") {
      const signin = meta("rhc-signin") || `${prefix()}/rhc.auth.signin`;
      const sep = signin.includes("?") ? "&" : "?";
      window.location.assign(`${signin}${sep}return_to=${encodeURIComponent(currentLocation())}`);
    } else if (err.code === "approval_pending") {
      window.location.assign(`${prefix()}/rhc.auth.pending`);
    }
    throw error;
  }
  return body;
}

export const rhc = { call };
export default rhc;
