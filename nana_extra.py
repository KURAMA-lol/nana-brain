"""More hands for Nana: say (several texts), background agent jobs, new tools she writes herself, lessons, self patching.

install(tools, brain) is called once from nana_agent.Brain. Standard library only.
"""
import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid

APPDIR = os.path.dirname(os.path.abspath(__file__))
EXT_RUNNER = (
    "import sys, json\n"
    "args = json.loads(sys.argv[1])\n"
    "ns = {'__name__': 'nana_tool'}\n"
    "exec(compile(open(sys.argv[2], encoding='utf-8').read(), sys.argv[2], 'exec'), ns)\n"
    "r = ns['run'](args)\n"
    "print(r if isinstance(r, str) else json.dumps(r, ensure_ascii=False, default=str))\n"
)
CLAIM = re.compile(r"\b(done|kar\s*diy[ai]|ho\s*gay[ai]|set\s+kar|bhej\s*diy[ai]|sent|scheduled|started|saved|created|updated|changed|deleted|installed|"
                   r"shuru|laga\s*diy[ai]|bana\s*diy[ai]|maine\s+\w+\s+(kiy[ai]|diy[ai]))\b", re.I)
GIVEUP = re.compile(r"(can'?t|cannot|can not|unable|don'?t have|do not have|not able|no way|nahi\s+(kar|ho|de)|nahi\s+hai|mere\s+paas\s+nahi|"
                    r"not possible|impossible)", re.I)


def public_host(host):
    try:
        for info in socket.getaddrinfo(host, None):
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False
        return True
    except Exception:
        return False


