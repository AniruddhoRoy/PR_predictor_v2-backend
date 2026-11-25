"use strict";
const $ = id => document.getElementById(id);
const field = (key, label, type = "text", extra = {}) => ({key, label, type, ...extra});
const sections = {
  users: {title:"Users", description:"Manage accounts and administrator access.", path:"/user", paged:true,
    columns:[["Name","full_name"],["Email","email"],["Admin","is_admin"]],
    fields:[field("full_name","Full name","text",{required:true,max:150}),field("email","Email","email",{required:true}),
      field("password","Password","password",{createRequired:true,min:8}),field("is_admin","Administrator","checkbox")]},
  plans: {title:"Plans", description:"Set the credit packs available to users.", path:"/plan",
    columns:[["Name","name"],["Credits","added_limits"],["Price","cost"],["Currency","currency"],["Status","status"]],
    fields:[field("name","Name","text",{required:true}),field("added_limits","Credits","number",{required:true,min:1,value:100}),
      field("cost","Price","number",{required:true,min:0,step:"0.01",value:0}),field("currency","Currency","text",{required:true,value:"USD",max:3}),
      field("status","Status","select",{options:["active","inactive"]})]},
  codes: {title:"Redeem codes", description:"Create gift codes and share their readable values with users.", path:"/redeem",
    columns:[["Code","code"],["Credits","added_limits"],["Used","redemption_count"],["Maximum uses","max_redemptions"],["Status","status"]],
    fields:[field("code","Code","text",{required:true}),field("purpose","Purpose"),
      field("added_limits","Credits","number",{required:true,min:1,value:100}),
      field("max_redemptions","Maximum redemptions","number",{required:true,min:1,value:1}),
      field("status","Status","select",{options:["active","inactive"]})]},
  prompts: {title:"Prompts", description:"Control the SQL and PR instructions used by the service.", path:"/prompts", noDelete:true,
    columns:[["Name","name"],["Type","use_for"],["Active","is_active"],["In use","in_use"]],
    fields:[field("name","Name","text",{required:true}),field("use_for","Type","select",{options:["SQL","PR"]}),
      field("description","Description","textarea"),field("prompt","Prompt","textarea",{required:true,rows:9}),
      field("is_active","Active","checkbox",{value:true}),field("in_use","In use","checkbox",{value:false})]},
  models: {title:"Shared models", description:"Models owned by administrators are shared with users and cost 3 credits per use.", path:"/llms",
    columns:[["Name","name"],["Model name","model"],["API server","server_url"],["Active","is_active"],["Shared","is_shared"]],
    fields:[field("name","Name","text",{required:true,max:191}),field("model","Model name (exact provider ID)","text",{required:true,max:191}),field("server_url","API base URL","url",{required:true}),
      field("api_key","API key","password"),field("is_active","Active","checkbox",{value:true})]},
  support: {title:"Support", description:"Read tickets, reply to users, and update their status.", path:"/support", paged:true,
    columns:[["User","user_name"],["Subject","subject"],["Status","status"],["Updated","updated_at"]]}
};
let token = null, me = null, current = "users", offset = 0, recordCount = 0, version = 0, listRequest = 0;
let poll = null, ticket = null, messageOffset = 0, messageCount = 0, polling = false, editing = null, searchTimer;
const display = value => value == null ? "—" : typeof value === "boolean" ? (value ? "Yes" : "No") : String(value);
function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (className) node.className = className;
  return node;
}
function notice(message, error = false) {
  $("notice").textContent = message; $("notice").className = error ? "error" : "";
}
function action(callback) { return () => Promise.resolve().then(callback).catch(error => notice(error.message, true)); }
function button(label, callback, style = "") {
  const node = element("button", label, style); node.type = "button"; node.addEventListener("click", action(callback)); return node;
}
async function api(path, method = "GET", body) {
  const headers = {"Accept":"application/json"};
  if (token) headers.Authorization = "Bearer " + token;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  let response;
  try { response = await fetch(path, {method, headers, body:body === undefined ? undefined : JSON.stringify(body)}); }
  catch (_) { throw new Error("Cannot reach the server. Try again."); }
  let result;
  try { result = await response.json(); } catch (_) { throw new Error("The server returned an unreadable response."); }
  if (!response.ok) {
    if (response.status === 401 && token) signOut();
    const detail = result.detail;
    throw new Error(Array.isArray(detail) ? detail.map(e => (e.loc || []).slice(-1) + ": " + e.msg).join("\n")
      : typeof detail === "string" ? detail : "Request failed (" + response.status + ").");
  }
  return result;
}
function signOut() {
  token = null; me = null; version++; ticket = null; clearInterval(poll); poll = null; clearTimeout(searchTimer);
  $("editor").close(); $("workspace").hidden = true; $("login-panel").hidden = false;
  $("table-body").replaceChildren(); $("messages").replaceChildren(); $("password").value = "";
}
$("login-form").addEventListener("submit", async event => {
  event.preventDefault(); $("login-error").textContent = "";
  const submit = event.submitter; submit.disabled = true;
  try {
    const result = await api("/auth/login", "POST", {email:$("email").value.trim(), password:$("password").value});
    token = result.access_token;
    me = await api("/admin/me");
    $("password").value = ""; $("login-panel").hidden = true; $("workspace").hidden = false;
    $("admin-name").textContent = me.full_name; navigate("users");
  } catch (error) { token = null; me = null; $("login-error").textContent = error.message; }
  finally { submit.disabled = false; }
});
$("logout").addEventListener("click", signOut);
document.querySelectorAll("[data-section]").forEach(node => node.addEventListener("click", () => navigate(node.dataset.section)));
function navigate(name) {
  current = name; offset = 0; version++; ticket = null; clearInterval(poll); poll = null; clearTimeout(searchTimer);
  $("ticket").hidden = true; $("search").value = ""; $("ticket-filter").value = "";
  const section = sections[name];
  $("page-title").textContent = section.title; $("page-description").textContent = section.description;
  $("create").hidden = name === "support"; $("create").textContent = "Create " + ({users:"user",plans:"plan",codes:"code",prompts:"prompt",models:"model"}[name] || "");
  $("search").hidden = name !== "users"; $("ticket-filter").hidden = name !== "support";
  $("pagination").hidden = !section.paged;
  document.querySelectorAll("[data-section]").forEach(node => node.classList.toggle("active", node.dataset.section === name));
  action(load)();
}
async function load() {
  const selected = current, revision = version, request = ++listRequest, section = sections[selected];
  let path = section.path;
  if (section.paged) path += "?limit=50&offset=" + offset;
  if (selected === "users") path += "&q=" + encodeURIComponent($("search").value.trim());
  if (selected === "support" && $("ticket-filter").value) path += "&status=" + encodeURIComponent($("ticket-filter").value);
  notice("Loading…");
  const rows = await api(path);
  if (revision !== version || selected !== current || request !== listRequest) return;
  recordCount = rows.length;
  const head = element("tr");
  section.columns.forEach(([label]) => head.append(element("th", label)));
  head.append(element("th", "Actions")); $("table-head").replaceChildren(head);
  $("table-body").replaceChildren();
  for (const row of rows) {
    const tr = element("tr");
    section.columns.forEach(([,key]) => tr.append(element("td", display(row[key]))));
    const actions = element("td");
    if (selected === "support") actions.append(button("Open ticket", () => openTicket(row)));
    else {
      const owned = selected !== "models" || row.owner_id === me.id;
      if (owned) {
        actions.append(button("Edit", () => edit(row)));
        if (!section.noDelete && !(selected === "users" && row.id === me.id))
          actions.append(button("Delete", async () => {
            const description = selected === "codes" ? "Delete this code and its usage records?" : "Delete this " + selected.replace(/s$/, "") + "?";
            if (!confirm(description)) return;
            await api(section.path + "/" + encodeURIComponent(row.id), "DELETE"); await load();
          }, "danger"));
      } else actions.append(element("span", "Owned by another admin", "muted"));
    }
    tr.append(actions); $("table-body").append(tr);
  }
  $("empty").hidden = rows.length > 0; $("previous").disabled = offset === 0; $("next").disabled = rows.length < 50;
  $("page-number").textContent = "Page " + (offset / 50 + 1);
  notice("");
}
$("refresh").addEventListener("click", action(load));
$("search").addEventListener("input", () => { clearTimeout(searchTimer); searchTimer = setTimeout(() => { offset = 0; action(load)(); }, 300); });
$("ticket-filter").addEventListener("change", () => { offset = 0; action(load)(); });
$("previous").addEventListener("click", action(() => { offset = Math.max(0, offset - 50); return load(); }));
$("next").addEventListener("click", action(() => { if (recordCount === 50) { offset += 50; return load(); } }));
$("create").addEventListener("click", () => edit(null));
function edit(row, statusOnly = false) {
  editing = {row, section:current, statusOnly};
  $("edit-error").textContent = ""; $("fields").replaceChildren();
  const fields = statusOnly ? [field("status","Status","select",{options:["open","in_progress","resolved","closed"]})] : sections[current].fields;
  $("edit-title").textContent = statusOnly ? "Ticket status" : (row ? "Edit " : "Create ") + sections[current].title.toLowerCase();
  for (const spec of fields) {
    const input = element(spec.type === "textarea" ? "textarea" : spec.type === "select" ? "select" : "input");
    if (input.tagName === "INPUT") input.type = spec.type;
    input.id = "field-" + spec.key; input.name = spec.key;
    if (spec.type === "select") spec.options.forEach(value => { const option = element("option", value.replaceAll("_"," ")); option.value = value; input.append(option); });
    if (spec.type === "checkbox") input.checked = Boolean(row ? row[spec.key] : spec.value);
    else input.value = spec.type === "password" ? "" : (row?.[spec.key] ?? spec.value ?? spec.options?.[0] ?? "");
    if (spec.type === "password") { input.autocomplete = "new-password"; if (row) input.placeholder = "Leave blank to keep current"; }
    input.required = Boolean(spec.required || (!row && spec.createRequired));
    if (spec.min != null) spec.type === "number" ? input.min = spec.min : input.minLength = spec.min;
    if (spec.max != null) input.maxLength = spec.max;
    if (spec.type === "number") input.step = spec.step || "1";
    if (spec.type === "textarea") input.rows = spec.rows || 3;
    const label = element("label", spec.label); label.htmlFor = input.id;
    if (spec.type === "checkbox") { label.className = "checkbox"; label.prepend(input); $("fields").append(label); }
    else $("fields").append(label, input);
  }
  $("editor").showModal();
}
$("cancel-edit").addEventListener("click", () => $("editor").close());
$("edit-form").addEventListener("submit", async event => {
  event.preventDefault(); const submit = event.submitter; submit.disabled = true; $("edit-error").textContent = "";
  const context = editing, section = sections[context.section], data = {};
  for (const input of $("fields").querySelectorAll("input,select,textarea")) {
    if (context.row && input.type === "password" && input.value === "") continue;
    data[input.name] = input.type === "checkbox" ? input.checked : input.type === "number" ? Number(input.value) : input.value;
  }
  try {
    const path = section.path + (context.row ? "/" + encodeURIComponent(context.row.id) : "");
    const result = await api(path, context.row ? "PUT" : "POST", data);
    $("editor").close();
    if (context.statusOnly) { ticket = result; renderTicket(); }
    if (context.section === "users" && context.row?.id === me.id) { me = result; $("admin-name").textContent = me.full_name; }
    await load();
    if (context.statusOnly) await refreshMessages();
  } catch (error) {
    if ($("editor").open) $("edit-error").textContent = error.message;
    else notice(error.message, true);
  }
  finally { submit.disabled = false; }
});
async function openTicket(row) {
  const revision = ++version;
  const result = await api("/support/" + encodeURIComponent(row.id));
  if (current !== "support" || revision !== version) return;
  ticket = result; messageOffset = 0;
  $("ticket").hidden = false; $("reply").value = ""; renderTicket();
  clearInterval(poll); await refreshMessages();
  poll = setInterval(() => action(refreshMessages)(), 5000);
}
function renderTicket() {
  $("ticket-subject").textContent = ticket.subject || "Support ticket";
  $("ticket-owner").textContent = ticket.user_name + " · " + ticket.status.replaceAll("_"," ");
  $("reply-form").hidden = ticket.status === "closed"; $("closed-note").hidden = ticket.status !== "closed";
}
async function refreshMessages() {
  if (!ticket || current !== "support" || polling) return;
  const id = ticket.id, page = messageOffset, revision = version;
  polling = true;
  try {
    const [rows, updated] = await Promise.all([api("/support/" + id + "/messages?limit=50&offset=" + page), api("/support/" + id)]);
    if (ticket?.id !== id || page !== messageOffset || version !== revision) return;
    ticket = updated; renderTicket(); messageCount = rows.length;
    $("messages").replaceChildren();
    for (const row of rows) {
      const block = element("div", null, "message" + (row.is_from_admin ? " admin" : ""));
      block.append(element("strong", row.sender_name), element("small", " · " + row.created_at), element("p", row.message));
      $("messages").append(block);
    }
    if (!rows.length) $("messages").append(element("p", "No messages on this page.", "muted"));
    $("newer").disabled = page === 0; $("older").disabled = rows.length < 50;
  } finally { polling = false; }
}
$("ticket-status").addEventListener("click", () => { if (ticket) edit(ticket, true); });
$("older").addEventListener("click", action(() => { if (messageCount === 50) { messageOffset += 50; return refreshMessages(); } }));
$("newer").addEventListener("click", action(() => { messageOffset = Math.max(0, messageOffset - 50); return refreshMessages(); }));
$("reply-form").addEventListener("submit", async event => {
  event.preventDefault(); if (!ticket) return;
  const id = ticket.id, message = $("reply").value; event.submitter.disabled = true;
  try {
    await api("/support/" + id + "/messages", "POST", {message});
    if (ticket?.id === id) { $("reply").value = ""; messageOffset = 0; await refreshMessages(); }
    await load();
  } catch (error) { notice(error.message, true); }
  finally { event.submitter.disabled = false; }
});
