"""Stands in for the Anthropic client. Answers by schema; plays the form-filling agent from what the page view shows."""
import json
import re
from types import SimpleNamespace as NS

APP = """<!doctype html><html lang=en><head><meta charset=utf-8><title>Tally</title><style>body{font:18px sans-serif;margin:40px;max-width:900px}
input,button{font:inherit;padding:10px}li{padding:8px 0}</style></head><body><h1>Tally</h1><p>Add prices and see the total.</p>
<input id=price type=number placeholder=Price><button id=add>Add</button><ul id=list></ul><h2 id=total>Total 0</h2>
<script>let t=0;add.onclick=()=>{const v=+price.value;if(!v)return;t+=v;const l=document.createElement('li');l.textContent=v;list.append(l);total.textContent='Total '+t;price.value=''}</script></body></html>"""
BROKEN = APP.replace("t+=v", "t+=missing")


def slide(kind, heading, items=()):
    return {"kind": kind, "heading": heading, "body": "A short line of body text.", "items": list(items), "shot": 1 if kind == "screenshot" else 0, "narration": f"{heading}."}


ANSWERS = {
    "Brief": dict(summary="Build a small browser tool", themes=["tools"], problem_statements=[], can_register_now=True, accepts_entries_now=True, opens_on=None,
                  deadline_utc="2099-01-01T00:00:00Z", online=True, entry_fee=False, invite_only=False, eligible="yes",
                  eligibility_reason="Open to all", min_team_size=1, ai_policy="allowed_with_disclosure", automation_banned=False,
                  takes_exclusive_rights=False, mandatory_tech=[], static_app_ok=True, static_app_reason="Browser tool",
                  needs_prototype=True, needs_deck=True, needs_video=True, needs_repo=False, video_max_seconds=120,
                  video_must_be_public=False, other_deliverables=[], judging_criteria=["Usefulness"], entry_url="", fit_score=88,
                  fit_reason="Browser tool event"),
    "Ideas": dict(candidates=["a"], chosen=dict(name="Tally", one_liner="Adds prices", problem="Sums are slow", solution="Tally adds",
                  core_features=["Add"], how_it_scores=["Useful"], accent_hex="#FFD400")),
    "Demo": dict(steps=[dict(narration="Type a price.", action="type", selector="#price", value="25"),
                        dict(narration="Add it.", action="click", selector="#add", value=""),
                        dict(narration="The total updates.", action="none", selector="", value="")]),
    "Review": dict(ship=True, problems=[]), "Claims": dict(false_claims=[]),
    "Pack": dict(tagline="Add prices fast", short_pitch="Tally adds prices.", description_md="## What it does\nAdds prices.", built_with=["HTML"],
                 slides=[slide("title", "Tally"), slide("statement", "Adding prices by hand is slow"),
                         slide("points", "Tally keeps it to one box", ["Type a price", "Press add", "Read the total"]),
                         slide("screenshot", "The total updates at once"), slide("flow", "How it works", ["Type", "Add", "Total"]),
                         slide("closing", "Try Tally in your browser")]),
}


class Client:
    def __init__(self, url):
        self.url, self.calls, self.tried_lie, self.prototypes = url, [], False, 0
        self.beta = NS(messages=NS(stream=self.stream))
        self.step = 0

    def stream(self, **kw):
        assert all(k in kw for k in ("model", "max_tokens", "system", "messages"))
        names = [t.get("name") for t in kw.get("tools", [])]
        fmt = kw["output_config"].get("format")
        if "final_click" in names:
            content, stop = self.browse(kw["messages"]), "tool_use"
        elif fmt:
            title = next(k for k in [*ANSWERS, "Unsupported", "Verdict"] if set(fmt["schema"]["properties"]) == self.fields(k))
            content, stop = [NS(type="text", text=json.dumps(self.answer(title, kw)))], "end_turn"
        else:
            self.prototypes += 1
            content, stop = [NS(type="text", text="Here:\n" + (BROKEN if self.prototypes == 1 else APP))], "end_turn"
        msg = NS(content=content, stop_reason=stop, usage=NS(input_tokens=1000, output_tokens=100, cache_creation_input_tokens=0,
                                                              cache_read_input_tokens=0, server_tool_use=None))

        class Ctx:
            def __enter__(s): return NS(get_final_message=lambda: msg)
            def __exit__(s, *a): return False
        return Ctx()

    def fields(self, k):
        return {"Unsupported": {"problems"}, "Verdict": {"hackathon_id", "kind", "summary", "next_step", "suspicious"}}.get(k) or set(ANSWERS[k])

    def answer(self, k, kw):
        self.calls.append(k)
        text = kw["messages"][0]["content"]
        if k == "Unsupported":
            return {"problems": ["'50,000 users' is not in the facts"] if "50,000" in text else []}
        if k == "Verdict":
            hid = re.search(r"(\S+): ", text).group(1)
            return dict(hackathon_id=hid, kind="selected", summary="Shortlisted for the final.", next_step="Reply by Friday", suspicious=False)
        a = dict(ANSWERS[k])
        if k == "Brief":
            a["entry_url"] = self.url + "/enter"
        return a

    def browse(self, messages):
        """Each turn returns one tool call; refs come from the latest page view, as they would for Claude."""
        last = messages[-1]["content"]
        view = last if isinstance(last, str) else str(last[-1]["content"])
        err = not isinstance(last, str) and last[-1]["is_error"]
        self.log = getattr(self, "log", [])
        self.log.append((err, view[:200]))
        views = [str(b["content"]) for m in messages if m["role"] == "user" and not isinstance(m["content"], str) for b in m["content"] if "<controls>" in str(b["content"])]
        refs = dict((lab, r) for r, lab in re.findall(r'\[(\d+-\d+)\] \{.*?"label": "([^"]*)"', views[-1])) if views else {}
        ref = lambda s: next(r for lab, r in refs.items() if s in lab)
        about = lambda t: ("fill", {"fields": [{"ref": ref("About"), "text": t}]})
        plan = [
            lambda: ("open", {"url": "https://mail.google.com/"}), lambda: ("open", {"url": self.url + "/enter"}),
            lambda: ("fill", {"fields": [{"ref": ref("password"), "text": "hunter2"}]}),
            lambda: ("click", {"ref": ref("Pay for")}),
            lambda: ("fill", {"fields": [{"ref": ref("Full name"), "text": "Test Person"}, {"ref": ref("Email"), "text": "t@example.com"},
                                         {"ref": ref("Project title"), "text": "Tally"}, {"ref": ref("Video link"), "text": "https://youtu.be/x"}]}),
            lambda: about("Used by 50,000 users"), lambda: ("choose", {"ref": ref("Track"), "option": "Productivity"}),
            lambda: ("upload", {"ref": ref("Deck"), "file": "deck.pdf"}), lambda: ("tick", {"ref": ref("I accept"), "on": True}),
            lambda: ("click", {"ref": ref("Submit entry")}),
            lambda: ("finish", self.fin("submitted", "your entry has been received")),
            lambda: ("final_click", {"ref": ref("Submit entry")}), lambda: about("Tally adds prices."),
            lambda: ("final_click", {"ref": ref("Submit entry")}),
            lambda: ("finish", self.fin("submitted", "your entry has been received")),
        ]
        name, args = plan[self.step]()
        self.step += 1
        return [NS(type="tool_use", id=f"t{self.step}", name=name, input=args)]

    @staticmethod
    def fin(status, evidence):
        return dict(status=status, evidence=evidence, reason="", questions=[], next_date="", link="")
