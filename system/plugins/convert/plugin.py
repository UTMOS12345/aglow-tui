"""The note converter: a screen, a command, a tool for the agent and a task for the night. The work is done in convert.py."""


def setup(api):
    def start(a):
        import machine

        from . import convert
        n = len(convert.fresh_entries()) + len(convert.queue())
        if not n:
            return f"nothing new in {convert.cc.DROP}"
        machine.detached(convert.COMMAND)
        return f"the converter works on {n} job(s) in the background; a notification comes when drafts are ready (view convert)"

    def make(a):
        from . import conv_output
        return conv_output.make(a["kind"], a["note"])

    def tool(control, a):
        from . import convert
        do = {"start": start, "make": make, "approve": lambda a: convert.approve(a["note"], a.get("folder")),
              "reject": lambda a: convert.reject(a["note"], a.get("reason") or ""), "drop": lambda a: convert.drop(a["note"])}
        said = do[a["action"]](a)
        if a["action"] != "start":
            control.ctx.reload_all()
        return said

    def check(control, a):
        from . import convert
        act = a.get("action")
        if act not in ("start", "approve", "reject", "drop", "make"):
            return "action is start, approve, reject, drop or make"
        if act in ("approve", "reject", "drop"):
            try:
                convert.find_note(a.get("note") or "")
            except convert.cc.Refused as e:
                return str(e)
        if act == "make" and not (a.get("note") and a.get("kind")):
            return "make needs a note and a kind (summary, cards or practice)"

    def describe(a):
        note = f"“{a.get('note')}”"
        return {"start": "convert the drop folder now (uses Qwen and tonight's Claude pages)", "make": f"{a.get('kind')} from {a.get('note')}",
                "approve": f"file the draft {note}" + (f" in {a['folder']}" if a.get("folder") else ""),
                "reject": f"write {note} again: {a.get('reason') or 'no reason'}", "drop": f"throw the draft {note} away (originals stay)"}.get(a.get("action"), "convert")

    def status():
        from . import convert
        return convert.status()

    def waiting(now):
        from . import convert
        n = len(convert.staged())
        return [("drafts", f"{n} converted note{'s wait' if n > 1 else ' waits'} for your OK", "Which converted drafts wait, and is something disputed in them?")] if n else []

    def command(words):
        from . import convert
        return convert.main(words)

    def night(stop, say):
        """Everything in the drop folder; stops between two jobs when the time is up."""
        from . import convert
        done = convert.run_all(log=say, stop=stop, steps=True)
        ready = sum(len(j["notes"]) for j in done if j["status"] == "ready")
        failed = [j for j in done if j["status"] == "failed"]
        short = f"{ready} note(s) ready for your OK" + (f", {len(failed)} job(s) failed" if failed else "")
        return not failed, short if done else "nothing to convert", convert.report(done)

    def tonight(day):
        """Files in the drop folder, jobs that are not finished, and facts that are still open."""
        from . import convert
        if not convert.cc.OPTIONS["auto_night"]:
            return ""
        n = len(convert.fresh_entries()) + len(convert.queue())
        if convert.cc.OPTIONS["fact_checker"] != "claude" or convert.cc.budget_left("web_checks"):
            n += len(convert.rechecks())
        return f"{n} new or unfinished item(s) in 00_Inbox/convert" if n else ""

    def box():
        """Windows: does the closed box hold? Without it no note becomes a PDF and no calculation is checked."""
        import machine
        if machine.WINDOWS:
            import winbox
            try:
                winbox.prove()
            except OSError as e:
                return [str(e)]

    api.check(box)
    api.panel("panel", "ConvertPlate", key="-", aliases=("drafts", "converter", "notes"))
    api.look(status, "convert = converted notes that wait for his OK")
    api.tool(tool, "The note converter. start = convert the files in the drop folder. approve = file a draft (note = title or number from look convert). "
                   "reject = write it again (reason). drop = throw a draft away. make = summary, cards or practice questions from a note (kind).",
             {"action": ["start", "approve", "reject", "drop", "make"], "note": "", "folder": "for approve", "reason": "for reject", "kind": ["summary", "cards", "practice"]},
             level=lambda a: {"make": "do", "approve": "ask"}.get(a.get("action"), "hard"), check=check, describe=describe, wait={"make": "Qwen reads the note, about a minute"})
    api.command(command, "the note converter: photos, PDFs and rough text → notes (aglow convert help)")
    api.night(night, "the note converter on the drop folder", auto=tonight)
    api.signal(waiting)
    api.vault_file("00_Inbox/converted", "a draft of the converter: use convert, or he edits it himself")
    api.vault_file("99_System/Converter rules.md")
