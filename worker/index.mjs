import { sendConfirmation, sendMail } from "./smtp.mjs";

const actions = { subscribe: "登録", unsubscribe: "解除" };
const tokenPattern = /^[a-f0-9]{64}$/;
const emailPattern = /^[a-z0-9!#$%&'*+/=?^`{|}~._-]+@[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/i;
const headers = {
  "Cache-Control": "no-store",
  "Referrer-Policy": "origin",
  "X-Content-Type-Options": "nosniff",
  "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
};

const form = `<p>島根・松江のニュースを毎朝メールでお届けします。</p>
<form action="/request" method="post">
<label for="email">メールアドレス</label>
<input type="email" id="email" name="email" maxlength="254" required autocomplete="email">
<button name="action" value="subscribe">登録する</button>
<button name="action" value="unsubscribe">解除する</button>
</form><p>確認メールのリンクから手続きを確定してください。</p>`;

function page(content, status = 200, nonce = "") {
  const policy = headers["Content-Security-Policy"] + (nonce ? `; script-src 'nonce-${nonce}'` : "");
  return new Response(`<!doctype html><html lang="ja"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>毎日ニュース｜メール配信</title>
<style>
body{margin:0;padding:clamp(2rem,9vw,6rem) 1rem;font:1rem/1.7 system-ui,sans-serif;color:#172f2a;background:#eff5f3}
main{box-sizing:border-box;max-width:36rem;margin:auto;padding:clamp(1.5rem,6vw,3rem);background:#fff;border:1px solid #c6d8d1;border-radius:1rem}
h1{margin:0;color:#13483b;line-height:1.2}label{font-weight:650}
input,button{box-sizing:border-box;font:inherit;padding:.6rem 1rem;border-radius:.4rem}
input{display:block;width:100%;margin:.4rem 0 1rem;border:1px solid #53716b}
button{margin:.25rem .4rem .25rem 0;color:white;background:#17564a;border:1px solid #17564a;cursor:pointer}
button[value=unsubscribe]{color:#17564a;background:white}a{color:#17564a}
</style><main><h1>毎日ニュース</h1>${content}</main></html>`, {
    status, headers: {
      ...headers, "Content-Type": "text/html; charset=utf-8", "Content-Security-Policy": policy,
    },
  });
}

function hex(bytes) {
  return Array.from(bytes, byte => byte.toString(16).padStart(2, "0")).join("");
}

async function hash(value) {
  return new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value)));
}

async function readForm(request, origin) {
  if (request.headers.get("Origin") !== origin ||
      request.headers.get("Content-Type")?.split(";")[0] !== "application/x-www-form-urlencoded" ||
      !request.body) return new URLSearchParams();
  const reader = request.body.getReader();
  const decoder = new TextDecoder();
  let length = 0;
  let body = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) return new URLSearchParams(body + decoder.decode());
    length += value.byteLength;
    if (length > 2048) {
      await reader.cancel();
      return new URLSearchParams();
    }
    body += decoder.decode(value, { stream: true });
  }
}

function today() {
  return new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Tokyo" }).format(new Date());
}

function actionForm(path, token, label) {
  return `<form method="post" action="${path}"><input type="hidden" name="token" value="${token}">
<button>${label}</button></form>`;
}

function registeredPage(newsToken) {
  return page('<p>登録済みです。</p>' +
    actionForm("/today", newsToken, "今日のニュースを受け取る"));
}

function canonicalOrigin(env, url) {
  const origin = env.SUBSCRIPTIONS_ORIGIN;
  return typeof origin === "string" && origin.startsWith("https://") && origin === url.origin
    ? origin : null;
}

