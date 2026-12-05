#!/usr/bin/env python3
"""Render video4.html (Windows/any OS, Playwright's own Chromium).

Usage: render4.py frames OUTDIR t1 t2 ...   |   render4.py video OUT.mp4
Env: W, H (default 1080x1920). Other sizes fit the 9x16 stage, as render.py does.
"""

import asyncio
import os
import pathlib
import re
import subprocess
import sys

from playwright.async_api import async_playwright

D = os.path.dirname(os.path.abspath(__file__))
FPS = 30
W, H = int(os.environ.get("W", "1080")), int(os.environ.get("H", "1920"))


def build():
    pin = pathlib.Path(D, "pin.svg").read_text(encoding="utf-8")
    pin = re.sub(r"^<svg[^>]*>", "", pin.strip()).replace("</svg>", "")
    pin = pin.replace('<rect width="64" height="64" rx="14" fill="url(#bg)"/>', "")
    html = pathlib.Path(D, "video4.html").read_text(encoding="utf-8").replace("__PIN__", pin.replace("`", ""))
    if H == 1920:  # full 9x16: content sits a little lower, so the frame is balanced
        html = html.replace("</head>", "<style>#cam .layer{top:210px;bottom:-90px}</style></head>")
    else:
        # the stage is as wide as #cam (1200px), so lines wrap as in 9x16; titles land ~50px from the top
        k = (H - 80) / 1480
        fit = (
            f"<style>html,body{{width:{W}px!important;height:{H}px!important}}"
            f"#stage{{position:absolute;left:50%;top:{110 - 120 * k:.1f}px;width:1200px;height:2040px;"
            f"transform-origin:50% 0;transform:translateX(-50%) scale({k:.4f})}}</style>"
        )
        html = html.replace("</head>", fit + "</head>")
        html = html.replace('<div id="slab"></div>', '<div id="slab"></div><div id="stage">', 1)
        html = html.replace('</div><div id="vign">', '</div></div><div id="vign">', 1)
    out = os.path.join(D, "built4.html")
    pathlib.Path(out).write_text(html, encoding="utf-8")
    return out


def start_ffmpeg(tmp):
    return subprocess.Popen(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "image2pipe",
            "-c:v",
            "mjpeg",
            "-framerate",
            str(FPS),
            "-i",
            "-",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "17",
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(FPS),
            tmp,
        ],
        stdin=subprocess.PIPE,
    )


async def main():
    path = build()
    async with async_playwright() as p:
        b = await p.chromium.launch()
        pg = await b.new_page(viewport={"width": W, "height": H})
        await pg.goto(pathlib.Path(path).as_uri())
        await pg.evaluate("document.fonts.ready")
        await pg.wait_for_timeout(400)
        if sys.argv[1] == "frames":
            outdir = sys.argv[2]
            for t in sys.argv[3:]:
                await pg.evaluate(f"render({t})")
                await pg.screenshot(path=os.path.join(outdir, f"f_{t}.png"))
        else:
            out = sys.argv[2]
            total = await pg.evaluate("TOTAL")
            n = round(total * FPS)
            tmp = out.replace(".mp4", ".part.mp4")
            ff = start_ffmpeg(tmp)
            pipe = ff.stdin
            if pipe is None:
                raise RuntimeError("ffmpeg has no stdin")
            for f in range(n):
                await pg.evaluate(f"render({f / FPS})")
                pipe.write(await pg.screenshot(type="jpeg", quality=95))
            pipe.close()
            if ff.wait() == 0:
                os.replace(tmp, out)
            print("frames", n)
        await b.close()


asyncio.run(main())
