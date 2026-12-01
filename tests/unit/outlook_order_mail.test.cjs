const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { resolve } = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const script = readFileSync(resolve(__dirname, "../../src/xw_office/web/outlook_order_mail/taskpane.js"), "utf8");
const mailboxAddress = "office@xeisworks.at";

function message(id, text) {
  return {
    itemId: id,
    internetMessageId: "<" + id + "@example.test>",
    dateTimeCreated: new Date("2026-12-01T10:00:00Z"),
    subject: "Rückfrage",
    from: { emailAddress: "kunde@example.test" },
    getSharedPropertiesAsync: (callback) => {
      callback({ status: "succeeded", value: { owner: mailboxAddress } });
    },
    body: {
      getAsync: (_format, options, callback) => {
        assert.equal(options.bodyMode, 0);
        callback({ status: "succeeded", value: text });
      },
    },
  };
}

function harness(initialMessage, lookup) {
  const elements = {};
  const calls = [];
  let ready;
  const mailbox = {
    item: initialMessage,
    userProfile: { emailAddress: "user@example.test" },
    convertToRestId: (id) => id,
  };
  const office = {
    context: { mailbox },
    AsyncResultStatus: { Succeeded: "succeeded" },
    CoercionType: { Text: "text" },
    MailboxEnums: { BodyMode: { FullBody: 0 }, RestVersion: { v2_0: "v2" } },
    HostType: { Outlook: "Outlook" },
    onReady: (callback) => { ready = callback; },
  };
  const context = {
    document: {
      getElementById(id) {
        return elements[id] ||= {
          value: "",
          hidden: id !== "status",
          button: { disabled: false },
          addEventListener(_type, callback) { this.submit = () => callback({ preventDefault() {} }); },
          querySelector() { return this.button; },
          replaceChildren() { this.value = ""; },
          add() {},
        };
      },
    },
    Option: class {},
    Office: office,
    sessionStorage: { getItem: () => "test-session-key", setItem() {} },
    async fetch(path, options) {
      const request = options.body ? JSON.parse(options.body) : null;
      calls.push({ path, request });
      let payload = { mailbox: mailboxAddress };
      if (path.endsWith("/lookup")) payload = await lookup(request);
      if (path.endsWith("/assign")) payload = { wix_number: request.wix_number };
      return { ok: true, status: 200, json: async () => payload };
    },
  };
  for (const id of ["note", "query"]) context.document.getElementById(id);
  vm.runInNewContext(script, context);
  return { elements, mailbox, calls, ready: () => ready({ host: "Outlook" }) };
}

function candidate(number) {
  return { wix_number: number, wix_id: "wix-" + number, invoice_numbers: [] };
}

test("the outlook button searches the quoted thread and asks before assigning multiple candidates", async () => {
  const original = message("a", "Bitte morgen versenden\nVon: Shop\nWix #21427, RE-262434");
  const app = harness(original, () => [candidate("21427"), candidate("21428")]);
  await app.ready();
  assert.match(app.calls[1].request.thread, /Von: Shop/);
  assert.equal(app.elements.orders.value, "");
  assert.match(app.elements.status.textContent, /Mehrere Bestellungen/);
  await app.elements.assignment.submit();
  assert.equal(app.calls.length, 2);

  app.elements.orders.value = "1";
  app.elements.note.value = "Morgen versenden";
  await app.elements.assignment.submit();
  assert.equal(app.calls[2].request.wix_number, "21428");
  assert.equal(app.calls[2].request.note, "Morgen versenden");
  assert.equal(app.calls[2].request.internet_message_id, original.internetMessageId);
  assert.equal(app.calls[2].request.thread, undefined);
});

test("a change of Outlook item requires loading and confirming the new message", async () => {
  const app = harness(message("a", "Wix #21427"), ({ thread }) => [
    candidate(thread.includes("21427") ? "21427" : "21428"),
  ]);
  await app.ready();
  app.elements.note.value = "Für die vorige Bestellung";
  app.mailbox.item = message("b", "Wix #21428");
  await app.elements.assignment.submit();
  assert.equal(app.calls.filter(({ path }) => path.endsWith("/assign")).length, 0);
  assert.equal(app.elements.note.value, "");

  await app.elements.assignment.submit();
  const saved = app.calls.at(-1).request;
  assert.equal(saved.internet_message_id, "<b@example.test>");
  assert.equal(saved.wix_number, "21428");
});
