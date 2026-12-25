"""One deck description, three outputs: PowerPoint (editable), PDF, and frames for the video."""
from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Literal

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR
from pptx.util import Emu, Pt
from pydantic import BaseModel, Field

W, H = 1280, 720  # layout units; the slide is 13.333 x 7.5 inches
EMU = 12192000 / W
INK, PAPER, MUTED = "16181D", "FBFAF7", "5B616E"


class Slide(BaseModel):
    kind: Literal["title", "statement", "points", "screenshot", "flow", "closing"]
    heading: str = Field(description="A full claim, at most 9 words")
    body: str = Field(description="At most 28 words; empty string if not needed")
    items: list[str] = Field(description="points: 3-4 items; flow: 3-5 steps; each at most 11 words. Otherwise empty")
    shot: int = Field(description="Number of the screenshot this slide shows, or 0 for none. The slide's words must match what "
                                  "that screenshot shows. Required for screenshot; suits title and points too")
    narration: str = Field(description="What the voice-over says while this slide is shown")


def colour(value: str) -> str:
    """A usable accent: valid hex and dark enough for white text on top."""
    v = value.strip().lstrip("#")
    if not re.fullmatch(r"[0-9a-fA-F]{6}", v):
        return "1F5F4A"
    rgb = [int(v[i:i + 2], 16) for i in (0, 2, 4)]
    while 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2] > 120:
        rgb = [int(c * 0.9) for c in rgb]
    return "".join(f"{c:02X}" for c in rgb)


def layout(s: Slide, name: str, tagline: str, shot: Path | None) -> tuple[bool, list[dict]]:
    """Returns (dark background?, boxes). A box is text, a filled panel, or an image."""
    def text(x, y, w, h, t, size, color="ink", bold=False, anchor="top"):
        return {"t": "text", "x": x, "y": y, "w": w, "h": h, "text": t, "size": size, "color": color, "bold": bold, "anchor": anchor}

    def image(x, y, w):
        return {"t": "image", "x": x, "y": y, "w": w, "h": w * 9 / 16, "path": shot}

    if s.kind == "title":
        if shot:
            return True, [text(70, 150, 480, 220, name, 64, "white", True, "bottom"),
                          text(70, 392, 470, 200, s.body or tagline, 28, "white"), image(580, 183, 630)]
        return True, [text(90, 180, 1100, 170, name, 84, "white", True, "bottom"),
                      text(90, 374, 1000, 150, s.body or tagline, 32, "white")]
    if s.kind == "closing":
        return True, [text(90, 140, 1100, 260, s.heading, 72, "white", True, "bottom"),
                      text(90, 424, 1000, 180, s.body, 30, "white")]
    if s.kind == "statement":
        return False, [text(90, 110, 1100, 300, s.heading, 76, "ink", True, "bottom"),
                       text(90, 434, 940, 190, s.body, 32, "muted")]
    if s.kind == "screenshot" and shot:
        return False, [text(60, 110, 330, 240, s.heading, 36, "ink", True, "bottom"),
                       text(60, 370, 320, 240, s.body, 24, "muted"), image(420, 126, 832)]
    boxes = [text(90, 56, 1100, 110, s.heading, 46, "ink", True, "middle")]
    if s.kind == "flow" and s.items:
        n = len(s.items[:5])
        gap = 18
        w = (1100 - gap * (n - 1)) / n
        for i, item in enumerate(s.items[:5]):
            x = 90 + i * (w + gap)
            boxes.append({"t": "panel", "x": x, "y": 210, "w": w, "h": 300, "color": "accent"})
            boxes.append(text(x + 22, 230, w - 44, 70, str(i + 1), 52, "white", True, "middle"))
            boxes.append(text(x + 22, 312, w - 44, 180, item, 23 if n > 4 else 28, "white", True))
        boxes.append(text(90, 540, 1100, 110, s.body, 26, "muted"))
    else:
        if s.body:
            boxes.append(text(90, 170, 1100, 70, s.body, 26, "muted"))
        top = 255 if s.body else 195
        step = min(125, (660 - top) / max(1, len(s.items[:5])))
        wide = 450 if shot else 1060
        for i, item in enumerate(s.items[:5]):
            y = top + i * step
            boxes.append({"t": "panel", "x": 90, "y": y + 10, "w": 8, "h": step - 34, "color": "accent"})
            boxes.append(text(122, y, wide, step - 14, item, 28 if shot else 34, "ink", anchor="middle"))
        if shot:
            boxes.append(image(610, top + 10, 610))
    return False, boxes


def _rgb(color: str, accent: str) -> str:
    return {"ink": INK, "muted": MUTED, "white": "FFFFFF", "accent": accent}[color]


