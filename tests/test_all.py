import email
import email.policy
import math
import struct
import time
import wave
from datetime import datetime, timezone

import httpx
import pytest
import fake_claude
from fake_claude import ANSWERS, Client

from ronthon import browser, builder, config, db, deck, inbox, llm, publish, reader, runner, submit, video, web
from ronthon.llm import LLM, PlanLimit, remember_use


def fake_voice(text, out, _voice):
    secs = max(1.0, len(text.split()) / 2.5)
    with wave.open(str(out), "wb") as w:
        w.setparams((1, 2, 22050, 0, "NONE", ""))
        w.writeframes(b"".join(struct.pack("<h", int(6000 * math.sin(i / 12))) for i in range(int(22050 * secs))))
    return secs


def add(url, **kw):
    db.add_listing({"id": "devpost:1", "source": "devpost", "title": "Tiny Tools Hack", "url": url, "prize": "$500"})
    db.update("devpost:1", score=80, **kw)


def test_every_schema_is_accepted_by_the_sdk():
    for m in (reader.Brief, reader.Picks, builder.Ideas, builder.Review, builder.Pack, builder.Claims, video.Demo, submit.Unsupported, inbox.Verdict):
        assert m.model_json_schema()["type"] == "object"


def test_whole_journey(cfg, server, monkeypatch):
    monkeypatch.setattr(video, "speak", fake_voice)
    monkeypatch.setattr(publish, "github", lambda *a, **k: {"repo": "https://github.com/t/tally", "live": "https://t.github.io/tally/"})
    monkeypatch.setattr(submit, "upload_video", lambda *a, **k: submit.Outcome(status="uploaded", link="https://youtu.be/x"))
    cfg["settings"]["use_youtube"] = True
    config.save(cfg)
    add(server.url + "/")
    fake = Client(server.url)
    ai = LLM(cfg, chat=fake.chat)

    runner.read_some(cfg, ai)
    assert db.get("devpost:1")["state"] == "queued"
    runner.enter_one(cfg, ai, db.get("devpost:1"))

    h = db.get("devpost:1")
    assert h["state"] == "submitted", (h["reason"], fake.log)
    assert len(server.entries) == 1
    e = server.entries[0]
    assert e["about"] == b"Tally adds prices." and e["name"] == b"Test Person" and e["track"] == b"Productivity"
    assert e["deck"][:4] == b"%PDF" and e["pw"] == b"" and "rules" in e and "news" not in e
    errors = [t for err, t in fake.log if err]
    for expected in ("not allowed", "never enters", "Blocked: this looks like a payment", "Use final_click", "evidence text is not", "50,000"):
        assert any(expected in t for t in errors), (expected, errors)
    assert fake.prototypes == 2  # the broken first version was caught and rebuilt

    folder = config.path("work", "devpost-1")
    secs = video.length(folder / "demo.mp4")
    assert 8 < secs <= 120
    first = folder / "first.png"  # the video must open on the title slide, in its own colour
    video.ffmpeg("-ss", "0.5", "-i", str(folder / "demo.mp4"), "-frames:v", "1", str(first))
    from PIL import Image
    got, want = Image.open(first).convert("RGB").getpixel((1800, 100)), tuple(bytes.fromhex(deck.colour("#FFD400")))
    assert all(abs(a - b) < 8 for a, b in zip(got, want)), (got, want)
    assert (folder / "deck.pptx").stat().st_size > 20000 and (folder / "proof" / "submitted.png").exists()
    assert runner.next_entry(cfg) is None

    # result mail
    sent = []
    msg = email.message_from_bytes(b"From: team@devpost.com\r\nSubject: Tiny Tools Hack finalists\r\n\r\nYou made it.", policy=email.policy.default)
    inbox.handle(ai, cfg, msg, db.by_state("submitted"), send=lambda c, s, t: sent.append(s))
    assert sent == ["You are selected: Tiny Tools Hack"] and db.get("devpost:1")["state"] == "selected"

    for i in (2, 3):  # two entries with the same deadline
        db.add_listing({"id": f"web:{i}", "source": "web", "title": f"E{i}", "url": "https://example.com", "prize": ""})
        db.update(f"web:{i}", state="queued", brief=ANSWERS["Brief"])
    c = web.app.test_client()
    for url in ("/", "/?heat=quarter&show=selected", "/entry/devpost:1", "/setup", "/needs-you", "/file/devpost:1/-/deck.pdf"):
        assert c.get(url, base_url="http://127.0.0.1:7717").status_code == 200, url


