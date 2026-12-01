"use strict";

const access = document.getElementById("access");
const assignment = document.getElementById("assignment");
const lookup = document.getElementById("lookup");
const status = document.getElementById("status");
const orders = document.getElementById("orders");
const note = document.getElementById("note");
const query = document.getElementById("query");
const storageKey = "xw-order-mail-session-token";
const root = "/api/v1/order-mail";
let token = "";
let message = null;
let candidates = [];

function showStatus(text) {
  status.textContent = text;
}

function rememberToken(value) {
  try {
    if (value) sessionStorage.setItem(storageKey, value);
    else sessionStorage.removeItem(storageKey);
  } catch {
    // Some Outlook hosts disable browser storage.
  }
}

async function request(path, payload) {
  const headers = { Authorization: "Bearer " + token };
  if (payload) headers["Content-Type"] = "application/json";
  const response = await fetch(root + path, {
    method: payload ? "POST" : "GET",
    body: payload ? JSON.stringify(payload) : undefined,
    headers,
    cache: "no-store",
  });
  const result = await response.json().catch(() => ({}));
  if (response.status === 401) {
    token = "";
    rememberToken("");
    access.hidden = false;
    assignment.hidden = true;
    lookup.hidden = true;
  }
  if (!response.ok) {
    throw new Error(typeof result.detail === "string" ? result.detail : "XW-Office ist gerade nicht erreichbar.");
  }
  return result;
}

function sharedMailbox(item) {
  if (!item.getSharedPropertiesAsync) return Promise.resolve([]);
  return new Promise((resolve) => {
    item.getSharedPropertiesAsync((result) => {
      if (result.status !== Office.AsyncResultStatus.Succeeded) {
        resolve([]);
        return;
      }
      resolve([result.value.targetMailbox, result.value.owner]
        .filter(Boolean).map((value) => value.toLowerCase()));
    });
  });
}

function readBody(item) {
  return new Promise((resolve, reject) => {
    const fullBody = Office.MailboxEnums.BodyMode?.FullBody;
    const options = fullBody === undefined ? {} : { bodyMode: fullBody };
    item.body.getAsync(Office.CoercionType.Text, options, (result) => {
      if (result.status === Office.AsyncResultStatus.Succeeded) resolve(result.value || "");
      else reject(new Error("Outlook konnte den Nachrichtentext nicht lesen."));
    });
  });
}

function outlookLink(context, item) {
  try {
    const restId = context.convertToRestId(item.itemId, Office.MailboxEnums.RestVersion.v2_0);
    return "https://outlook.office.com/mail/deeplink/read/" + encodeURIComponent(restId);
  } catch {
    return "";
  }
}

async function readMessage(expectedMailbox) {
  const context = Office.context.mailbox;
  const item = context.item;
  if (!item?.itemId || !item.internetMessageId || !item.dateTimeCreated) {
    throw new Error("Öffne eine empfangene Nachricht in Outlook.");
  }
  const shared = await sharedMailbox(item);
  const account = (context.userProfile?.emailAddress || "").toLowerCase();
  const recipients = [...(item.to || []), ...(item.cc || [])].map((recipient) =>
    (recipient.emailAddress || "").toLowerCase()
  );
  const mailboxMatches = shared.length ? shared.includes(expectedMailbox) :
    account === expectedMailbox || recipients.includes(expectedMailbox);
  if (!mailboxMatches) {
    throw new Error("Öffne die Nachricht im konfigurierten Postfach " + expectedMailbox + ".");
  }
  const body = await readBody(item);
  return {
    item_id: item.itemId,
    thread: body.slice(0, 100000),
    subject: (item.subject || "").slice(0, 512),
    internet_message_id: item.internetMessageId,
    sender: item.from?.emailAddress || "",
    preview: body.slice(0, 1500),
    received_at: new Date(item.dateTimeCreated).toISOString(),
    outlook_url: outlookLink(context, item),
  };
}

async function findOrders(query = "") {
  showStatus("Bestellungen werden gesucht …");
  assignment.hidden = true;
  candidates = await request("/lookup", { subject: message.subject, thread: message.thread, query });
  orders.replaceChildren();
  orders.add(new Option("Bitte auswählen", "", true, true));
  candidates.forEach((entry, index) => {
    const customer = entry.customer_name ? " · " + entry.customer_name : "";
    const invoices = entry.invoice_numbers.length ? " · " + entry.invoice_numbers.join(", ") : "";
    const date = entry.created_at ? " · " + entry.created_at.slice(0, 10) : "";
    orders.add(new Option("#" + entry.wix_number + customer + invoices + date, String(index)));
  });
  if (candidates.length === 1) orders.value = "0";
  assignment.hidden = candidates.length === 0;
  showStatus(
    candidates.length === 0 ? "Keine Bestellung gefunden. Suche nach der Nummer." :
    candidates.length === 1 ? "Bestellung prüfen und bestätigen." : "Mehrere Bestellungen gefunden. Bitte auswählen."
  );
}

async function connect() {
  message = null;
  lookup.hidden = true;
  assignment.hidden = true;
  note.value = "";
  query.value = "";
  showStatus("Kundenmail wird gelesen …");
  const { mailbox } = await request("/mailbox");
  rememberToken(token);
  access.hidden = true;
  message = await readMessage(mailbox);
  try {
    await findOrders();
  } finally {
    lookup.hidden = !token;
  }
}

async function reloadChangedMessage() {
  if (message?.item_id === Office.context.mailbox.item?.itemId) return false;
  await connect();
  return true;
}

function submit(form, operation) {
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = form.querySelector("button");
    if (form.hidden || button.disabled) return;
    button.disabled = true;
    try {
      await operation();
    } catch (error) {
      showStatus(error.message);
    } finally {
      button.disabled = false;
    }
  });
}

submit(access, async () => {
  const input = document.getElementById("token");
  token = input.value.trim();
  input.value = "";
  await connect();
});
submit(lookup, async () => {
  if (await reloadChangedMessage()) return;
  await findOrders(query.value);
});
submit(assignment, async () => {
  if (await reloadChangedMessage()) return;
  const order = candidates[Number(orders.value)];
  if (!orders.value || !order) return;
  const { thread, item_id, ...mail } = message;
  const result = await request("/assign", {
    ...mail,
    wix_number: order.wix_number,
    wix_id: order.wix_id,
    note: note.value,
  });
  assignment.hidden = true;
  lookup.hidden = true;
  showStatus("Bestellung #" + result.wix_number + " zugeordnet. Sobald sie in einem START-Lauf enthalten ist, erscheint der Hinweis dort.");
});

Office.onReady(async ({ host }) => {
  if (host !== Office.HostType.Outlook) {
    showStatus("Öffne dieses Add-in aus einer Nachricht in Outlook.");
    return;
  }
  try {
    token = sessionStorage.getItem(storageKey) || "";
  } catch {
    token = "";
  }
  if (!token) {
    showStatus("Mit XW-Office verbinden.");
    access.hidden = false;
    return;
  }
  try {
    await connect();
  } catch (error) {
    showStatus(error.message);
  }
});
