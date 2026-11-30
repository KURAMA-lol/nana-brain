"""Nana's body: several brain servers (Altare, Render, anything that runs python) that act as one.

Every node has the same BRAIN_TOKEN. They ping each other, the healthiest node with the lowest BRAIN_PRIORITY number is the leader, and only the
leader talks on Telegram, runs tasks and goals, and answers the app. The leader copies its state to the others, and (if a GitHub token is
available) to a private backup repo, so a node that dies or wipes its disk costs nothing.

Env: BRAIN_NAME, BRAIN_PRIORITY (lower wins, default 10), BRAIN_URL (this node's public address), BRAIN_PEERS (comma separated addresses),
GITHUB_TOKEN + BACKUP_REPO (owner/name of a private repo) for the backup.
"""
import json
import os
import socket
import sys
import threading
import time

from nana_llm import http_json

KEEP_META = ("persona", "goals", "owner", "chat", "autonomy_until", "freedom", "tg_offset", "trusted_hosts", "backup_repo")
TICK = 20
SYNC_EVERY = 3      # ticks (1 min)
BACKUP_EVERY = 90   # ticks (30 min)


class Mesh:
    def __init__(self, b, brain):
        self.b, self.brain = b, brain
        self.name = (os.environ.get("BRAIN_NAME") or socket.gethostname() or "node")[:30]
        try:
            self.prio = int(os.environ.get("BRAIN_PRIORITY", "10"))
        except ValueError:
            self.prio = 10
        self.url = os.environ.get("BRAIN_URL", "").strip().rstrip("/")
        self.health = {}
        self.ticks = 0
        self._leader = not self.peers()
        self.since = time.time()
        self.last_sync = 0
        self.last_backup = ""

    # ---- peers ----
    def token(self):
        return os.environ.get("BRAIN_TOKEN", "")

    def hdr(self):
        return {"Authorization": "Bearer " + self.token()}

    def peers(self):
        urls = [u.strip().rstrip("/") for u in os.environ.get("BRAIN_PEERS", "").split(",") if u.strip()]
        with self.b.lock:
            for p in self.b.db["meta"].get("peers", []):
                u = str(p.get("url", "")).strip().rstrip("/")
                if u and u not in urls:
                    urls.append(u)
        return [u for u in urls if u != self.url]

    def add_peer(self, url, name=""):
        url = str(url).strip().rstrip("/")
        if not url.startswith(("http://", "https://")):
            return "Error: the address must start with http:// or https://"
        if url == self.url:
            return "That is this node itself."
        with self.b.lock:
            l = self.b.db["meta"].setdefault("peers", [])
            if any(p.get("url") == url for p in l):
                return "Already a peer."
            l.append({"url": url, "name": str(name)[:30]})
            self.b.save()
        return "Peer added. It must use the same BRAIN_TOKEN. I will check it within %d seconds." % TICK

    def remove_peer(self, url):
        url = str(url).strip().rstrip("/")
        with self.b.lock:
            l = self.b.db["meta"].get("peers", [])
            n = len(l)
            self.b.db["meta"]["peers"] = [p for p in l if p.get("url") != url]
            self.b.save()
        self.health.pop(url, None)
        return "Peer removed." if n != len(self.b.db["meta"]["peers"]) else "No such peer in the saved list (peers from BRAIN_PEERS must be removed from the environment)."

    def leader(self):
        return self._leader

    def info(self):
        return {"node": self.name, "priority": self.prio, "leader": self._leader, "url": self.url}

    def status(self):
        rows = ["This node: %s (priority %d) is %s%s" % (self.name, self.prio, "the LEADER" if self._leader else "a follower", (", " + self.url) if self.url else ", no BRAIN_URL set")]
        for u in self.peers():
            h = self.health.get(u)
            if not h:
                rows.append("%s: not checked yet" % u)
                continue
            i = h["info"]
            rows.append("%s: %s%s" % (u, "up" if h["ok"] else "DOWN (%d fails)" % h["fails"],
                                      (" as %s, priority %s%s" % (i.get("node", "?"), i.get("priority", "?"), ", leader" if i.get("leader") else "")) if h["ok"] else ""))
        return "\n".join(rows)

    # ---- state copy ----
    def snapshot(self, vault=False):
        with self.b.lock:
            m = self.b.db["meta"]
            s = {"kv": dict(self.b.db["kv"]), "tasks": dict(self.b.db["tasks"]), "history": list(self.b.db["history"][-50:]),
                 "meta": {k: m[k] for k in KEEP_META if k in m}, "ts": self.b.now_ms(), "from": self.name}
            if vault and m.get("vault"):
                s["vault"] = dict(m["vault"])
        return s

    def accept(self, s, force=False):
        if self._leader and not force:
            return False
        if not isinstance(s, dict):
            return False
        with self.b.lock:
            if isinstance(s.get("kv"), dict):
                self.b.db["kv"] = s["kv"]
            if isinstance(s.get("tasks"), dict):
                self.b.db["tasks"] = s["tasks"]
            if isinstance(s.get("history"), list):
                self.b.db["history"] = s["history"][-50:]
            m = self.b.db["meta"]
            for k, v in (s.get("meta") or {}).items():
                if k in KEEP_META:
                    m[k] = v
            if isinstance(s.get("vault"), dict):
                m.setdefault("vault", {}).update(s["vault"])
            self.b.save()
        return True

    def fresh(self):
        with self.b.lock:
            m = self.b.db["meta"]
            return not self.b.db["kv"] and not self.b.db["tasks"] and not m.get("owner")

    # ---- loop ----
    def ping(self, u):
        c, t = http_json("GET", u + "/v1/ping", self.hdr(), None, 8)
        try:
            j = json.loads(t)
        except ValueError:
            j = {}
        return c == 200 and bool(j.get("ok")), j

    def say(self, text):
        try:
            if self.brain.tg and self._leader:
                self.brain.tg.to_owner(text)
        except Exception:
            pass

    def tick(self):
        self.ticks += 1
        peers = self.peers()
        for u in peers:
            h = self.health.setdefault(u, {"ok": False, "fails": 0, "info": {}, "last_ok": 0, "seen": False})
            ok, j = self.ping(u)
            ok = ok and j.get("agent") is not False
            was = h["ok"]
            if ok:
                h.update(ok=True, fails=0, info=j, last_ok=time.time(), seen=True)
                if not was and h["seen"] and self.ticks > 2:
                    self.say("Brain %s is back." % (j.get("node") or u))
            else:
                h["fails"] += 1
                if h["fails"] >= 2:
                    if was:
                        self.say("Brain %s is down." % (h["info"].get("node") or u))
                    h["ok"] = False
        cands = [(self.prio, self.name, "")]
        for u in peers:
            h = self.health.get(u)
            if h and h["ok"]:
                cands.append((int(h["info"].get("priority", 10) or 10), str(h["info"].get("node", u)), u))
        win = min(cands)
        want = win[2] == ""
        if want and not self._leader:
            for u in peers:
                h = self.health.get(u)
                if h and h["ok"] and h["info"].get("leader"):
                    self.pull(u)
            self._leader = True
            self.since = time.time()
            if len(peers) and self.ticks > 1:
                self.say("I am now running from %s." % self.name)
        elif not want and self._leader:
            self._leader = False
            self.since = time.time()
            print("mesh: stepping down for", win[1], file=sys.stderr)
        if self._leader and peers and self.ticks % SYNC_EVERY == 0:
            self.push_all()
        if self._leader and self.ticks % BACKUP_EVERY == 0:
            self.backup_push()

    def pull(self, u):
        c, t = http_json("GET", u + "/v1/export", self.hdr(), None, 30)
        if c == 200:
            try:
                self.accept(json.loads(t), force=True)
                print("mesh: pulled state from", u, file=sys.stderr)
            except ValueError:
                pass

    def push_all(self):
        for u in self.peers():
            h = self.health.get(u)
            if not h or not h["ok"]:
                continue
            snap = self.snapshot(vault=u.startswith("https://") and (not self.url or self.url.startswith("https://")))
            http_json("POST", u + "/v1/import", self.hdr(), snap, 30)
        self.last_sync = time.time()

    # ---- backup repo ----
    def backup_repo(self):
        with self.b.lock:
            r = self.b.db["meta"].get("backup_repo", "")
        return r or os.environ.get("BACKUP_REPO", "").strip()

    def backup_push(self):
        repo = self.backup_repo()
        if not repo:
            return "No backup repo set (backup_setup, or BACKUP_REPO in the environment)."
        t = self.brain.tools
        try:
            data = json.dumps(self.snapshot(False), indent=0).encode("utf-8")
            c, j = t.gh_put(repo, "state.json", data, "Nana state %s" % time.strftime("%Y-%m-%d %H:%M", time.gmtime()))
        except Exception as e:
            return "Backup failed: %s" % str(e)[:150]
        if c in (200, 201):
            self.last_backup = time.strftime("%H:%M", time.gmtime())
            return "Backed up to %s." % repo
        return "Backup failed (HTTP %s): %s" % (c, str((j or {}).get("message", ""))[:120])

    def restore_backup(self):
        repo = self.backup_repo()
        if not repo:
            return False
        try:
            c, j = self.brain.tools.gh("GET", "/repos/%s/contents/state.json" % repo)
            if c != 200:
                return False
            import base64
            return self.accept(json.loads(base64.b64decode(j["content"]).decode("utf-8")), force=True)
        except Exception as e:
            print("mesh: restore failed:", e, file=sys.stderr)
            return False

    def run(self):
        time.sleep(3)
        first = True
        while True:
            try:
                self.tick()
                if first:
                    first = False
                    if self.fresh() and not any(self.health.get(u, {}).get("ok") for u in self.peers()):
                        if self.restore_backup():
                            print("mesh: restored state from the backup repo", file=sys.stderr)
            except Exception as e:
                print("mesh error:", e, file=sys.stderr)
            time.sleep(TICK)
