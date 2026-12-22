// Joins the phone and the computer when they are far apart. Both connect out to
// this Worker over HTTPS (WebSocket), so it works on networks that block tunnels.
// It passes on frames that are encrypted end to end (desktop/relay_crypto.py): it
// can't read or change them, and the two sides prove their key to each other.
//
//   /pc          the computer's switchboard line: it sends {"rooms":[…]}, and gets
//                {"open": id} when a phone calls         (needs the token)
//   /pc/<id>     the computer picks up call <id>         (needs the token)
//   /c/<room>    the phone calls. <room> is 128 bits derived from its key.
//                "go" tells it the computer has picked up.
import { DurableObject } from "cloudflare:workers";

const MAX_CALLS = 32;
const text = (body, status) =>
  new Response(body + "\n", { status, headers: { "Content-Type": "text/plain", "Cache-Control": "no-store" } });

export class Switchboard extends DurableObject {
  one(tag) { return this.ctx.getWebSockets(tag).find((ws) => ws.readyState === WebSocket.OPEN); }

  accept(tags, attachment) {
    const [client, server] = Object.values(new WebSocketPair());
    this.ctx.acceptWebSocket(server, tags);
    server.serializeAttachment(attachment);
    return new Response(null, { status: 101, webSocket: client });
  }

  async fetch(request) {
    const [, kind, id] = new URL(request.url).pathname.split("/");
    if (kind === "pc" && !id) {
      for (const old of this.ctx.getWebSockets("pc")) hangUp(old);
      return this.accept(["pc"], { role: "pc", rooms: [] });
    }
    if (kind === "pc") {
      const phone = this.one(`phone:${id}`);
      if (!phone || this.one(`leg:${id}`)) return text("no such call", 404);
      const reply = this.accept([`leg:${id}`], { role: "leg", id });
      phone.send("go");
      return reply;
    }
    const pc = this.one("pc");
    if (!pc || !pc.deserializeAttachment().rooms.includes(id)) return text("the computer is offline", 503);
    if (this.ctx.getWebSockets("phone").length >= MAX_CALLS) return text("too many calls", 429);
    const call = crypto.randomUUID().replaceAll("-", "");
    const reply = this.accept(["phone", `phone:${call}`], { role: "phone", id: call });
    pc.send(JSON.stringify({ open: call }));
    return reply;
  }

  other(ws) {
    const { role, id } = ws.deserializeAttachment();
    return role === "pc" ? null : this.one(role === "phone" ? `leg:${id}` : `phone:${id}`);
  }

  webSocketMessage(ws, message) {
    if (ws.deserializeAttachment().role !== "pc") {
      this.other(ws)?.send(message);
      return;
    }
    try {
      const rooms = JSON.parse(message).rooms.filter((r) => /^[0-9a-f]{32}$/.test(r)).slice(0, 40);
      ws.serializeAttachment({ role: "pc", rooms });
    } catch { /* not a room list */ }
  }

  webSocketClose(ws) { hangUp(this.other(ws)); hangUp(ws); }
  webSocketError(ws) { hangUp(this.other(ws)); }
}

function hangUp(ws) {
  try { ws?.close(1000, "bye"); } catch { /* already closed */ }
}

async function sameToken(given, wanted) {
  const digest = (value) => crypto.subtle.digest("SHA-256", new TextEncoder().encode(value));
  const [a, b] = await Promise.all([digest(given), digest(wanted)]);
  return crypto.subtle.timingSafeEqual(a, b);
}

export default {
  async fetch(request, env) {
    const path = new URL(request.url).pathname;
    if (!/^\/(pc|pc\/[0-9a-f]{32}|c\/[0-9a-f]{32})$/.test(path)) return text("not found", 404);
    if (request.headers.get("Upgrade")?.toLowerCase() !== "websocket") return text("WebSocket only", 426);
    if (path.startsWith("/pc")) {
      const given = (request.headers.get("Authorization") ?? "").replace(/^Bearer /, "");
      if (!env.PC_TOKEN || !(await sameToken(given, env.PC_TOKEN))) return text("no", 403);
    }
    return env.SWITCHBOARD.getByName("main").fetch(request);
  },
};