def to_pptx(slides: list[Slide], name: str, tagline: str, accent: str, shots: list[Path], out: Path) -> Path:
    prs = Presentation()
    prs.slide_width, prs.slide_height = Emu(12192000), Emu(6858000)
    for s, shot in zip(slides, _shots(slides, shots)):
        sl = prs.slides.add_slide(prs.slide_layouts[6])
        dark, boxes = layout(s, name, tagline, shot)
        sl.background.fill.solid()
        sl.background.fill.fore_color.rgb = RGBColor.from_string(accent if dark else PAPER)
        for b in boxes:
            pos = [Emu(int(b[k] * EMU)) for k in ("x", "y", "w", "h")]
            if b["t"] == "image":
                sl.shapes.add_picture(str(b["path"]), *pos)
            elif b["t"] == "panel":
                sh = sl.shapes.add_shape(MSO_SHAPE.RECTANGLE, *pos)
                sh.fill.solid()
                sh.fill.fore_color.rgb = RGBColor.from_string(_rgb(b["color"], accent))
                sh.line.fill.background()
            elif b["text"]:
                tf = sl.shapes.add_textbox(*pos).text_frame
                tf.word_wrap = True
                tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
                tf.vertical_anchor = {"top": MSO_ANCHOR.TOP, "middle": MSO_ANCHOR.MIDDLE, "bottom": MSO_ANCHOR.BOTTOM}[b["anchor"]]
                tf.text = b["text"]
                f = tf.paragraphs[0].runs[0].font
                f.size, f.bold, f.name = Pt(round(b["size"] * 0.75, 1)), b["bold"], "Calibri"
                f.color.rgb = RGBColor.from_string(_rgb(b["color"], accent))
        sl.notes_slide.notes_text_frame.text = s.narration
    prs.save(str(out))
    return out


def to_html(slides: list[Slide], name: str, tagline: str, accent: str, shots: list[Path]) -> str:
    pages = []
    for s, shot in zip(slides, _shots(slides, shots)):
        dark, boxes = layout(s, name, tagline, shot)
        parts = []
        for b in boxes:
            css = f"left:{b['x']:.0f}px;top:{b['y']:.0f}px;width:{b['w']:.0f}px;height:{b['h']:.0f}px;"
            if b["t"] == "image":
                parts.append(f'<img style="{css}" src="{b["path"].resolve().as_uri()}">')
            elif b["t"] == "panel":
                parts.append(f'<div style="{css}background:#{_rgb(b["color"], accent)}"></div>')
            else:
                align = {"top": "flex-start", "middle": "center", "bottom": "flex-end"}[b["anchor"]]
                parts.append(f'<div style="{css}display:flex;align-items:{align};font-size:{b["size"]}px;'
                             f'font-weight:{700 if b["bold"] else 400};color:#{_rgb(b["color"], accent)}">'
                             f'<span>{html.escape(b["text"])}</span></div>')
        pages.append(f'<section style="background:#{accent if dark else PAPER}">{"".join(parts)}</section>')
    return ("<!doctype html><meta charset=utf-8><style>@page{size:1280px 720px;margin:0}*{box-sizing:border-box}"
            "body{margin:0;font-family:Calibri,Carlito,'Segoe UI',Helvetica,Arial,sans-serif;line-height:1.2;text-wrap:balance;"
            "-webkit-print-color-adjust:exact}section{position:relative;width:1280px;height:720px;overflow:hidden;"
            "break-after:page}section>*{position:absolute}</style>" + "".join(pages))


def _shots(slides: list[Slide], shots: list[Path]) -> list[Path | None]:
    """The screenshot each slide asked for. A screenshot slide always gets one."""
    return [shots[s.shot - 1] if 1 <= s.shot <= len(shots) else shots[0] if s.kind == "screenshot" and shots else None
            for s in slides]


def render(ctx, slides, name, tagline, accent, shots, folder: Path) -> tuple[Path, Path, list[Path]]:
    """Writes deck.pptx, deck.pdf and one PNG per slide."""
    pptx = to_pptx(slides, name, tagline, accent, shots, folder / "deck.pptx")
    src = folder / "deck.html"
    src.write_text(to_html(slides, name, tagline, accent, shots), "utf-8")
    page = ctx.new_page()
    page.goto(src.resolve().as_uri())
    pdf = folder / "deck.pdf"
    page.pdf(path=str(pdf), width="1280px", height="720px", print_background=True)
    frames = []
    for i, sec in enumerate(page.query_selector_all("section")):
        f = folder / f"slide-{i + 1:02d}.png"
        sec.screenshot(path=str(f))
        frames.append(f)
    page.close()
    return pptx, pdf, frames
