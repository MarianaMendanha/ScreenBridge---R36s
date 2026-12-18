// Telegram bot for ScreenBridge invitations: a thin client of the Bot API.
// The token lives only in the Worker's secret TELEGRAM_BOT_TOKEN; nothing here logs it.

const API = "https://api.telegram.org/bot";

export const BOT_TEXT = {
  name: "ScreenBridge",
  description:
    "Este bot manda para você os convites dos seus amigos do ScreenBridge para jogar no R36S. " +
    "Para ligar, abra no console a aba Amigos, escolha Avisos no Telegram e use o link que aparece lá. " +
    "Mande uma foto aqui para ela virar a sua foto de perfil no ScreenBridge. Para desligar, mande /parar.",
  short: "Avisa quando um amigo te chama para jogar no R36S.",
  commands: [
    { command: "start", description: "Ligar os avisos (com o link do console)" },
    { command: "parar", description: "Desligar os avisos" },
    { command: "ajuda", description: "Como funciona" },
  ],
};

export class Telegram {
  /** invites: send invitations to linked chats (off until that design is settled) */
  constructor(token, fetchImpl = (...a) => fetch(...a), invites = false) {
    this.token = token;
    this.fetch = fetchImpl;
    this.username = "";
    this.invites = invites;
  }

  async api(method, params = {}) {
    const r = await this.fetch(API + this.token + "/" + method, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(params),
    });
    const j = await r.json().catch(() => ({}));
    if (!j.ok) throw new Error(`telegram ${method}: ${j.description || r.status}`);
    return j.result;
  }

  async botName() {
    if (!this.username) this.username = (await this.api("getMe")).username || "";
    return this.username;
  }

  async linkUrl(code) {
    return `https://t.me/${await this.botName()}?start=${code}`;
  }

  /** buttons: [[{text, data}]] */
  async send(chat, text, buttons) {
    const params = { chat_id: chat, text };
    if (buttons) params.reply_markup = { inline_keyboard: buttons.map((row) => row.map((b) => ({ text: b.text, callback_data: b.data }))) };
    return this.api("sendMessage", params);
  }

  /** A file someone sent (a photo): its bytes, at most `max`. */
  async download(fileId, max) {
    const f = await this.api("getFile", { file_id: fileId });
    if (!f.file_path || (f.file_size && f.file_size > max)) throw new Error("file too big");
    const r = await this.fetch(`https://api.telegram.org/file/bot${this.token}/${f.file_path}`);
    const b = new Uint8Array(await r.arrayBuffer());
    if (!r.ok || b.length > max) throw new Error("download failed");
    return b;
  }

  async answerButton(id, text) {
    try { await this.api("answerCallbackQuery", { callback_query_id: id, text: text || "" }); } catch {}
  }

  async dropButtons(chat, messageId) {
    try { await this.api("editMessageReplyMarkup", { chat_id: chat, message_id: messageId, reply_markup: { inline_keyboard: [] } }); } catch {}
  }

  /** Webhook, commands and descriptions. secret: what Telegram sends back in the header. */
  async setup(hookUrl, secret) {
    await this.api("setWebhook", { url: hookUrl, secret_token: secret, allowed_updates: ["message", "callback_query"] });
    try { await this.api("setMyName", { name: BOT_TEXT.name }); } catch {}  // rate-limited: not fatal
    await this.api("setMyCommands", { commands: BOT_TEXT.commands }); 
    await this.api("setMyDescription", { description: BOT_TEXT.description });
    await this.api("setMyShortDescription", { short_description: BOT_TEXT.short });
  }
}

/** What the bot looks like now, without anything secret (for GET /tg/status). */
export async function botStatus(tg) {
  const me = await tg.api("getMe");
  const hook = await tg.api("getWebhookInfo");
  const cmds = await tg.api("getMyCommands");
  const name = await tg.api("getMyName").catch(() => ({}));
  return {
    username: me.username, name: name.name || me.first_name,
    webhook: hook.url || "", pending: hook.pending_update_count || 0, last_error: hook.last_error_message || "",
    commands: cmds.map((c) => "/" + c.command),
  };
}

/** The webhook's secret header: derived from the token, so there is no second secret to keep. */
export async function hookSecret(token) {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode("sb-hook:" + token));
  return [...new Uint8Array(d)].map((x) => x.toString(16).padStart(2, "0")).join("").slice(0, 48);
}