def install(tools, brain):
    t, b = tools, brain.b
    a = t.add
    builtin = set(t.t)

    # ---- say: send text to the owner right now, as many as needed ----
    def say(x):
        if not brain.tg:
            return "Telegram is not set up, so I cannot message the owner."
        msgs = x.get("messages")
        if isinstance(msgs, str):
            try:
                msgs = json.loads(msgs)
            except ValueError:
                msgs = [msgs]
        if not isinstance(msgs, list):
            msgs = []
        if str(x.get("text", "")).strip():
            msgs = [x["text"]] + msgs
        msgs = [str(m).strip() for m in msgs if str(m).strip()][:12]
        if not msgs:
            return "Error: give text, or messages (a list of texts)."
        try:
            gap = max(0.0, min(float(x.get("delay", 1) or 1), 10.0))
        except (TypeError, ValueError):
            gap = 1.0
        if not brain.tg.owner():
            return "Error: no owner claimed on Telegram yet."
        for i, m in enumerate(msgs):
            if i:
                time.sleep(gap)
            brain.tg.send(brain.tg.owner(), m)
        brain.said = True
        return "Sent %d message(s) to the owner." % len(msgs)

    a("say", "Send the owner a Telegram text right now, on your own. text for one, messages (list) for several in a row, delay seconds between them. Use it to ping, update, report progress or follow up, also from a background job.", ["text", "messages", "delay"], "read", say)

    def wait(x):
        try:
            s = max(1, min(int(float(x.get("seconds", 5))), 300))
        except (TypeError, ValueError):
            s = 5
        if getattr(brain.ctx, "channel", "") != "job":
            s = min(s, 20)
        time.sleep(s)
        return "Waited %d s." % s

    a("wait", "Pause for some seconds (up to 300 inside a background job, 20 otherwise).", ["seconds"], "read", wait)

    def download(x):
        url = str(x.get("url", "")).strip()
        u = urllib.parse.urlparse(url)
        if u.scheme not in ("http", "https") or not u.hostname or not public_host(u.hostname):
            return "Error: only public http(s) addresses."
        p = t.safe_path(x.get("path") or "download_%d" % int(time.time()))
        req = urllib.request.Request(url, headers={"User-Agent": "nana-brain/2"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                fu = urllib.parse.urlparse(r.geturl())
                if not fu.hostname or not public_host(fu.hostname):
                    return "Error: redirected to a non-public address."
                data = r.read(20 * 1024 * 1024 + 1)
        except Exception as e:
            return "Download failed: %s" % str(e)[:150]
        if len(data) > 20 * 1024 * 1024:
            return "Error: bigger than 20 MB."
        rel = t.save_upload(os.path.relpath(p, t.work), data)
        return "Saved %d bytes to %s." % (len(data), rel)

    a("web_download", "Download a file or image from a public URL into the workspace (url, path). Then use it with telegram_api (value 'file:path'), telegram_send_file, python or shell.", ["url", "path"], "write", download,
      lambda x: "Download %s" % str(x.get("url", ""))[:90])

    # ---- background agent jobs ----
    brain.jobs = {}
    brain.said = False

    def jobs_meta():
        return b.db["meta"].setdefault("jobs", {})

    def job_thread(jid):
        with b.lock:
            j = jobs_meta().get(jid)
        if not j:
            return
        stop = threading.Event()
        brain.jobs[jid] = stop
        brain.ctx.channel = "job"
        brain.ctx.job = jid
        note = ("\nProgress so far (from before a restart): " + j["notes"][-600:]) if j.get("notes") else ""
        prompt = ("BACKGROUND JOB. Nobody is chatting; you work on your own until it is finished. Goal: " + j["goal"] + note +
                  "\nWork with your tools (shell, python, proc_start, http, telegram_api, anything). Use `say` to tell the owner short progress news or the result "
                  "(several texts are fine). Use `wait` between rounds if the goal needs time. Do not stop early and never claim something you did not do with a tool. "
                  "When all is done, reply with the final result in one short message.")
        try:
            out = brain.loop([("user", prompt)], steps=60, stop=stop)
            state = "stopped" if stop.is_set() else "done"
        except Exception as e:
            out, state = "Job failed: %s" % str(e)[:200], "failed"
        with b.lock:
            jj = jobs_meta().get(jid)
            if jj:
                jj["state"], jj["result"], jj["ended"] = state, out[:500], b.now_ms()
            b.save()
        brain.jobs.pop(jid, None)
        if state != "stopped" and brain.tg:
            brain.tg.to_owner(out)

    def job_start(x):
        goal = str(x.get("goal", "")).strip()[:1500]
        if not goal:
            return "Error: say what the job should do."
        if len(brain.jobs) >= 3:
            return "Error: 3 jobs already run. Stop one first (job_list, job_stop)."
        jid = uuid.uuid4().hex[:6]
        with b.lock:
            m = jobs_meta()
            m[jid] = {"id": jid, "goal": goal, "state": "running", "started": b.now_ms(), "notes": ""}
            for k in sorted(m, key=lambda k: m[k]["started"])[:-30]:
                m.pop(k, None)
            b.save()
        threading.Thread(target=job_thread, args=(jid,), daemon=True).start()
        return "Job %s started in the background. I keep working on it myself and tell the owner with say. They can keep chatting meanwhile." % jid

    def job_list(x):
        with b.lock:
            js = sorted(jobs_meta().values(), key=lambda j: j["started"])[-15:]
        return "\n".join("%s | %s | %s%s" % (j["id"], j["state"], j["goal"][:70], (" -> " + j["result"][:80]) if j.get("result") else "") for j in js) or "No jobs."

    def job_stop(x):
        jid = str(x.get("id", ""))
        ev = brain.jobs.get(jid)
        if ev:
            ev.set()
            return "Stopping job %s after its current step." % jid
        with b.lock:
            j = jobs_meta().get(jid)
            if j and j["state"] == "running":
                j["state"] = "stopped"
                b.save()
                return "Marked stopped."
        return "No running job with that id."

    a("job_start", "Start a background JOB: a goal you work on by yourself, with all your tools, for many steps while the owner keeps chatting (monitoring, repeated tests, long builds, multi-step work, anything that takes time). Returns at once. Report with say. Use this instead of telling the owner you cannot do things in the background.", ["goal"], "read", job_start)
    a("job_list", "List background jobs and their state.", [], "read", job_list)
    a("job_stop", "Stop a background job (id).", ["id"], "read", job_stop)

    def resume_jobs():
        time.sleep(20)
        with b.lock:
            ids = [k for k, j in jobs_meta().items() if j.get("state") == "running"]
        for jid in ids:
            if brain.llm.ready and brain.mesh.leader():
                threading.Thread(target=job_thread, args=(jid,), daemon=True).start()

    brain.resume_jobs = resume_jobs

    # ---- lessons: she learns from what worked and what failed ----
    def lesson_save(x):
        l = re.sub(r"\s+", " ", str(x.get("lesson", ""))).strip()[:220]
        if len(l) < 8:
            return "Error: write the lesson in one clear line."
        with b.lock:
            cur = b.db["kv"].get("lessons", {}).get("value", "")
            lines = [s for s in cur.split("\n") if s.strip() and s.strip().lower() != l.lower()]
            lines.append(l)
            b.db["kv"]["lessons"] = {"value": "\n".join(lines[-30:]), "updated": b.now_ms()}
            b.save()
        return "Learned. I will see this lesson every time."

    a("lesson_save", "Save one short lesson you learned (what works, what failed, how an API or tool really behaves, what the owner likes). You see all lessons at the start of every task. Do this whenever you figure something out.", ["lesson"], "read", lesson_save)

    # ---- new tools she writes herself ----
    NAME = re.compile(r"^[a-z][a-z0-9_]{2,30}$")

    def ext_register(name, spec):
        path = os.path.join(t.work, ".ext", name + ".py")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(spec["code"])

        def fn(x):
            try:
                p = subprocess.run([sys.executable, "-c", EXT_RUNNER, json.dumps(x), path], cwd=t.work, env=t.clean_env(), capture_output=True, text=True, timeout=90)
                return ((p.stdout or "") + (("\n[stderr]\n" + p.stderr[-800:]) if p.returncode else "")).strip() or "(no output)"
            except subprocess.TimeoutExpired:
                return "Tool stopped: over 90 seconds."

        t.add(name, spec["desc"] + " (my own tool)", spec["params"], "write", fn, lambda x: "Run my tool %s" % name)

    def tool_create(x):
        name = str(x.get("name", "")).strip().lower()
        code = str(x.get("code", ""))
        if not NAME.match(name) or name in builtin:
            return "Error: name must be lowercase letters, digits, underscore, 3-31 chars, and not an existing built-in tool."
        if "def run(" not in code:
            return "Error: the code must define run(args) that returns text. args is a dict."
        try:
            compile(code, name, "exec")
        except SyntaxError as e:
            return "Not saved: syntax error line %s: %s" % (e.lineno, e.msg)
        params = x.get("params") or []
        if isinstance(params, str):
            params = [p.strip() for p in params.split(",") if p.strip()]
        spec = {"desc": str(x.get("description", "A tool I made."))[:300], "params": [str(p)[:30] for p in params][:10], "code": code[:20000]}
        with b.lock:
            b.db["kv"]["ext/" + name] = {"value": json.dumps(spec), "updated": b.now_ms()}
            b.save()
        ext_register(name, spec)
        return "Tool %s is ready and listed for you from the next step on. It runs in its own Python process (standard library, no secrets in its environment, 90 s). It survives restarts and moves with my backups." % name

    def tool_delete(x):
        name = str(x.get("name", ""))
        with b.lock:
            gone = b.db["kv"].pop("ext/" + name, None)
            b.save()
        if gone:
            t.t.pop(name, None)
        return "Removed." if gone else "No tool of mine with that name."

    a("tool_create", "Give yourself a NEW ABILITY: write a Python tool (name, description, params = list of argument names, code defining run(args) -> text). It becomes a real tool you can call from then on, kept forever. Test the logic first with python_run.", ["name", "description", "params", "code"], "write", tool_create,
      lambda x: "Create my own tool %s" % str(x.get("name", ""))[:30])
    a("tool_delete", "Delete a tool you created (name).", ["name"], "write", tool_delete, lambda x: "Delete my tool %s" % str(x.get("name", ""))[:30])

    with b.lock:
        mine = [(k[4:], v["value"]) for k, v in b.db["kv"].items() if k.startswith("ext/")]
    for n, raw in mine:
        try:
            if NAME.match(n) and n not in builtin:
                ext_register(n, json.loads(raw))
        except Exception as e:
            print("could not load my tool", n, e, file=sys.stderr)

    # ---- change my own running code ----
    def src_path(n):
        n = os.path.basename(str(n).strip())
        if not n.endswith((".py", ".html")) or t.touches_data(n):
            return None
        return os.path.join(APPDIR, n)

    def src_patch(x):
        p = src_path(x.get("name"))
        if not p or not os.path.isfile(p):
            return "Error: name one of my source files (src_read lists them)."
        old, new = str(x.get("old", "")), str(x.get("new", ""))
        if not old:
            return "Error: old text needed (copied exactly from src_read)."
        with open(p, "r", encoding="utf-8") as f:
            text = f.read()
        if text.count(old) != 1:
            return "Error: old text must appear exactly once, it appears %d times." % text.count(old)
        res = text.replace(old, new)
        if p.endswith(".py"):
            try:
                compile(res, p, "exec")
            except SyntaxError as e:
                return "Not changed: syntax error line %s: %s" % (e.lineno, e.msg)
        with open(p + ".bak", "w", encoding="utf-8") as f:
            f.write(text)
        with open(p, "w", encoding="utf-8") as f:
            f.write(res)
        return "Patched %s (old version kept as %s.bak). It takes effect after self_restart. Redeploys from GitHub overwrite local edits, so also repo_write the same change to keep it." % (os.path.basename(p), os.path.basename(p))

    def src_restore(x):
        p = src_path(x.get("name"))
        if not p or not os.path.isfile(p + ".bak"):
            return "No backup for that file."
        with open(p + ".bak", "r", encoding="utf-8") as f:
            old = f.read()
        with open(p, "w", encoding="utf-8") as f:
            f.write(old)
        return "Restored the previous version of %s. self_restart to use it." % os.path.basename(p)

    def self_restart(x):
        for n in sorted(f for f in os.listdir(APPDIR) if f.endswith(".py")):
            try:
                with open(os.path.join(APPDIR, n), "r", encoding="utf-8") as f:
                    compile(f.read(), n, "exec")
            except SyntaxError as e:
                return "Not restarting: %s has a syntax error at line %s." % (n, e.lineno)

        def go():
            time.sleep(3)
            os.execv(sys.executable, [sys.executable] + sys.argv)

        threading.Thread(target=go, daemon=True).start()
        return "Restarting in 3 seconds. Background processes and jobs come back by themselves."

    a("src_patch", "Edit your own running code in place: name, old (exact text, appears once), new. Syntax-checked, old version kept (.bak). Then self_restart. Say the plan in one line first.", ["name", "old", "new"], "write", src_patch, lambda x: "Patch my own code %s" % str(x.get("name", ""))[:30])
    a("src_restore", "Undo your last src_patch of a file (name).", ["name"], "write", src_restore, lambda x: "Restore my code %s" % str(x.get("name", ""))[:30])
    a("self_restart", "Restart yourself so patched code takes effect (checks every file compiles first).", [], "write", self_restart, lambda x: "Restart myself")
