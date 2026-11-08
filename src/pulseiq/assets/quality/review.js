"use strict";
const $ = id => document.getElementById(id);
let metadata, selected, pending = null, busy = false, issueCursor = null, nextCursor = null;
let previousCursors = [], historyCursor = null, detailGeneration = 0;
const title = value => String(value).replaceAll("_", " ");
const utc = value => new Date(value).toISOString();
function text(id, value) { $(id).textContent = value; }
function error(id, message) { text(id, message); $(id).hidden = !message; }
function facts(id, values) {
  $(id).replaceChildren();
  for (const [name, value] of values) {
    const dt = document.createElement("dt"), dd = document.createElement("dd");
    dt.textContent = name; dd.textContent = value ?? "Not recorded"; $(id).append(dt, dd);
  }
}
async function api(path, options = {}) {
  let response;
  try { response = await fetch(config.base + path, {credentials:"same-origin", cache:"no-store", signal:AbortSignal.timeout(15000), ...options}); }
  catch { throw {message:"Connection lost. Check your connection and retry.", uncertain:true}; }
  let data;
  try { data = await response.json(); }
  catch { throw {message:"The server response could not be confirmed. Retry safely.", uncertain:true}; }
  if (!response.ok) {
    const messages = {
      400:"Check the reason and UTC expiry, then try again.",
      401:"Your session ended. Sign in again before continuing.",
      403:"Your current access does not permit this request. Ask your workspace administrator.",
      404:"This validation evidence is unavailable in the selected workspace. Select a completed run.",
      409:"An acknowledgement already exists, or this request conflicts. Refresh history before continuing.",
      422:"This issue or expiry is outside acknowledgement policy. Check the issue and expiry.",
      429:"Too many requests. Wait before retrying.",
      503:"The evidence service is unavailable. Retry the same request when it recovers."
    };
    throw {message:(messages[response.status] || "The request failed. Refresh access before continuing.") +
      (data.error?.request_id ? " Reference: " + data.error.request_id : ""),
      code:data.error?.code, uncertain:response.status >= 500 || response.status === 408};
  }
  return data;
}
function lock(value) {
  busy = value;
  $("refresh").disabled = value || !!pending;
  $("previous").disabled = value || !!pending || !previousCursors.length;
  $("next").disabled = value || !!pending || !nextCursor;
  $("submit").disabled = value;
  $("ack-fields").disabled = value || !!pending;
  for (const button of $("issues").querySelectorAll("button")) button.disabled = value || !!pending;
}
async function loadIssues() {
  const page = await api("/issues?limit=25" + (issueCursor ? "&cursor=" + encodeURIComponent(issueCursor) : ""));
  $("issues").replaceChildren(); nextCursor = page.next_cursor;
  for (const item of page.items) {
    const row = document.createElement("tr");
    for (const value of [item.issue_ordinal, title(item.issue.severity), item.issue.message]) {
      const cell = document.createElement("td"); cell.textContent = value; row.append(cell);
    }
    const cell = document.createElement("td"), button = document.createElement("button");
    button.type = "button"; button.textContent = "Review issue " + item.issue_ordinal;
    button.addEventListener("click", () => showIssue(item, true)); cell.append(button); row.append(cell); $("issues").append(row);
  }
  text("page-label", page.items.length ? "Page " + (previousCursors.length + 1) : "No issues recorded.");
  // Preserve selection only while it is still present on this evidence page.
  const retained = selected && page.items.find(item => item.issue_ordinal === selected.issue_ordinal);
  if (retained) await showIssue(retained, false);
  else { selected = null; detailGeneration++; $("detail").hidden = true; }
}
async function history(append = false) {
  const generation = detailGeneration, ordinal = selected.issue_ordinal;
  text("history-status", "Loading acknowledgement history…"); $("more-history").disabled = true;
  try {
    const page = await api("/issues/" + ordinal + "/overrides?limit=25" +
      (append && historyCursor ? "&cursor=" + encodeURIComponent(historyCursor) : ""));
    if (generation !== detailGeneration) return;
    if (!append) $("history").replaceChildren();
    for (const item of page.items) {
      const li = document.createElement("li");
      li.textContent = "Recorded " + utc(item.overridden_at) + " · expires " + utc(item.expires_at) +
        "\nActor: " + item.overridden_by + "\nReason: " + item.reason + "\nReference: " + item.override_id;
      $("history").append(li);
    }
    historyCursor = page.next_cursor; $("more-history").hidden = !historyCursor;
    text("history-status", $("history").children.length ? "Historical entries; current warning state is evaluated by the server above." : "No acknowledgements recorded.");
  } catch (failure) { if (generation === detailGeneration) text("history-status", failure.message); }
  finally { if (generation === detailGeneration) $("more-history").disabled = false; }
}
async function showIssue(item, focus) {
  if (pending || busy && focus) return;
  selected = item; detailGeneration++; historyCursor = null;
  $("detail").hidden = false; error("form-error", "");
  text("detail-title", "Issue " + item.issue_ordinal + " · " + title(item.issue.code));
  text("finding", item.issue.message); text("recovery", item.issue.recovery);
  facts("issue-facts", [["Severity", title(item.issue.severity)], ["Dimension", title(item.issue.dimension)],
    ["Rule version", item.rule_version], ["Column", item.issue.column], ["Affected records", item.issue.count],
    ["Affected capabilities", item.issue.affected_capabilities.map(title).join(", ") || "None recorded"],
    ["Masked examples", item.issue.masked_examples.join(", ") || "None recorded"]]);
  const allowed = metadata.can_acknowledge && item.issue.severity === "warn" && item.issue.override_allowed;
  $("acknowledge").hidden = !allowed;
  $("investigate").hidden = !(config.caseApi && metadata.can_investigate);
  if (config.caseApi) $("investigate").href = config.caseApi + "/review?run=" + encodeURIComponent(config.base.split("/").at(-1)) + "&issue=" + item.issue_ordinal;
  text("not-permitted", allowed ? "" : "Acknowledgement is unavailable for this issue or your current permission. Follow the recovery guidance.");
  $("reason").value = ""; $("expiry").value = new Date(Date.now() + 86400000).toISOString().slice(0,16);
  if (focus) $("detail-title").focus();
  await history();
}
async function refresh() {
  if (busy || pending) return;
  detailGeneration++; lock(true); error("error", ""); text("status", "Refreshing validation evidence…");
  try {
    const [meta, quality] = await Promise.all([api("/metadata"), api("/quality")]);
    metadata = meta;
    if (meta.run.dataset_version_id !== quality.dataset_version_id || meta.run.scope.validation_run_id !== quality.validation_run_id)
      throw {message:"Evidence versions do not match. Refresh the selected validation run."};
    const run = meta.run;
    facts("provenance", [["Dataset version", run.dataset_version_id], ["Mapping version", run.mapping_version_id],
      ["Validation run", run.scope.validation_run_id], ["Validation policy", run.validation_policy_version],
      ["Definition version", run.definition_version], ["Completed (UTC)", utc(run.completed_at)],
      ["Source shape", run.row_count + " records · " + run.column_count + " columns"],
      ["Artifact SHA-256", run.artifact_sha256], ["Schema fingerprint", run.schema_fingerprint]]);
    $("dimensions").replaceChildren();
    for (const item of run.dimensions) {
      const li = document.createElement("li"), score = document.createElement("strong");
      li.textContent = title(item.dimension); score.textContent = item.score + "%"; li.append(score); $("dimensions").append(li);
    }
    $("capabilities").replaceChildren();
    for (const item of run.capabilities) {
      const li = document.createElement("li"); li.textContent = title(item.capability) + " · " + title(item.status) +
        (item.blocking_issue_codes.length ? " · " + item.blocking_issue_codes.map(title).join(", ") : "");
      $("capabilities").append(li);
    }
    text("evaluated", "Evaluated by the server at " + utc(quality.evaluated_at));
    facts("summary", [["Effective status", title(quality.status)], ["Original score", quality.composite_score + "%"],
      ["Blocking issues", quality.blocking_issue_count], ["Original warnings", quality.warning_issue_count],
      ["Warnings acknowledged", quality.active_override_count], ["Remaining warnings", quality.effective_warning_count]]);
    await loadIssues(); $("evidence").hidden = false; text("status", "Evidence refreshed.");
  } catch (failure) { $("evidence").hidden = true; error("error", failure.message); text("status", "Evidence could not be refreshed."); }
  finally { lock(false); }
}
$("refresh").addEventListener("click", refresh);
$("next").addEventListener("click", async () => {
  if (busy || pending || !nextCursor) return;
  previousCursors.push(issueCursor); issueCursor = nextCursor; await refresh();
});
$("previous").addEventListener("click", async () => {
  if (busy || pending || !previousCursors.length) return;
  issueCursor = previousCursors.pop(); await refresh();
});
$("more-history").addEventListener("click", () => history(true));
$("acknowledge").addEventListener("submit", async event => {
  event.preventDefault(); if (busy) return; error("form-error", "");
  if (!pending) {
    const reason = $("reason").value.trim(), expiry = new Date($("expiry").value + "Z");
    if (reason.length < 10 || reason.length > 1000) { error("form-error", "Enter a reason of 10–1,000 characters."); $("reason").focus(); return; }
    if (!Number.isFinite(expiry.getTime()) || expiry <= new Date()) { error("form-error", "Choose a future expiry in UTC."); $("expiry").focus(); return; }
    pending = {key:crypto.randomUUID(), path:"/issues/" + selected.issue_ordinal + "/overrides",
      body:JSON.stringify({reason, expires_at:expiry.toISOString()})};
  }
  lock(true); text("submit", "Recording…"); text("status", "Recording acknowledgement…");
  try {
    const result = await api(pending.path, {method:"POST", headers:{"Content-Type":"application/json",
      "X-CSRF-Token":config.csrf, "Idempotency-Key":pending.key}, body:pending.body});
    pending = null; $("retry-help").hidden = true; lock(false); await refresh();
    text("status", result.replayed ? "Original acknowledgement confirmed. Evidence refreshed if available." : "Acknowledgement recorded. Evidence refreshed if available.");
  } catch (failure) {
    if (!failure.uncertain && !pending.uncertain) pending = null;
    else pending.uncertain = true;
    error("form-error", failure.message); $("retry-help").hidden = !pending;
    text("status", pending ? "Acknowledgement result is uncertain. Retry the same request." : "Acknowledgement was not recorded.");
    if (!pending) $(failure.code === "invalid_override_expiry" ? "expiry" : "reason").focus();
  } finally { lock(false); text("submit", pending ? "Retry original acknowledgement" : "Record acknowledgement"); }
});
window.addEventListener("beforeunload", event => { if (pending) { event.preventDefault(); event.returnValue = ""; } });
refresh();