@pytest.mark.parametrize("change,word", [
    ({"entry_fee": True}, "fee"), ({"online": False}, "in person"), ({"ai_policy": "banned"}, "AI-made"),
    ({"automation_banned": True}, "automated"), ({"takes_exclusive_rights": True}, "rights"), ({"eligible": "no"}, "Not eligible"),
    ({"static_app_ok": False}, "cannot honestly build"), ({"min_team_size": 3}, "team of at least 3"),
    ({"deadline_utc": "2020-01-01T00:00:00Z"}, "Too little time"), ({"fit_score": 10}, "Weak fit")])
def test_hard_rules_skip(cfg, change, word):
    state, why = reader.decide(reader.Brief(**{**ANSWERS["Brief"], **change}), cfg, datetime.now(timezone.utc))
    assert state == "skipped" and word in why


def test_registers_before_the_round_opens(cfg):
    later = {**ANSWERS["Brief"], "accepts_entries_now": False, "opens_on": "2027-01-25"}
    now = datetime.now(timezone.utc)
    assert reader.decide(reader.Brief(**later), cfg, now)[0] == "queued"
    assert reader.decide(reader.Brief(**later), cfg, now, registered=True)[0] == "waiting"
    assert reader.decide(reader.Brief(**{**later, "can_register_now": False}), cfg, now)[0] == "waiting"


def test_each_run_starts_with_empty_storage(cfg, tmp_path):
    app = tmp_path / "index.html"
    app.write_text("<!doctype html><p id=n></p><script>localStorage.n=+(localStorage.n||0)+1;n.textContent=localStorage.n</script>")
    demo = video.Demo(steps=[video.Step(narration="", action="none", selector="", value="")])
    with browser.sandbox() as ctx:
        first = video.rehearse(ctx, app, demo, tmp_path)[1][0].read_bytes()
        assert video.rehearse(ctx, app, demo, tmp_path)[1][0].read_bytes() == first


def test_slides_show_the_screenshot_they_name(tmp_path):
    s = dict(heading="H", body="", items=[], narration="")
    shots = [tmp_path / "a.png", tmp_path / "b.png"]
    slides = [deck.Slide(kind="screenshot", shot=2, **s), deck.Slide(kind="points", shot=0, **s), deck.Slide(kind="screenshot", shot=9, **s)]
    assert deck._shots(slides, shots) == [shots[1], None, shots[0]]


def test_controls_carry_their_question(cfg):
    with browser.sandbox() as ctx:
        p = ctx.new_page()
        p.set_content("""<form><div>Are you a student? *<br><label><input type=radio name=s> Yes</label><label><input type=radio name=s> No</label></div>
            <label>Team size <select><option>One</option><option>Two</option></select></label></form>""")
        yes, no, size = p.evaluate(submit.SNAPSHOT)
        assert yes["label"] == "Yes" and "Are you a student?" in no["question"]
        assert size["label"] == "Team size" and size["options"] == ["One", "Two"]


def test_hidden_sections_are_read(cfg):
    page_html = """<body><p id=t>Fee: ask...</p><span onclick="t.textContent='Fee: 500 rupees per team'"> Read More <i></i></span>
    <a href="https://example.com/x">Read more</a></body>"""
    with browser.sandbox() as ctx:
        p = ctx.new_page()
        p.set_content(page_html)
        assert "500 rupees" in reader.full_text(p)


def test_unclear_send_is_never_repeated(cfg):
    add("https://example.com/", state="submitting")
    runner.fail(db.get("devpost:1"), RuntimeError("crash"))
    assert db.get("devpost:1")["state"] == "needs_you"


def test_leaves_room_in_the_plan(cfg):
    ai, soon = LLM(cfg), time.time() + 3600
    ai.check_room()
    seen = lambda used, resets: remember_use({"status": "allowed", "unifiedWindows": {"five_hour": {"utilization": used, "resetsAt": resets}}})
    seen(0.4, soon)
    ai.check_room()
    seen(0.8, soon)
    with pytest.raises(PlanLimit, match="80%"):
        ai.check_room()
    seen(0.8, time.time() - 1)  # that window has reset
    ai.check_room()
    assert remember_use({"status": "rejected", "resetsAt": soon}) == soon
    with pytest.raises(PlanLimit):
        ai.check_room()


def test_work_resumes_after_a_limit(cfg, tmp_path):
    asked = []

    class Talk(fake_claude.Talk):
        def send(self, content):
            asked.append(content)
            if content == "b" and len(asked) == 2:
                raise PlanLimit("full")
            return "answer " + content

    ai = LLM(cfg, chat=lambda *a, **k: Talk(None, None))
    ai.keep_answers(tmp_path / "answers")
    ai.text("x", "s", "a")
    with pytest.raises(PlanLimit):
        ai.text("x", "s", "b")
    assert ai.text("x", "s", "a") == "answer a" and ai.text("x", "s", "b") == "answer b" and asked == ["a", "b", "b"]


