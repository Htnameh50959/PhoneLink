// Remembers where a computer's tunnel is now, so its phone can find it again
// after the address changes. The records are encrypted by the computer
// (desktop/relay_crypto.py, seal_lookup): this Worker can't read them.
//
//   PUT /a/<id>   Authorization: Bearer <PUBLISH_TOKEN>   the computer
//   GET /a/<id>                                           the phone
//
// <id> is 128 bits derived from the phone's key, so it can't be guessed.
import { DurableObject } from "cloudflare:workers";

const MAX_BYTES = 2048;

export class Address extends DurableObject {
  async put(blob) { await this.ctx.storage.put("blob", blob); }
  async get() { return (await this.ctx.storage.get("blob")) ?? null; }
}

async function sameToken(given, wanted) {
  const digest = (text) => crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  const [a, b] = await Promise.all([digest(given), digest(wanted)]);
  return crypto.subtle.timingSafeEqual(a, b);
}

const reply = (body, status = 200) =>
  new Response(body, { status, headers: { "Content-Type": "text/plain", "Cache-Control": "no-store" } });

export default {
  async fetch(request, env) {
    const match = /^\/a\/([0-9a-f]{32})$/.exec(new URL(request.url).pathname);
    if (!match) return reply("not found\n", 404);
    if (request.method === "PUT") {
      const given = (request.headers.get("Authorization") ?? "").replace(/^Bearer /, "");
      if (!env.PUBLISH_TOKEN || !(await sameToken(given, env.PUBLISH_TOKEN))) return reply("no\n", 403);
      if (Number(request.headers.get("Content-Length") ?? MAX_BYTES + 1) > MAX_BYTES) return reply("too big\n", 413);
      const blob = await request.text();
      if (!/^[A-Za-z0-9+/=]+$/.test(blob)) return reply("bad record\n", 400);
      await env.ADDRESS.getByName(match[1]).put(blob);
      return reply("ok\n");
    }
    if (request.method !== "GET") return reply("not allowed\n", 405);
    const blob = await env.ADDRESS.getByName(match[1]).get();
    return blob ? reply(blob) : reply("not found\n", 404);
  },
};
