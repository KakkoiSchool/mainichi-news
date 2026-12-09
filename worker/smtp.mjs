import { connect } from "cloudflare:sockets";

const encoder = new TextEncoder();

function base64(value) {
  const bytes = encoder.encode(value);
  let binary = "";
  for (let i = 0; i < bytes.length; i += 8192) {
    binary += String.fromCharCode(...bytes.subarray(i, i + 8192));
  }
  return btoa(binary);
}

export async function sendMail(env, email, subjectText, text) {
  // Keep envelope commands limited to plain mailbox addresses.
  if (!/^[\x21-\x7e]+@[^<>\s]+$/.test(env.SMTP_FROM) || /[<>]/.test(env.SMTP_FROM)) {
    throw new Error("Invalid SMTP_FROM");
  }
  const socket = connect({ hostname: "smtp.gmail.com", port: 465 }, { secureTransport: "on" });
  void socket.closed.catch(() => {});
  // Closing the socket interrupts a stalled read or write.
  const timer = setTimeout(() => { void socket.close().catch(() => {}); }, 12000);
  const reader = socket.readable.getReader();
  const writer = socket.writable.getWriter();
  const decoder = new TextDecoder();
  let buffer = "";

  async function reply(expected) {
    while (true) {
      const end = buffer.indexOf("\r\n");
      if (end === -1) {
        const { done, value } = await reader.read();
        if (done || buffer.length > 8192) throw new Error("Incomplete SMTP reply");
        buffer += decoder.decode(value, { stream: true });
        continue;
      }
      const line = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      if (!line.startsWith(String(expected))) throw new Error("SMTP rejected the request");
      if (line[3] === " ") return;
      if (line[3] !== "-") throw new Error("Invalid SMTP reply");
    }
  }

  async function command(value, expected) {
    await writer.write(encoder.encode(value + "\r\n"));
    await reply(expected);
  }

  const subject = base64(subjectText);
  const content = base64(text.replace(/\r?\n/g, "\r\n")).match(/.{1,76}/g).join("\r\n");
  const message = [
    `From: ${env.SMTP_FROM}`, `To: ${email}`, `Subject: =?UTF-8?B?${subject}?=`,
    `Date: ${new Date().toUTCString()}`, `Message-ID: <${crypto.randomUUID()}@${env.SMTP_FROM.split("@").at(-1)}>`,
    "MIME-Version: 1.0", "Content-Type: text/plain; charset=UTF-8",
    "Content-Transfer-Encoding: base64", "", content, ".",
  ].join("\r\n");

  try {
    await socket.opened;
    await reply(220);
    await command("EHLO mainichi-news.workers.dev", 250);
    await command("AUTH PLAIN " + base64(`\0${env.SMTP_USER}\0${env.SMTP_PASSWORD}`), 235);
    await command(`MAIL FROM:<${env.SMTP_FROM}>`, 250);
    await command(`RCPT TO:<${email}>`, 250);
    await command("DATA", 354);
    await command(message, 250);
  } finally {
    clearTimeout(timer);
    writer.releaseLock();
    reader.releaseLock();
    await socket.close().catch(() => {});
  }
}

export async function sendConfirmation(env, email, action, url, unsubscribeUrl) {
  const label = action === "subscribe" ? "登録" : "解除";
  const footer = unsubscribeUrl ? `\n\n配信解除: ${unsubscribeUrl}` : "";
  await sendMail(env, email, `毎日ニュース 配信${label}の確認`,
    `配信の${label}を確定するには、1時間以内に下のリンクを開いてください。\n` +
    `${url}\n\n心当たりがなければ、このメールを無視してください。${footer}`);
}
