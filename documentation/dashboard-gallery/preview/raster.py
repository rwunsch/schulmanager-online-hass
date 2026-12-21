"""Offline gallery layout of the HTML tables produced by the actual YAML."""
from html.parser import HTMLParser
import os
from pathlib import Path
import re

from PIL import Image, ImageDraw, ImageFont


COLORS = {"🟠": "#d56815", "🔴": "#c43945", "🟣": "#8255c7", "🔵": "#2680ad", "🟢": "#208166"}
INK = "#162c44"
SECONDARY = "#425b71"


class Card(HTMLParser):
    def __init__(self, content):
        super().__init__()
        self.rows, self.notes = [], []
        self.cell = self.note = None
        self.row = None
        self.feed(content)

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row = []
        elif tag in {"td", "th"}:
            self.cell = ""
        elif tag == "br" and self.cell is not None:
            self.cell += "\n"
        elif tag == "p":
            self.note = ""

    def handle_data(self, data):
        if self.cell is not None:
            self.cell += data
        elif self.note is not None:
            self.note += data

    def handle_endtag(self, tag):
        if tag in {"td", "th"}:
            self.row.append("\n".join(re.sub(r"\s+", " ", line).strip()
                                       for line in self.cell.split("\n")))
            self.cell = None
        elif tag == "tr":
            self.rows.append(self.row)
            self.row = None
        elif tag == "p":
            self.notes.append(self.note.strip())
            self.note = None


def fonts():
    candidates = [
        ("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    ]
    if regular := os.environ.get("GALLERY_FONT_REGULAR"):
        candidates.insert(0, (regular, os.environ.get("GALLERY_FONT_BOLD", regular)))
    regular, bold = next((a, b) for a, b in candidates if Path(a).is_file() and Path(b).is_file())
    return {key: ImageFont.truetype(bold if weight else regular, size)
            for key, size, weight in [("hero", 41, True), ("heading", 23, True), ("date", 35, True),
                                      ("grid", 15, False), ("body", 17, False), ("label", 15, True), ("fine", 13, True)]}


def capture(cards, index, title, subtitle, path):
    width = 1000
    img = Image.new("RGB", (width, 1600), "#edf3f9")
    draw = ImageDraw.Draw(img)
    f = fonts()

    def text(x, y, value, style="body", fill=INK):
        draw.text((x, y), value, font=f[style], fill=fill, anchor="lt")

    def blocks(x, y, line, style="body", fill=INK):
        for part in re.split("([🟠🔴🟣🔵🟢])", line):
            if part in COLORS:
                draw.ellipse((x + 1, y + 3, x + 12, y + 14), fill=COLORS[part])
                x += 16
            elif part:
                text(x, y, part, style, fill)
                x += f[style].getlength(part)

    def wrap(value, limit, style):
        result = []
        for paragraph in value.split("\n"):
            line = ""
            for word in paragraph.split():
                proposed = f"{line} {word}" if line else word
                measure = re.sub("[🟠🔴🟣🔵🟢]", "OO", proposed)
                if line and f[style].getlength(measure) > limit:
                    result.append(line)
                    line = word
                else:
                    line = proposed
            result.append(line)
        return result

    draw.rounded_rectangle((24, 22, 976, 207), radius=22, fill="#173955")
    text(50, 44, "SCHULMANAGER ONLINE  /  DEMO", "fine", "#a9e7d8")
    draw.rounded_rectangle((814, 36, 949, 64), radius=14, fill="#c8f5e1")
    text(830, 44, "PSEUDODATEN", "fine", "#175445")
    text(50, 76, f"BEISPIEL {index} / 05", "fine", "#a9e7d8")
    text(49, 97, title, "hero", "#ffffff")
    text(51, 148, subtitle, "body", "#e5f1f8")
    text(51, 177, "Demo-Schüler 01  ·  Fiktive Demo-Schule", "fine", "#c5e1ed")
    text(818, 125, "03.02.", "date", "#ffffff")
    text(864, 171, "2031", "fine", "#a9e7d8")

    y = 224
    for heading, html in cards:
        if html.startswith('<ul class="badges">'):
            from html import unescape

            chips = re.findall(r'<li style="--badge-color:(#[0-9a-f]{6})"><span>(.*?)</span><strong>(.*?)</strong></li>', html)
            assert len(chips) == 5
            draw.rounded_rectangle((24, y, 976, y + 134), radius=17, fill="white", outline="#d9e3ed")
            text(48, y + 18, heading, "heading")
            for i, (color, label, value) in enumerate(chips):
                x = 46 + i * 182
                draw.rounded_rectangle((x, y + 55, x + 172, y + 113), radius=16, fill="#ecf2f7")
                draw.ellipse((x + 11, y + 71, x + 21, y + 81), fill=color)
                text(x + 27, y + 66, unescape(label), "fine", SECONDARY)
                text(x + 12, y + 88, unescape(value), "label")
            y += 146
            continue
        card = Card(html)
        assert card.rows, heading
        columns = len(card.rows[0])
        fractions = {2: (.25, .75), 3: (.24, .45, .31), 4: (.17, .29, .28, .26), 6: (.075, .185, .185, .185, .185, .185)}[columns]
        sizes = [int(fraction * 904) for fraction in fractions]
        widths = [(46 + sum(sizes[:i]), size) for i, size in enumerate(sizes)]
        row_sizes = []
        for i, row in enumerate(card.rows):
            style = "label" if i == 0 else "grid" if columns == 6 else "body"
            assert len(row) == columns, row
            cells = [wrap(value, size - 26, style) for value, size in zip(row, sizes)]
            row_sizes.append((cells, max(map(len, cells)) * 25 + 12, style))
        height = 60 + len(card.notes) * 28 + sum(h for _, h, _ in row_sizes) + 10
        assert y + height < img.height - 30
        draw.rounded_rectangle((24, y, 976, y + height), radius=17, fill="white", outline="#d9e3ed", width=1)
        text(47, y + 17, heading, "heading")
        pos = y + 51
        for note in card.notes:
            blocks(49, pos, note, fill=SECONDARY)
            pos += 28
        for i, (cells, h, style) in enumerate(row_sizes):
            color = "#e7f0f8" if i == 0 else "#f5f8fc" if i % 2 == 0 else "#ffffff"
            draw.rectangle((46, pos, 950, pos + h), fill=color)
            if i > 0:
                draw.line((46, pos + h, 950, pos + h), fill="#e2ebf3")
            for (x, size), lines in zip(widths, cells):
                if columns == 6 and i > 0:
                    fills = {"🟢": "#e9f4ed", "🟠": "#fff2e3", "🔴": "#fbecee", "🟣": "#f1ebfb", "🔵": "#e7f2fa"}
                    marked = next((fill for symbol, fill in fills.items() if any(symbol in line for line in lines)), None)
                    if marked:
                        draw.rounded_rectangle((x + 3, pos + 3, x + size - 3, pos + h - 3), radius=8, fill=marked)
                for line_number, line in enumerate(lines):
                    blocks(x + 12, pos + 9 + line_number * 25, line, style)
            pos += h
        y += height + 12

    text(27, y + 4, "ISOLIERTE DEMO   ·   Alle Namen, Räume und Termine sind frei erfunden.", "fine", SECONDARY)
    img.crop((0, 0, width, y + 33)).save(path, optimize=True)