def test_a_refused_sign_in_is_remembered(cfg, monkeypatch):
    monkeypatch.undo()  # the real check, not the stand-in
    problem = llm.Chat._problem("Not logged in · Please run /login", None)
    assert isinstance(problem, llm.NotSignedIn) and not llm.signed_in(fresh=True)
    assert isinstance(llm.Chat._problem("fetch failed", None), llm.ClaudeDown)
    assert isinstance(llm.Chat._problem("You've hit your session limit", None), PlanLimit)


def test_no_api_key_reaches_claude(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "secret")
    assert "ANTHROPIC_API_KEY" not in llm._env()


def test_dashboard_refuses_other_sites_and_hides_secrets(cfg):
    c = web.app.test_client()
    base = "http://127.0.0.1:7717"
    assert c.post("/pause", base_url=base, headers={"Origin": "https://evil.example"}).status_code == 403
    assert c.post("/pause", base_url=base).status_code == 403
    assert c.get("/", base_url="http://evil.example").status_code == 403
    cfg["secrets"]["github_token"] = "ghp_topsecret"
    config.save(cfg)
    assert b"ghp_topsecret" not in c.get("/setup", base_url=base).data
    c.post("/setup", base_url=base, headers={"Origin": base}, data={"profile.city": "Springfield", "secrets.github_token": "", "settings.authorised": "on"})
    saved = config.load()
    assert saved["profile"]["city"] == "Springfield" and saved["secrets"]["github_token"] == "ghp_topsecret"


def test_answer_puts_entry_back_to_work(cfg):
    add("https://example.com/", state="needs_you")
    db.ask("devpost:1", "Roll number?")
    base = "http://127.0.0.1:7717"
    web.app.test_client().post("/answer", base_url=base, headers={"Origin": base}, data={"id": db.questions(False)[0]["id"], "answer": "42"})
    assert db.get("devpost:1")["state"] == "found" and "42" in runner.get_facts(cfg)


def test_github_publish(cfg, tmp_path, monkeypatch):
    for f in ("index.html", "deck.pdf", "demo.mp4"):
        (tmp_path / f).write_bytes(b"x")
    calls = []

    def answer(r: httpx.Request):
        calls.append((r.method, r.url.path))
        p = r.url.path
        if r.url.host.endswith("github.io"):
            return httpx.Response(200)
        if p == "/user":
            return httpx.Response(200, json={"login": "Tee"})
        if r.method == "GET" and p == "/repos/Tee/tally":  # taken only until our own suffix is chosen
            return httpx.Response(200, json={})
        if r.method == "GET" and p == "/repos/Tee/tally-2" and ("POST", "/user/repos") not in calls:
            return httpx.Response(404, json={})
        return httpx.Response(201, json={"sha": "abc", "object": {"sha": "abc"}, "default_branch": "main"})

    out = publish.github("t", tmp_path, {"name": "Tally", "tagline": "t", "description_md": "d"}, "N", httpx.MockTransport(answer))
    assert out["live"] == "https://tee.github.io/tally-2/" and ("POST", "/repos/Tee/tally-2/pages") in calls


def test_blocked_addresses(cfg, monkeypatch):
    monkeypatch.delenv("RONTHON_TEST")
    for u in ("file:///etc/passwd", "http://localhost/", "http://192.168.1.1/", "https://mail.google.com/x", "https://www.paypal.com/", "javascript:1"):
        assert browser.is_blocked(u), u
    assert not browser.is_blocked("https://unstop.com/")
    assert not browser.is_blocked("https://x.devpost.com/") and not browser.is_blocked("https://studio.youtube.com/")
    cfg["settings"].update(use_devpost=False, use_youtube=False)
    config.save(cfg)
    assert browser.is_blocked("https://x.devpost.com/") and browser.is_blocked("https://studio.youtube.com/")


def test_sensitive_words_do_not_catch_normal_fields():
    assert submit.SENSITIVE.search("UPI id") and submit.SENSITIVE.search("Aadhaar") and not submit.SENSITIVE.search("Occupied or occupation")


def test_accent_is_always_readable():
    assert deck.colour("#FFFF00") != "FFFF00" and deck.colour("nonsense") == "1F5F4A" and deck.colour("#123456") == "123456"
