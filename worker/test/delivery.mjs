import assert from "node:assert/strict";
import { createHash, timingSafeEqual } from "node:crypto";
import { readdir, readFile } from "node:fs/promises";
import { DatabaseSync } from "node:sqlite";
import { test } from "node:test";

test("verify registration, request today's digest once, and confirm unsubscribe", async () => {
  const db = new DatabaseSync(":memory:");
  const migrations = new URL("../migrations/", import.meta.url);
  for (const name of (await readdir(migrations)).filter(name => name.endsWith(".sql")).sort()) {
    db.exec(await readFile(new URL(name, migrations), "utf8"));
  }
  const dbBinding = {
    prepare(sql) {
      const query = db.prepare(sql);
      const bind = (...args) => ({
        first: () => query.get(...args),
        all: () => ({ results: query.all(...args) }),
        run: () => ({ meta: query.run(...args) }),
      });
      return { bind, ...bind() };
    },
    batch(queries) {
      db.exec("BEGIN");
      try {
        const result = queries.map(query => query.run());
        db.exec("COMMIT");
        return result;
      } catch (error) {
        db.exec("ROLLBACK");
        throw error;
      }
    },
  };
  const mails = [];
  crypto.subtle.timingSafeEqual = (a, b) => timingSafeEqual(a, b);
  globalThis.captureMail = (...mail) => { mails.push(mail); };
  const worker = await readFile(new URL("../index.mjs", import.meta.url), "utf8");
  const source = worker.replace('import { sendConfirmation, sendMail } from "./smtp.mjs";',
    "const sendConfirmation = globalThis.captureMail, sendMail = globalThis.captureMail;");
  const { default: app } = await import("data:text/javascript;base64," + Buffer.from(source).toString("base64"));

  const origin = "https://news.example.test";
  const email = "student@example.test";
  const key = "test-delivery-key";
  const env = { DB: dbBinding, SUBSCRIPTIONS_READ_TOKEN: key, SUBSCRIPTIONS_ORIGIN: origin };
  function request(path, { method = "GET", content, secret, omitLength } = {}) {
    const headers = { Origin: origin };
    if (secret) headers.Authorization = "Bearer " + key;
    let body;
    if (content) {
      body = method === "PUT" ? JSON.stringify(content) : new URLSearchParams(content).toString();
      if (!omitLength) headers["Content-Length"] = Buffer.byteLength(body);
      headers["Content-Type"] = method === "PUT" ? "application/json" : "application/x-www-form-urlencoded";
    }
    return app.fetch(new Request(origin + path, { method, body, headers }), env);
  }

  assert.equal((await request("/internal/recipients")).status, 404);
  const signup = await request("/request", {
    method: "POST", content: { email, action: "subscribe" }, omitLength: true,
  });
  assert.equal(signup.status, 200);
  assert.equal(signup.headers.get("Referrer-Policy"), "origin");
  assert.match(await signup.text(), /確認メールを確認してください/);
  const verify = new URL(mails[0][3]);
  const token = verify.searchParams.get("token");
  assert.ok(db.prepare("SELECT 1 FROM requests WHERE token_hash = ?").get(
    createHash("sha256").update(token).digest("hex")));
  const day = new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Tokyo" }).format(new Date());
  assert.equal((await request("/internal/digest", {
    method: "PUT", secret: true, content: { day, subject: "Test digest", markdown: "Today's story" },
  })).status, 204);
  assert.equal((await request(verify.pathname + verify.search)).status, 200);
  assert.deepEqual(await (await request("/internal/recipients", { secret: true })).json(), { subscribers: [] });
  const registered = await request("/confirm", { method: "POST", content: { token } });
  const registeredPage = await registered.text();
  assert.match(registeredPage, /登録済み/);
  const newsToken = registeredPage.match(/name="token" value="([a-f0-9]{64})"/)[1];
  const reopenedPage = await (await request(verify.pathname + verify.search)).text();
  assert.match(reopenedPage, /登録済み/);
  assert.ok(reopenedPage.includes(`name="token" value="${newsToken}"`));
  const replayedPage = await (await request("/confirm", { method: "POST", content: { token } })).text();
  assert.match(replayedPage, /登録済み/);
  assert.ok(replayedPage.includes(`name="token" value="${newsToken}"`));
  const canonicalOrigin = env.SUBSCRIPTIONS_ORIGIN;
  delete env.SUBSCRIPTIONS_ORIGIN;
  assert.equal((await request("/today", { method: "POST", content: { token: newsToken } })).status, 503);
  env.SUBSCRIPTIONS_ORIGIN = "https://other.example.test";
  assert.equal((await request("/today", { method: "POST", content: { token: newsToken } })).status, 503);
  assert.equal(mails.length, 1);
  env.SUBSCRIPTIONS_ORIGIN = canonicalOrigin;
  assert.equal((await request("/today", { method: "POST", content: { token: newsToken } })).status, 200);
  const [, recipient, subject, body] = mails[1];
  assert.equal(recipient, email);
  assert.equal(subject, "Test digest");
  assert.match(body, /Today's story/);
  await request("/today", { method: "POST", content: { token: newsToken } });
  assert.equal(mails.length, 2);

  const { subscribers: [{ token: unsubscribe }] } = await (await request("/internal/recipients", { secret: true })).json();
  assert.ok(body.endsWith("/unsubscribe?token=" + unsubscribe));
  assert.match(await (await request("/unsubscribe?token=" + unsubscribe)).text(), /解除を確定する/);
  assert.equal((await (await request("/internal/recipients", { secret: true })).json()).subscribers.length, 1);
  await request("/unsubscribe", { method: "POST", content: { token: unsubscribe } });
  assert.deepEqual(await (await request("/internal/recipients", { secret: true })).json(), { subscribers: [] });
  assert.equal((await request("/today", { method: "POST", content: { token: newsToken } })).status, 404);
  assert.equal((await request(verify.pathname + verify.search)).status, 400);

  assert.equal((await request("/request", { method: "POST", content: { email, action: "subscribe" } })).status, 200);
  const renewed = new URL(mails.at(-1)[3]);
  const renewedToken = renewed.searchParams.get("token");
  assert.notEqual(renewedToken, token);
  assert.equal((await request(renewed.pathname + renewed.search)).status, 200);
  const renewedPage = await (await request("/confirm", {
    method: "POST", content: { token: renewedToken },
  })).text();
  const renewedNewsToken = renewedPage.match(/name="token" value="([a-f0-9]{64})"/)[1];
  assert.notEqual(renewedNewsToken, newsToken);
  assert.equal((await request(verify.pathname + verify.search)).status, 400);
  assert.equal((await request("/today", { method: "POST", content: { token: newsToken } })).status, 404);
  assert.equal((await request("/today", { method: "POST", content: { token: renewedNewsToken } })).status, 200);
});