async function handle(request, env) {
  const url = new URL(request.url);
  if (request.method === "GET" && url.pathname === "/") return page(form);
  const now = Math.floor(Date.now() / 1000);

  if (url.pathname.startsWith("/internal/")) {
    const supplied = request.headers.get("Authorization") ?? "";
    if (!env.SUBSCRIPTIONS_READ_TOKEN || !crypto.subtle.timingSafeEqual(
      await hash(supplied), await hash(`Bearer ${env.SUBSCRIPTIONS_READ_TOKEN}`),
    )) return new Response(null, { status: 404, headers });
    if (request.method === "GET" && url.pathname === "/internal/recipients") {
      const { results } = await env.DB.prepare(
        "SELECT email, unsubscribe_token AS token FROM subscribers ORDER BY email",
      ).all();
      return Response.json({ subscribers: results }, { headers });
    }
    if (request.method === "PUT" && url.pathname === "/internal/digest") {
      const size = Number(request.headers.get("Content-Length"));
      if (!(size > 0 && size <= 400000)) {
        return new Response(null, { status: 413, headers });
      }
      const { day, subject, markdown } = await request.json();
      if (day !== today() || typeof subject !== "string" || !subject ||
          typeof markdown !== "string" || !markdown || markdown.length > 100000) {
        return new Response(null, { status: 400, headers });
      }
      await env.DB.prepare(`INSERT INTO daily_digest VALUES (1,?,?,?)
        ON CONFLICT(id) DO UPDATE SET day=excluded.day, subject=excluded.subject,
          markdown=excluded.markdown`).bind(day, subject, markdown).run();
      return new Response(null, { status: 204, headers });
    }
    return new Response(null, { status: 404, headers });
  }

  if (url.pathname === "/unsubscribe" && ["GET", "POST"].includes(request.method)) {
    const parameters = request.method === "GET" ? url.searchParams : await readForm(request, url.origin);
    const token = parameters.get("token") ?? "";
    if (!tokenPattern.test(token)) return page('<p>リンクは無効です。</p>', 400);
    if (request.method === "GET") {
      const subscriber = await env.DB.prepare("SELECT 1 FROM subscribers WHERE unsubscribe_token = ?")
        .bind(token).first();
      if (subscriber) return page('<p>毎日ニュースの配信を解除します。</p>' +
        actionForm("/unsubscribe", token, "配信解除を確定する"));
      return page('<p>配信はすでに解除されています。</p>');
    }
    await env.DB.batch([
      env.DB.prepare(`UPDATE requests SET status = 'closed' WHERE status = 'pending'
        AND email IN (SELECT email FROM subscribers WHERE unsubscribe_token = ?)`).bind(token),
      env.DB.prepare(`DELETE FROM requested_delivery WHERE news_token IN
        (SELECT news_token FROM subscribers WHERE unsubscribe_token = ?)`).bind(token),
      env.DB.prepare("DELETE FROM subscribers WHERE unsubscribe_token = ?").bind(token),
    ]);
    return page('<p>配信を解除しました。</p><a href="/">配信ページへ</a>');
  }

  if (url.pathname === "/today" && request.method === "POST") {
    const token = (await readForm(request, url.origin)).get("token") ?? "";
    if (!tokenPattern.test(token)) return page('<p>リンクは無効です。</p>', 400);
    const subscriber = await env.DB.prepare("SELECT email, unsubscribe_token FROM subscribers WHERE news_token = ?")
      .bind(token).first();
    if (!subscriber) return page('<p>配信ページから登録してください。</p><a href="/">配信ページへ</a>', 404);
    const origin = canonicalOrigin(env, url);
    if (!origin) return page('<p>現在サービスを利用できません。</p>', 503);
    const day = today();
    const digest = await env.DB.prepare("SELECT subject, markdown FROM daily_digest WHERE day = ?")
      .bind(day).first();
    const retry = actionForm("/today", token, "今日のニュースを受け取る");
    if (!digest) return page('<p>今日のニュースはまだ準備中です。朝の配信後にもう一度お試しください。</p>' + retry);
    const claimed = await env.DB.prepare(`INSERT INTO requested_delivery VALUES (?,?)
      ON CONFLICT(news_token) DO UPDATE SET day=excluded.day WHERE day != excluded.day RETURNING day`)
      .bind(token, day).first();
    if (!claimed) return page('<p>今日のニュースはすでにリクエスト済みです。</p>');
    try {
      await sendMail(env, subscriber.email, digest.subject,
        `${digest.markdown}\n\n配信解除: ${origin}/unsubscribe?token=${subscriber.unsubscribe_token}`);
    } catch {
      await env.DB.prepare("DELETE FROM requested_delivery WHERE news_token = ? AND day = ?").bind(token, day).run();
      return page('<p>メールを送信できませんでした。</p>' + retry, 503);
    }
    return page('<p>今日のニュースをメールで送信しました。</p>');
  }

  if (request.method === "POST" && url.pathname === "/request") {
    const values = await readForm(request, url.origin);
    const email = (values.get("email") ?? "").trim();
    const action = values.get("action");
    const local = email.split("@")[0];
    if (email.length > 254 || local.length > 64 || local.startsWith(".") ||
        local.endsWith(".") || local.includes("..") || !emailPattern.test(email) ||
        !Object.hasOwn(actions, action)) {
      return page('<p>入力を確認してください。</p><a href="/">戻る</a>', 400);
    }
    const address = email.slice(0, local.length + 1) + email.slice(local.length + 1).toLowerCase();
    const token = hex(crypto.getRandomValues(new Uint8Array(32)));
    const digest = hex(await hash(token));
    const insert = env.DB.prepare(`INSERT INTO requests(token_hash,email,action,expires)
      SELECT ?,?,?,? WHERE
      (SELECT count(*) FROM requests WHERE expires > ?) < 60 AND
      NOT EXISTS (SELECT 1 FROM requests WHERE email = ? AND action = ?
        AND status = 'pending' AND expires > ?)`)
      .bind(digest, address, action, now + 3600, now, address, action, now + 3300);
    const [, result] = await env.DB.batch([
      env.DB.prepare("DELETE FROM requests WHERE expires <= ?").bind(now), insert,
    ]);
    if (result.meta.changes) {
      const origin = canonicalOrigin(env, url);
      try {
        if (!origin) {
          throw new Error("Missing canonical origin");
        }
        const current = await env.DB.prepare("SELECT unsubscribe_token FROM subscribers WHERE email = ?")
          .bind(address).first();
        const unsubscribe = current
          ? `${origin}/unsubscribe?token=${current.unsubscribe_token}`
          : `${origin}/`;
        await sendConfirmation(env, address, action, `${origin}/confirm?token=${token}`, unsubscribe);
      } catch {
        await env.DB.prepare("UPDATE requests SET status = 'closed' WHERE token_hash = ?")
          .bind(digest).run();
        return page('<p>確認メールを送信できませんでした。時間をおいて再試行してください。</p>', 503);
      }
    }
    return page('<p>確認メールを確認してください。届いたメールのリンクを開くと手続きが完了します。</p>');
  }

  if (url.pathname === "/confirm" && ["GET", "POST"].includes(request.method)) {
    const values = request.method === "GET" ? url.searchParams : await readForm(request, url.origin);
    const token = values.get("token") ?? "";
    if (tokenPattern.test(token)) {
      const digest = hex(await hash(token));
      if (request.method === "GET") {
        const pending = await env.DB.prepare(
          "SELECT action FROM requests WHERE token_hash = ? AND status = 'pending' AND expires > ?",
        ).bind(digest, now).first();
        if (pending) {
          const confirmation = `<p>配信の${actions[pending.action]}を確定します。</p>` +
            actionForm("/confirm", token, "手続きを確定する");
          if (pending.action === "unsubscribe") return page(confirmation);
          // A link preview performing a plain GET cannot change subscription state.
          const nonce = crypto.randomUUID();
          return page(confirmation +
            `<script nonce="${nonce}">document.querySelector("form").requestSubmit();</script>`,
            200, nonce);
        }
        const settled = await env.DB.prepare(`SELECT action, news_token FROM requests
          WHERE token_hash = ? AND status = 'confirmed' AND expires > ?`).bind(digest, now).first();
        if (settled?.action === "subscribe" && settled.news_token) {
          const subscriber = await env.DB.prepare(
            "SELECT news_token FROM subscribers WHERE news_token = ?",
          ).bind(settled.news_token).first();
          if (subscriber) return registeredPage(subscriber.news_token);
        }
        if (settled?.action === "unsubscribe") {
          return page('<p>配信は解除されています。</p><a href="/">配信ページへ</a>');
        }
      } else {
        const confirmed = await env.DB.prepare(`UPDATE requests SET status = 'confirmed'
          WHERE token_hash = ? AND status = 'pending' AND expires > ? RETURNING action, email`)
          .bind(digest, now).first();
        if (confirmed?.action === "subscribe") {
          const subscriber = await env.DB.prepare("SELECT news_token FROM subscribers WHERE email = ?")
            .bind(confirmed.email).first();
          if (subscriber) return registeredPage(subscriber.news_token);
        }
        if (confirmed) return page('<p>配信を解除しました。</p><a href="/">配信ページへ</a>');
        const settled = await env.DB.prepare(`SELECT action, news_token FROM requests
          WHERE token_hash = ? AND status = 'confirmed' AND expires > ?`).bind(digest, now).first();
        if (settled?.action === "subscribe" && settled.news_token) {
          const subscriber = await env.DB.prepare(
            "SELECT news_token FROM subscribers WHERE news_token = ?",
          ).bind(settled.news_token).first();
          if (subscriber) return registeredPage(subscriber.news_token);
        }
      }
    }
    return page('<p>リンクは無効か、期限切れです。</p><a href="/">もう一度手続きする</a>', 400);
  }
  return page('<p>ページが見つかりません。</p><a href="/">配信ページへ</a>', 404);
}

export default {
  async fetch(request, env) {
    try {
      return await handle(request, env);
    } catch {
      return page("<p>現在サービスを利用できません。</p>", 503);
    }
  },
};
