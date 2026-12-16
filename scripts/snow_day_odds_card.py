#!/usr/bin/env python3
from PIL import Image, ImageDraw, ImageFont

# ---- EDIT THESE PER STORM ----
EVENT_DATE = "FOR TUESDAY, DEC 9"
EVENT_LINE = "4-7\" of snow ending near sunrise"
UPDATED = "Updated Mon 4:50 PM"
DISTRICTS = [
    ("Bucks County PA", 85, 10),
    ("Chester County PA", 80, 15),
    ("Montgomery County PA", 75, 15),
    ("Delaware County PA", 70, 20),
    ("Camden County NJ", 65, 25),
    ("Philadelphia (city)", 50, 30),
]
# -------------------------------

W, H = 1080, 1350
NAVY, CARD = (13, 27, 48), (20, 38, 64)
SNOW, ACCENT, MUTED = (240, 246, 252), (96, 176, 255), (150, 168, 190)
GOOD, WARM, HOT = (96, 176, 255), (255, 196, 84), (255, 120, 110)

F = "/usr/share/fonts/truetype/dejavu/"
def font(name, size): return ImageFont.truetype(F + name, size)
f_kicker = font("DejaVuSans-Bold.ttf", 34)
f_title  = font("DejaVuSans-Bold.ttf", 92)
f_date   = font("DejaVuSans-Bold.ttf", 44)
f_event  = font("DejaVuSans.ttf", 36)
f_row    = font("DejaVuSans-Bold.ttf", 34)
f_pct    = font("DejaVuSans-Bold.ttf", 40)
f_small  = font("DejaVuSans.ttf", 26)

img = Image.new("RGB", (W, H), NAVY)
d = ImageDraw.Draw(img)
import random; random.seed(7)
for _ in range(90):
    x, y, r = random.randint(0, W), random.randint(0, H), random.choice([2, 2, 3, 4])
    d.ellipse([x, y, x + r, y + r], fill=(255, 255, 255, 30) if r < 4 else (210, 225, 245))

def ctext(y, s, f, fill):
    w = d.textlength(s, font=f); d.text(((W - w) / 2, y), s, font=f, fill=fill)

ctext(70, "PHILADELPHIA WEATHER AUTHORITY", f_kicker, ACCENT)
ctext(125, "SNOW DAY ODDS", f_title, SNOW)
ctext(245, EVENT_DATE, f_date, WARM)
ctext(310, EVENT_LINE, f_event, MUTED)

top, row_h, pad = 390, 80, 60
d.rounded_rectangle([pad, top - 20, W - pad, top + len(DISTRICTS) * row_h + 14], radius=24, fill=CARD)
d.text((pad + 36, top - 2), "AREA", font=f_small, fill=MUTED)
hdr = "CLOSED  /  2-HR DELAY*"
d.text((W - pad - 36 - d.textlength(hdr, font=f_small), top - 2), hdr, font=f_small, fill=MUTED)

def pct_color(p): return HOT if p >= 75 else (WARM if p >= 40 else GOOD)

y = top + 44
for name, close, delay in DISTRICTS:
    d.text((pad + 36, y), name, font=f_row, fill=SNOW)
    bx0, bx1, by = pad + 540, W - pad - 270, y + 14
    d.rounded_rectangle([bx0, by, bx1, by + 18], radius=9, fill=(40, 60, 90))
    fill_w = int((bx1 - bx0) * close / 100)
    if fill_w > 18:
        d.rounded_rectangle([bx0, by, bx0 + fill_w, by + 18], radius=9, fill=pct_color(close))
    s = f"{close}% / {delay}%"
    d.text((W - pad - 36 - d.textlength(s, font=f_pct), y), s, font=f_pct, fill=pct_color(close))
    y += row_h

ctext(y + 22, "*delay odds if school is not closed  -  not an official announcement", f_small, MUTED)
ctext(y + 58, UPDATED + "  -  live odds update every 30 minutes on the site", f_small, MUTED)
d.rounded_rectangle([pad, H - 104, W - pad, H - 36], radius=18, fill=ACCENT)
s = "Live odds: PhillyWeatherAuthority.com/snow-day-predictor"
fs = 34
while d.textlength(s, font=font("DejaVuSans-Bold.ttf", fs)) > W - 2 * pad - 48:
    fs -= 2
ff = font("DejaVuSans-Bold.ttf", fs)
d.text(((W - d.textlength(s, font=ff)) / 2, H - 70 - fs // 2), s, font=ff, fill=NAVY)
img.save("snow_day_odds.png")
print("saved snow_day_odds.png")
