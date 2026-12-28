"""IB Diploma: a screen, the agent's knowledge about marks and tasks, and lines in the daily note."""

import aglow

from . import school


def setup(api):
    s = school.School(api.path("plan"), api.path("tasks"), api.path("sync"), api.state)

    def look():
        ib = s.read()
        if ib is None:
            return "IB data not found"
        old = f"\n({len(ib['old'])} tasks that are late for more than {school.LATE_DAYS} days were dropped by him on purpose: never bring them up)" if ib["old"] else ""
        return "\n".join(school.render(ib, limit=15)) + "\nNext: " + school.next_line(ib) + old

    def sync(control, value):
        ok, said = s.sync(control.cancelled)
        control.ctx.reload_all()
        return f"{said}\n\n{look()}" if ok else said

    def task(day):
        ib = s.read(day)
        return school.next_line(ib) if ib else "IB data not found"

    def soon(now):
        rows = [r for r in (s.read(now.date()) or {}).get("coming", []) if r["days"] <= 3][:2]
        return [(r["title"][:20], f"IB {'today' if not r['days'] else 'in ' + str(r['days']) + 'd'}: {r['subject']}: {aglow.shorten(r['title'], 50)}",
                 f"Help me plan the work for {r['subject']}: {r['title']}. Look in my notes and class files first.") for r in rows]

    def brief(day):
        ib = s.read(day)
        return [f"- **IB:** {school.next_line(ib)}"] if ib and (ib["late"] or any(r["days"] <= school.LATE_DAYS for r in ib["coming"])) else []

    def week(monday):
        ib = s.read()
        return [f"- **IB now:** est. {ib['total']}/{ib['out_of']} · {school.next_line(ib)}"] if ib else []

    api.panel("panel", "IBPlate", aliases=("grades", "school"), school=s)
    api.look(look, "ib = marks, targets, coming work")
    if s.script:
        api.action("sync", sync, "fetch new grades and tasks from the school's site (about 2 min, waits for the result)", level="do",
                   wait="fetching from the school's site, about 2 minutes")
    api.source(task, area="IB", words="ib|homework")
    api.signal(soon)
    api.home(lambda day: ["## 📚 IB", "", *school.render(s.read(day))])
    api.brief(brief)
    api.week(week)
    api.check(lambda: [] if s.read() else [f"no readable file {s.plan} (plan under [plugin.ib] in your settings)"])
