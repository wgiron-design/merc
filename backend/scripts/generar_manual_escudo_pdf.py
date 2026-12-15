import asyncio
import base64
import io
import json
import os
import shutil
import subprocess
import tempfile
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import httpx
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch
from PIL import Image, ImageDraw, ImageFont
import pymupdf
import websockets

APP_URL = "http://127.0.0.1:8000/"
CDP_PORT = 9236
CHROME_PATHS = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
]

OUT_PRIMARY = r"c:\IA\MERC\manuales\MANUAL_OPERATIVO_ESCUDO_MERC_V1.pdf"
OUT_MIRROR = r"c:\IA\MERC\Manual\MANUAL_OPERATIVO_ESCUDO_MERC_V1.pdf"
ASSETS_DIR = r"c:\IA\MERC\manuales\_assets_escudo"


def _find_browser() -> str:
    for p in CHROME_PATHS:
        if os.path.exists(p):
            return p
    raise FileNotFoundError("No se encontró Chrome ni Edge instalado para capturar pantallas.")


def build_workflow_diagram(out_path: str) -> Tuple[int, int]:
    """Generates a clean 5-step end-user workflow diagram for Phase 2 ESCUDO."""
    fig, ax = plt.subplots(figsize=(11.5, 2.55), dpi=180)
    fig.patch.set_facecolor("#0f172a")
    ax.set_facecolor("#0f172a")
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 26)
    ax.axis("off")

    ax.text(
        50,
        23.4,
        "FLUJO OPERATIVO DE FASE 2 · ESCUDO (T-0 · ANTES DEL IMPACTO)",
        ha="center",
        va="center",
        fontsize=10.5,
        fontweight="bold",
        color="#fbbf24",
        family="DejaVu Sans",
    )

    steps = [
        ("1", "Escenario y Ámbito", "Elige municipios,\nevento y preset\n(Sequía, Inundación...)", "#0ea5e9"),
        ("2", "Trigger y Buffer", "Ajusta umbral,\nventana (h/días) y\nbuffer por amenaza", "#f59e0b"),
        ("3", "Priorización Ética", "Balancea los 5 pesos\n(LPA-V, Pobreza,\nNiñez, Jef., Discap.)", "#ec4899"),
        ("4", "Presupuesto 3 Entes", "Configura montos,\ncupos y techo Q\nMIDES·MAGA·CONRED", "#10b981"),
        ("5", "Acta y Nómina NA", "Exporta Boletín,\ngenera firmas y\nbloquea Nómina NA", "#8b5cf6"),
    ]

    box_w = 16.2
    gap = 3.2
    start_x = 3.2
    for idx, (num, title, desc, color) in enumerate(steps):
        x = start_x + idx * (box_w + gap)
        y = 3.2
        h = 16.8
        card = FancyBboxPatch(
            (x, y),
            box_w,
            h,
            boxstyle="round,pad=0.35,rounding_size=1.1",
            facecolor="#1e293b",
            edgecolor=color,
            linewidth=1.8,
        )
        ax.add_patch(card)

        badge = FancyBboxPatch(
            (x + 0.8, y + h - 4.1),
            3.2,
            3.1,
            boxstyle="round,pad=0.15,rounding_size=0.8",
            facecolor=color,
            edgecolor="none",
        )
        ax.add_patch(badge)
        ax.text(
            x + 2.4,
            y + h - 2.55,
            num,
            ha="center",
            va="center",
            fontsize=9.5,
            fontweight="bold",
            color="#0f172a",
            family="DejaVu Sans",
        )
        ax.text(
            x + 4.8,
            y + h - 2.55,
            title,
            ha="left",
            va="center",
            fontsize=8.0,
            fontweight="bold",
            color="#f8fafc",
            family="DejaVu Sans",
        )
        ax.text(
            x + box_w / 2.0,
            y + 6.3,
            desc,
            ha="center",
            va="center",
            fontsize=7.3,
            color="#cbd5e1",
            linespacing=1.35,
            family="DejaVu Sans",
        )
        if idx < len(steps) - 1:
            ax.annotate(
                "",
                xy=(x + box_w + gap - 0.3, y + h / 2.0),
                xytext=(x + box_w + 0.3, y + h / 2.0),
                arrowprops=dict(arrowstyle="-|>", color="#fbbf24", lw=2.0, mutation_scale=13),
            )

    plt.tight_layout(pad=0.25)
    fig.savefig(out_path, dpi=180, facecolor=fig.get_facecolor())
    plt.close(fig)
    with Image.open(out_path) as im:
        return im.size


class CDPClient:
    def __init__(self, ws_url: str):
        self.ws_url = ws_url
        self.ws = None
        self._msg_id = 0

    async def __aenter__(self):
        self.ws = await websockets.connect(self.ws_url, max_size=64 * 1024 * 1024)
        return self

    async def __aexit__(self, exc_type, exc, tb):
        if self.ws:
            await self.ws.close()

    async def call(self, method: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        self._msg_id += 1
        cid = self._msg_id
        await self.ws.send(json.dumps({"id": cid, "method": method, "params": params or {}}))
        while True:
            raw = await self.ws.recv()
            msg = json.loads(raw)
            if msg.get("id") == cid:
                if "error" in msg:
                    raise RuntimeError(f"CDP error en {method}: {msg['error']}")
                return msg.get("result", {})

    async def eval_js(self, expr: str) -> Any:
        res = await self.call(
            "Runtime.evaluate",
            {"expression": f"(function(){{ {expr} }})()", "returnByValue": True, "awaitPromise": True},
        )
        exc = res.get("exceptionDetails")
        if exc:
            raise RuntimeError(f"JS error: {exc}")
        return res.get("result", {}).get("value")


def _load_font(size: int) -> ImageFont.ImageFont:
    for fp in (
        r"C:\Windows\Fonts\arialbd.ttf",
        r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\calibrib.ttf",
    ):
        if os.path.exists(fp):
            try:
                return ImageFont.truetype(fp, size=size)
            except Exception:
                pass
    return ImageFont.load_default()


def _annotate_and_resize(
    png_bytes: bytes,
    clip_w_css: float,
    clip_h_css: float,
    callouts: List[Tuple[int, float, float]],
    out_path: str,
    max_pdf_w_px: int = 1010,
    max_pdf_h_px: int = 580,
) -> Tuple[int, int]:
    """Draws numbered amber callout badges and resizes image cleanly for PDF embedding."""
    im = Image.open(io.BytesIO(png_bytes)).convert("RGBA")
    sx = im.width / max(1.0, clip_w_css)
    sy = im.height / max(1.0, clip_h_css)

    draw = ImageDraw.Draw(im)
    r = max(16, int(round(16 * sx * 0.75)))
    font = _load_font(max(16, int(round(15 * sx * 0.8))))

    for num, cx_rel, cy_rel in callouts:
        px = int(round(cx_rel * sx))
        py = int(round(cy_rel * sy))
        px = max(r + 6, min(im.width - r - 6, px))
        py = max(r + 6, min(im.height - r - 6, py))
        # Drop shadow + white border + amber badge
        draw.ellipse((px - r - 3, py - r - 3, px + r + 3, py + r + 3), fill=(15, 23, 42, 235))
        draw.ellipse((px - r - 1, py - r - 1, px + r + 1, py + r + 1), fill=(255, 255, 255, 255))
        draw.ellipse((px - r + 2, py - r + 2, px + r - 2, py + r - 2), fill=(245, 158, 11, 255))
        txt = str(num)
        bbox = draw.textbbox((0, 0), txt, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        draw.text((px - tw / 2, py - th / 2 - bbox[1] / 2), txt, fill=(15, 23, 42, 255), font=font)

    # Frame border
    draw.rectangle((0, 0, im.width - 1, im.height - 1), outline=(71, 85, 105, 255), width=2)

    # Proportional resize capped so Story.place() never overflows an A4 frame
    scale = min(max_pdf_w_px / im.width, max_pdf_h_px / im.height, 1.0)
    new_w = max(200, int(round(im.width * scale)))
    new_h = max(100, int(round(im.height * scale)))
    if (new_w, new_h) != im.size:
        im = im.resize((new_w, new_h), Image.Resampling.LANCZOS)

    im.convert("RGB").save(out_path, format="PNG", optimize=True)
    return new_w, new_h


async def _capture_region(
    cdp: CDPClient,
    region_js: str,
    callouts_js: str,
    out_path: str,
    pad: int = 8,
    max_pdf_h_px: int = 560,
) -> Tuple[int, int]:
    info = await cdp.eval_js(
        f"""
        const rect = ({region_js});
        if (!rect) return null;
        const pad = {pad};
        const x = Math.max(0, rect.left - pad);
        const y = Math.max(0, rect.top + window.scrollY - pad);
        const w = Math.min(1440 - x, rect.width + pad * 2);
        const h = Math.max(40, rect.height + pad * 2);
        const pts = ({callouts_js}) || [];
        const rel = pts
          .filter(p => p && p.el)
          .map(p => {{
            const r = p.el.getBoundingClientRect();
            const ax = p.anchor === 'tr' ? (r.right - 14) : p.anchor === 'tl' ? (r.left + 16) : (r.left + r.width / 2);
            const ay = p.anchor === 'tr' || p.anchor === 'tl' ? (r.top + window.scrollY + 14) : (r.top + window.scrollY + Math.min(20, r.height / 2));
            return [p.num, ax - x + (p.dx || 0), ay - y + (p.dy || 0)];
          }});
        return {{ x, y, w, h, rel }};
        """
    )
    if not info:
        raise RuntimeError(f"No se encontró el contenedor para {out_path}")

    shot = await cdp.call(
        "Page.captureScreenshot",
        {
            "format": "png",
            "clip": {"x": info["x"], "y": info["y"], "width": info["w"], "height": info["h"], "scale": 1},
            "captureBeyondViewport": True,
        },
    )
    png_bytes = base64.b64decode(shot["data"])
    return _annotate_and_resize(
        png_bytes,
        info["w"],
        info["h"],
        [(int(n), float(cx), float(cy)) for n, cx, cy in info["rel"]],
        out_path,
        max_pdf_h_px=max_pdf_h_px,
    )


async def capture_escudo_screenshots(assets_dir: str) -> Dict[str, Tuple[int, int]]:
    os.makedirs(assets_dir, exist_ok=True)
    sizes: Dict[str, Tuple[int, int]] = {}
    sizes["fig0"] = build_workflow_diagram(os.path.join(assets_dir, "fig0_flujo_escudo.png"))

    browser = _find_browser()
    profile_dir = tempfile.mkdtemp(prefix="merc_cdp_")
    proc = subprocess.Popen(
        [
            browser,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--disable-dev-shm-usage",
            f"--remote-debugging-port={CDP_PORT}",
            "--window-size=1440,3200",
            f"--user-data-dir={profile_dir}",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        ws_url = None
        for _ in range(40):
            try:
                r = httpx.get(f"http://127.0.0.1:{CDP_PORT}/json/list", timeout=1.5)
                targets = r.json()
                page_t = next((t for t in targets if t.get("type") == "page"), None)
                if page_t and page_t.get("webSocketDebuggerUrl"):
                    ws_url = page_t["webSocketDebuggerUrl"]
                    break
            except Exception:
                await asyncio.sleep(0.25)
        if not ws_url:
            raise RuntimeError("No se pudo conectar al navegador headless vía CDP.")

        async with CDPClient(ws_url) as cdp:
            await cdp.call("Page.enable")
            await cdp.call("Runtime.enable")
            await cdp.call(
                "Emulation.setDeviceMetricsOverride",
                {"width": 1440, "height": 3200, "deviceScaleFactor": 2, "mobile": False},
            )
            await cdp.call("Page.navigate", {"url": APP_URL})

            # Wait for React shell & switch to 02 · ESCUDO
            for _ in range(50):
                ready = await cdp.eval_js(
                    "return Array.from(document.querySelectorAll('button')).some(b => b.textContent.includes('02 · ESCUDO'));"
                )
                if ready:
                    break
                await asyncio.sleep(0.3)

            await cdp.eval_js(
                """
                const btn = Array.from(document.querySelectorAll('button')).find(b => b.textContent.includes('02 · ESCUDO'));
                if (btn) btn.click();
                """
            )

            # Wait for ESCUDO data + map + chart settle
            for _ in range(60):
                loaded = await cdp.eval_js(
                    """
                    const txt = document.body.innerText || '';
                    const hasPanel = txt.includes('Priorización Ética Convergente') && txt.includes('Boletín y Acta Digital');
                    const spin = document.querySelectorAll('[role="status"]').length;
                    return hasPanel && spin === 0;
                    """
                )
                if loaded:
                    break
                await asyncio.sleep(0.4)
            await asyncio.sleep(1.5)

            # Expand height to full document scrollHeight so nothing gets clipped
            full_h = await cdp.eval_js("return Math.max(2600, document.documentElement.scrollHeight + 120);")
            await cdp.call(
                "Emulation.setDeviceMetricsOverride",
                {"width": 1440, "height": int(full_h), "deviceScaleFactor": 2, "mobile": False},
            )
            await asyncio.sleep(0.4)

            # Fig 1: Cinta Operativa + Triggers + Ciclo de Lote
            sizes["fig1"] = await _capture_region(
                cdp,
                "document.querySelector('section.border-l-amber-500')?.getBoundingClientRect()",
                """
                (() => {
                  const sec = document.querySelector('section.border-l-amber-500');
                  if (!sec) return [];
                  const f = (sel, t) => Array.from(sec.querySelectorAll(sel)).find(e => e.textContent.includes(t));
                  return [
                    { num: 1, el: f('span', 'FASE 2 · ESCUDO'), anchor: 'tr', dx: 8, dy: -2 },
                    { num: 2, el: f('button', 'Sequía Comapa'), anchor: 'tl', dx: -12, dy: -4 },
                    { num: 3, el: f('label', 'Amenaza Trigger'), anchor: 'tr', dx: 6, dy: -4 },
                    { num: 4, el: f('button', '💾 Trigger'), anchor: 'tl', dx: -12, dy: 0 },
                    { num: 5, el: f('button', 'Guardar EN_TRAMITE'), anchor: 'tr', dx: 6, dy: -2 },
                  ];
                })()
                """,
                os.path.join(assets_dir, "fig1_cinta_triggers.png"),
                max_pdf_h_px=380,
            )

            # Fig 3: Map + Mirror RADAR Dashboard (captured while fully settled)
            sizes["fig3"] = await _capture_region(
                cdp,
                """
                (() => {
                  const mapHdr = Array.from(document.querySelectorAll('span')).find(s => s.textContent.includes('Visor Geoespacial Espejo RADAR'));
                  const grid = mapHdr?.closest('div.grid');
                  const mir = Array.from(document.querySelectorAll('h3')).find(h => h.textContent.includes('Dashboard Espejo de RADAR'))?.closest('section');
                  if (!grid || !mir) return null;
                  const rg = grid.getBoundingClientRect();
                  const rm = mir.getBoundingClientRect();
                  return { left: rg.left, top: rg.top, width: rg.width, height: Math.max(rm.bottom - rg.top, 640) };
                })()
                """,
                """
                (() => {
                  const f = (sel, t) => Array.from(document.querySelectorAll(sel)).find(e => e.textContent.includes(t));
                  const mir = f('h3', 'Dashboard Espejo de RADAR')?.closest('section');
                  const hogLbl = Array.from(mir?.querySelectorAll('div') || []).find(e => e.children.length === 0 && e.textContent.includes('Hogares Únicos'));
                  return [
                    { num: 1, el: f('button', 'Capas y Leyenda') || f('button', 'Todas'), anchor: 'tr', dx: 12, dy: 0 },
                    { num: 2, el: document.querySelector('canvas.maplibregl-canvas'), anchor: 'tl', dx: 26, dy: 26 },
                    { num: 3, el: hogLbl, anchor: 'tr', dx: 10, dy: -2 },
                    { num: 4, el: mir?.querySelector('canvas,svg'), anchor: 'tl', dx: 22, dy: 16 },
                    { num: 5, el: f('button', 'Mi Comunidad + pgRouting'), anchor: 'tl', dx: -14, dy: 0 },
                  ];
                })()
                """,
                os.path.join(assets_dir, "fig3_visor_espejo.png"),
                max_pdf_h_px=540,
            )

            # Fig 4: Priorización Ética + Asignación Acumulable + Aggregator
            sizes["fig4"] = await _capture_region(
                cdp,
                """
                (() => {
                  const hEth = Array.from(document.querySelectorAll('h3')).find(h => h.textContent.includes('Priorización Ética Convergente'))?.closest('section');
                  const hAsig = Array.from(document.querySelectorAll('h3')).find(h => h.textContent.includes('Asignación Acumulable'))?.closest('section');
                  if (!hEth || !hAsig) return null;
                  const r1 = hEth.getBoundingClientRect();
                  const r2 = hAsig.getBoundingClientRect();
                  return { left: r1.left, top: r1.top, width: r1.width, height: r2.bottom - r1.top };
                })()
                """,
                """
                (() => {
                  const f = (sel, t) => Array.from(document.querySelectorAll(sel)).find(e => e.textContent.includes(t));
                  const demLbl = Array.from(document.querySelectorAll('div')).find(e => e.children.length === 0 && e.textContent.includes('Demanda Total Requerida'));
                  return [
                    { num: 1, el: f('h3', 'Priorización Ética Convergente'), anchor: 'tr', dx: 16, dy: -2 },
                    { num: 2, el: f('button', 'Demanda Total (100%)'), anchor: 'tl', dx: -16, dy: 0 },
                    { num: 3, el: f('span', 'MIDES Bono'), anchor: 'tr', dx: 18, dy: 0 },
                    { num: 4, el: demLbl, anchor: 'tr', dx: 10, dy: 0 },
                    { num: 5, el: f('span', 'RshDynamicAggregator'), anchor: 'tr', dx: 18, dy: 0 },
                  ];
                })()
                """,
                os.path.join(assets_dir, "fig4_etica_presupuesto.png"),
                max_pdf_h_px=560,
            )

            # Fig 5: Boletín y Acta Digital MERC-PSA
            sizes["fig5"] = await _capture_region(
                cdp,
                """
                (() => {
                  const tab = Array.from(document.querySelectorAll('button')).find(b => b.textContent.includes('Boletín y Acta Digital'));
                  return tab?.closest('section')?.getBoundingClientRect();
                })()
                """,
                """
                (() => {
                  const sec = Array.from(document.querySelectorAll('button')).find(b => b.textContent.includes('Boletín y Acta Digital'))?.closest('section');
                  if (!sec) return [];
                  const fIn = (sel, t) => Array.from(sec.querySelectorAll(sel)).find(e => e.textContent.includes(t));
                  return [
                    { num: 1, el: fIn('button', 'Boletín y Acta Digital'), anchor: 'tr', dx: 8, dy: 0 },
                    { num: 2, el: fIn('button', 'PDF'), anchor: 'tl', dx: -12, dy: 0 },
                    { num: 3, el: fIn('label', 'Firmante MIDES'), anchor: 'tr', dx: 10, dy: -2 },
                    { num: 4, el: fIn('th', 'Programa Institucional'), anchor: 'tr', dx: 12, dy: 0 },
                  ];
                })()
                """,
                os.path.join(assets_dir, "fig5_boletin_acta.png"),
                max_pdf_h_px=480,
            )

            # Fig 6: Switch to Nómina Anticipatoria (NA) and expand 1st household row (read-only)
            await cdp.eval_js(
                """
                const btn = Array.from(document.querySelectorAll('button')).find(b => b.textContent.includes('Nómina Anticipatoria (NA)'));
                if (btn) btn.click();
                """
            )
            await asyncio.sleep(0.5)
            await cdp.eval_js(
                """
                const sec = Array.from(document.querySelectorAll('button')).find(b => b.textContent.includes('Nómina Anticipatoria (NA)'))?.closest('section');
                const rowBtn = Array.from(sec?.querySelectorAll('tbody button') || []).find(b => b.textContent.trim().startsWith('#'));
                if (rowBtn) rowBtn.click();
                """
            )
            await asyncio.sleep(0.8)

            full_h2 = await cdp.eval_js("return Math.max(2600, document.documentElement.scrollHeight + 120);")
            await cdp.call(
                "Emulation.setDeviceMetricsOverride",
                {"width": 1440, "height": int(full_h2), "deviceScaleFactor": 2, "mobile": False},
            )
            await asyncio.sleep(0.3)

            sizes["fig6"] = await _capture_region(
                cdp,
                """
                (() => {
                  const tab = Array.from(document.querySelectorAll('button')).find(b => b.textContent.includes('Nómina Anticipatoria (NA)'));
                  return tab?.closest('section')?.getBoundingClientRect();
                })()
                """,
                """
                (() => {
                  const sec = Array.from(document.querySelectorAll('button')).find(b => b.textContent.includes('Nómina Anticipatoria (NA)'))?.closest('section');
                  if (!sec) return [];
                  const fIn = (sel, t) => Array.from(sec.querySelectorAll(sel)).find(e => e.textContent.includes(t));
                  const intEl = Array.from(sec.querySelectorAll('div')).find(e => e.children.length === 0 && e.textContent.includes('Integrantes RSH'));
                  return [
                    { num: 1, el: fIn('button', 'MULTIPROGRAMA'), anchor: 'tr', dx: 10, dy: 0 },
                    { num: 2, el: sec.querySelector('select'), anchor: 'tl', dx: -14, dy: 0 },
                    { num: 3, el: fIn('th', 'Puntaje Ético'), anchor: 'tr', dx: 10, dy: 0 },
                    { num: 4, el: intEl, anchor: 'tr', dx: 12, dy: 0 },
                    { num: 5, el: fIn('button', 'Siguiente ▶'), anchor: 'tl', dx: -14, dy: 0 },
                  ];
                })()
                """,
                os.path.join(assets_dir, "fig6_nomina_na.png"),
                max_pdf_h_px=560,
            )

            # Fig 2 LAST: Open Per-Hazard Buffer popover temporarily (without mutating DB)
            await cdp.eval_js(
                """
                const sec = document.querySelector('section.border-l-amber-500');
                const btn = Array.from(sec.querySelectorAll('button')).find(b => b.textContent.includes('Por Amenaza'));
                if (btn) btn.click();
                """
            )
            await asyncio.sleep(0.5)
            sizes["fig2"] = await _capture_region(
                cdp,
                """
                (() => {
                  const sec = document.querySelector('section.border-l-amber-500');
                  const pop = sec?.querySelector('div.z-40.merc-panel');
                  const bar = Array.from(sec?.querySelectorAll('button') || []).find(b => b.textContent.includes('Por Amenaza'))?.closest('div.relative');
                  if (!pop || !bar) return null;
                  const r1 = bar.getBoundingClientRect();
                  const r2 = pop.getBoundingClientRect();
                  return {
                    left: Math.min(r1.left, r2.left),
                    top: Math.min(r1.top, r2.top),
                    width: Math.max(r1.right, r2.right) - Math.min(r1.left, r2.left) + 120,
                    height: Math.max(r1.bottom, r2.bottom) - Math.min(r1.top, r2.top)
                  };
                })()
                """,
                """
                (() => {
                  const sec = document.querySelector('section.border-l-amber-500');
                  const pop = sec?.querySelector('div.z-40.merc-panel');
                  if (!pop) return [];
                  const fIn = (sel, t) => Array.from(pop.querySelectorAll(sel)).find(e => e.textContent.includes(t));
                  return [
                    { num: 1, el: fIn('button', 'Uniforme'), anchor: 'tl', dx: -14, dy: -4 },
                    { num: 2, el: fIn('span', 'Inundación'), anchor: 'tr', dx: 12, dy: -2 },
                    { num: 3, el: fIn('button', 'Técnico'), anchor: 'tl', dx: -14, dy: -4 },
                  ];
                })()
                """,
                os.path.join(assets_dir, "fig2_buffer_por_amenaza.png"),
                max_pdf_h_px=520,
            )

    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        shutil.rmtree(profile_dir, ignore_errors=True)

    return sizes


CSS = r"""
* {
  box-sizing: border-box;
}
body {
  font-family: Helvetica, Arial, sans-serif;
  font-size: 8.6pt;
  line-height: 1.36;
  color: #0f172a;
}
code {
  font-family: "Courier New", Courier, monospace;
  font-size: 7.8pt;
  background-color: #fef3c7;
  color: #92400e;
  padding: 1px 3px;
}
.cover {
  background-color: #0f172a;
  color: #f8fafc;
  padding: 12px 16px;
  border-top: 6px solid #f59e0b;
  margin-bottom: 8px;
}
.cover-tag {
  display: inline-block;
  background-color: #f59e0b;
  color: #0f172a;
  font-weight: bold;
  font-size: 7.8pt;
  padding: 2px 7px;
  margin-bottom: 5px;
}
.cover h1 {
  margin: 4px 0 5px 0;
  font-size: 16pt;
  color: #ffffff;
  line-height: 1.2;
}
.cover p {
  margin: 0;
  font-size: 8.8pt;
  color: #cbd5e1;
}
.meta-strip {
  background-color: #fffbeb;
  border: 1px solid #fcd34d;
  padding: 7px 10px;
  font-size: 7.9pt;
  color: #78350f;
  margin-bottom: 10px;
}
h2 {
  font-size: 11.6pt;
  color: #92400e;
  border-bottom: 2px solid #f59e0b;
  padding-bottom: 3px;
  margin: 10px 0 6px 0;
}
h3 {
  font-size: 9.7pt;
  color: #1e293b;
  margin: 8px 0 4px 0;
}
p {
  margin: 0 0 5px 0;
}
ul, ol {
  margin: 3px 0 7px 0;
  padding-left: 16px;
}
li {
  margin-bottom: 3px;
}
table {
  width: 100%;
  border-spacing: 0;
  margin: 5px 0 9px 0;
  font-size: 8pt;
}
td {
  padding: 3.4px 5px;
  border: 1px solid #cbd5e1;
  vertical-align: top;
}
td.th-cell {
  background-color: #0f172a;
  color: #f8fafc;
  font-weight: bold;
  border: 1px solid #334155;
  padding: 4px 5px;
}
.fig-box {
  background-color: #f8fafc;
  border: 1px solid #cbd5e1;
  padding: 5px;
  margin: 5px 0 7px 0;
  text-align: center;
}
.fig-cap {
  font-size: 7.6pt;
  color: #475569;
  font-weight: bold;
  margin-top: 3px;
  text-align: left;
}
.card {
  border: 1px solid #cbd5e1;
  border-left: 4px solid #f59e0b;
  background-color: #f8fafc;
  padding: 5.5px 9px;
  margin: 4px 0 6px 0;
}
.card-info {
  border: 1px solid #bae6fd;
  border-left: 4px solid #0ea5e9;
  background-color: #f0f9ff;
  padding: 5.5px 9px;
  margin: 4px 0 6px 0;
}
.card-sec {
  border: 1px solid #fda4af;
  border-left: 4px solid #e11d48;
  background-color: #fff1f2;
  padding: 5.5px 9px;
  margin: 4px 0 6px 0;
}
.num-pill {
  background-color: #f59e0b;
  color: #0f172a;
  font-weight: bold;
  padding: 0 4px;
  font-size: 7.6pt;
}
"""


def _img_tag(filename: str, size_px: Tuple[int, int], max_w_pt: int = 495, max_h_pt: float = 245.0) -> str:
    w_px, h_px = size_px
    scale = min(max_w_pt / max(1, w_px), max_h_pt / max(1, h_px), 0.5)
    w_pt = max(120, int(round(w_px * scale)))
    h_pt = max(60, int(round(h_px * scale)))
    return f'<img src="{filename}" width="{w_pt}" height="{h_pt}"/>'


def build_sections(sizes: Dict[str, Tuple[int, int]], fecha: str) -> List[str]:
    img0 = _img_tag("fig0_flujo_escudo.png", sizes["fig0"], max_w_pt=490, max_h_pt=105.0)
    img1 = _img_tag("fig1_cinta_triggers.png", sizes["fig1"], max_w_pt=495, max_h_pt=185.0)
    img2 = _img_tag("fig2_buffer_por_amenaza.png", sizes["fig2"], max_w_pt=485, max_h_pt=225.0)
    img3 = _img_tag("fig3_visor_espejo.png", sizes["fig3"], max_w_pt=495, max_h_pt=245.0)
    img4 = _img_tag("fig4_etica_presupuesto.png", sizes["fig4"], max_w_pt=495, max_h_pt=245.0)
    img5 = _img_tag("fig5_boletin_acta.png", sizes["fig5"], max_w_pt=495, max_h_pt=200.0)
    img6 = _img_tag("fig6_nomina_na.png", sizes["fig6"], max_w_pt=495, max_h_pt=225.0)

    sec1 = f"""<!DOCTYPE html><html lang="es"><body>
<div class="cover">
  <div class="cover-tag">PLATAFORMA MERC V1.1 · MANUAL OPERATIVO PARA USUARIO FINAL</div>
  <h1>Fase 02 · ESCUDO (T-0 · Acción Anticipatoria)</h1>
  <p>Guía práctica ilustrada para comprender cada botón, filtro, deslizador, cálculo financiero, mapa espejo y salida oficial de la pantalla ESCUDO.</p>
</div>

<div class="meta-strip">
  <b>Acceso web:</b> <code>http://127.0.0.1:8000/</code> &nbsp;|&nbsp;
  <b>Pestaña:</b> <code>🛡️ 02 · ESCUDO (T-0 · P2)</code> &nbsp;|&nbsp;
  <b>Instituciones:</b> MIDES · MAGA · SE-CONRED &nbsp;|&nbsp;
  <b>Actualizado:</b> {fecha}
</div>

<h2>1. ¿Qué es ESCUDO y para qué sirve?</h2>
<p><b>ESCUDO</b> es el módulo de <b>Acción Anticipatoria (T-0)</b> de la Plataforma MERC. Se utiliza <b>antes</b> de que una amenaza golpee de lleno a la población (por ejemplo, 48 horas antes de una crecida o con 15 días de anticipación en sequía) para convertir el pronóstico territorial de RADAR en <b>ayuda concreta y presupuestada</b>.</p>

<div class="card">
  <b>En palabras sencillas, ESCUDO responde 4 preguntas clave para la toma de decisiones:</b>
  <ol>
    <li><b>¿Qué familias corren más peligro?</b> Toma las comunidades expuestas de RADAR y las ordena éticamente (LPA-V, pobreza extrema, niñez, jefatura femenina y discapacidad).</li>
    <li><b>¿Qué programa le corresponde a cada hogar?</b> Determina automáticamente quién califica a Bono MIDES, Insumos MAGA, Kit CONRED o varios a la vez.</li>
    <li><b>¿Cuánto dinero cuesta y hasta dónde alcanza el presupuesto?</b> Compara la demanda real (100%) contra los cupos y techos en Quetzales disponibles, mostrando la <b>brecha financiera</b>.</li>
    <li><b>¿Cómo se formaliza la entrega?</b> Genera el <b>Boletín y Acta Digital MERC-PSA</b> con firmas y congela la <b>Nómina Anticipatoria (NA)</b> lista para transferir o entregar en campo.</li>
  </ol>
</div>

<div class="fig-box">
  {img0}
  <div class="fig-cap">Figura 0. Ruta operativa recomendada en 5 pasos dentro de la pantalla ESCUDO.</div>
</div>

<h2>2. Barra Superior Global (Contexto antes de operar ESCUDO)</h2>
<p>En la parte más alta de la plataforma siempre verás la cinta global de control. Antes de analizar un evento en ESCUDO, revisa estos ajustes:</p>
<table>
  <tr><td class="th-cell" style="width:26%;">Control Superior</td><td class="th-cell">¿Qué significa y para qué sirve?</td></tr>
  <tr><td><b>Selector de Fases (01 a 04)</b></td><td>Cambia entre <b>RADAR</b> (pronóstico T-1), <b>ESCUDO</b> (acción anticipatoria T-0), <b>BRÚJULA</b> (correlación post-evento con EDAN) y <b>DELTA</b> (recuperación y RSH2).</td></tr>
  <tr><td><b>Municipios / Omnibox</b></td><td>Define el territorio de análisis (por ejemplo <code>[1607] Panzós</code> y <code>[1909] Estanzuela</code>, o <code>[2211] Comapa</code>). Todo el cálculo de hogares, mapas y presupuestos se restringe a los municipios activos.</td></tr>
  <tr><td><b>Selector de Evento</b></td><td>Elige el evento oficial en curso (ej. <code>EVT-2026-POL-01</code> o <code>EVT-2026-SEQ-04</code>). Cada evento conserva su propio estado de lote, firmas y boletas.</td></tr>
  <tr><td><b>Vista: Mapa / Split / Tablero</b></td><td><b>Split</b> muestra el mapa a la izquierda y los tableros a la derecha. <b>Mapa</b> amplía el visor geoespacial a pantalla completa; <b>Tablero</b> oculta el mapa para trabajar cómodo en tablas y simulaciones.</td></tr>
  <tr><td><b>Rol / Institución / PII</b></td><td>Muestra el usuario activo (MIDES o CONRED). Por seguridad, los nombres y CUI aparecen enmascarados hasta que un <code>validador_pii</code> o <code>admin</code> desbloquee temporalmente la vista nominal (15 min) registrando un número de Oficio.</td></tr>
</table>
</body></html>"""

    sec2 = f"""<!DOCTYPE html><html lang="es"><body>
<h2>3. Cinta Operativa de ESCUDO, Presets y Triggers Técnicos</h2>
<p>Al abrir ESCUDO verás una franja superior con borde ámbar. Esta franja te indica el estado del evento y te permite configurar qué alerta oficial dispara la acción anticipatoria.</p>

<div class="fig-box">
  {img1}
  <div class="fig-cap">Figura 1. Cinta operativa de ESCUDO: insignias de estado (1), presets rápidos (2), trigger editable (3-4) y acciones de lote (5).</div>
</div>

<table>
  <tr><td class="th-cell" style="width:10%;">N°</td><td class="th-cell" style="width:28%;">Opción en pantalla</td><td class="th-cell">¿Qué significa y para qué sirve?</td></tr>
  <tr>
    <td><span class="num-pill">1</span></td>
    <td><b>Insignias de Estado</b><br/><code>Corte RADAR</code> · <code>Estado Lote</code></td>
    <td><b>Corte RADAR Convergente:</b> indica el corte congelado (o cálculo vivo) usado como base de vulnerabilidad LPA-V.<br/><b>Estado Lote:</b> muestra si la nómina está en <code>SIMULACIÓN</code>, <code>EN_TRAMITE</code>, <code>DESEMBOLSADO</code> (con candado y folio SHA) o <code>CANCELADO_SIN_IMPACTO</code>. Si el evento es súbito sin aviso previo, aparece la etiqueta <code>SIN_ESCUDO</code>.</td>
  </tr>
  <tr>
    <td><span class="num-pill">2</span></td>
    <td><b>Botones Preset Rápido</b><br/>Sequía Comapa / Polochic / Ciclón / Súbito</td>
    <td>Atajos de 1 clic para cargar escenarios reales completos (cambian automáticamente evento, municipio, amenaza y buffer):<br/>• <b>Sequía Comapa (15 días):</b> activa <code>EVT-2026-SEQ-04</code> en Comapa <code>[2211]</code> con filtro <code>SEQUIA</code>.<br/>• <b>Polochic (48 horas):</b> activa <code>EVT-2026-POL-01</code> en Panzós + Estanzuela con <code>INUNDACION</code>.<br/>• <b>Ciclón Disipado / Súbito Sin Escudo:</b> muestran cómo responde ESCUDO cuando la amenaza se disipa antes de golpear o cuando ocurre un sismo repentino sin tiempo de anticipación.</td>
  </tr>
  <tr>
    <td><span class="num-pill">3</span></td>
    <td><b>Amenaza Trigger</b> y<br/><b>Fuente Oficial</b></td>
    <td><b>Amenaza Trigger:</b> filtra las amenazas analizadas en el mapa y en los cálculos (<code>ALL</code> Multi-Amenaza, <code>SEQUIA</code>, <code>INUNDACION</code>, <code>DESLIZAMIENTO</code> o <code>SISMO</code>).<br/><b>Fuente Oficial:</b> indica qué institución emite la alerta técnica (<code>INSIVUMEH</code>, <code>CONRED</code> o <code>INSIVUMEH + CONRED</code>).</td>
  </tr>
  <tr>
    <td><span class="num-pill">4</span></td>
    <td><b>Umbral Técnico</b>, <b>Ventana</b>, <b>LPA-V ≥</b> y <b>💾 Trigger</b></td>
    <td><b>Umbral Técnico Editable:</b> texto oficial de la regla meteorológica o sísmica que justifica activar el apoyo (ej. <i>"Caudal río Polochic sobre nivel de alerta"</i>). Se imprime en el Acta Digital.<br/><b>Ventana (horas / días):</b> tiempo de anticipación antes del impacto (ej. 48 horas o 15 días).<br/><b>LPA-V ≥ (0 a 100):</b> puntaje mínimo de vulnerabilidad que debe tener un hogar para ser elegible. Si pones <code>50</code>, solo entran hogares con LPA-V ≥ 50.<br/><b>💾 Trigger:</b> guarda permanentemente estos parámetros para ese tipo de amenaza en PostgreSQL (requiere rol técnico o admin).</td>
  </tr>
  <tr>
    <td><span class="num-pill">5</span></td>
    <td><b>Ciclo de Lote</b> y<br/><b>Boleta EDAN Pre-Cargada</b></td>
    <td>Botones para formalizar o cancelar el lote de ayuda (ver detalle completo en Sección 4) y botones verdes para descargar la <b>Boleta EDAN Pre-Cargada (.xlsx / .csv)</b> con los hogares priorizados listos para verificación de campo.</td>
  </tr>
</table>
</body></html>"""

    sec3 = f"""<!DOCTYPE html><html lang="es"><body>
<h2>4. Control de Buffer (Uniforme / Por Amenaza) y Ciclo de Vida del Lote</h2>
<p>Justo debajo de los triggers está el control de <b>Buffer Espacial</b> junto a los botones que definen el estado oficial del lote de ayuda anticipatoria.</p>

<div class="fig-box">
  {img2}
  <div class="fig-cap">Figura 2. Control de Buffer con modo Por Amenaza abierto: conmutador de modo y unidad (1), radios independientes por amenaza (2) y presets rápidos (3).</div>
</div>

<h3>4.1 ¿Qué es el Buffer y cómo se usa por amenaza?</h3>
<ul>
  <li><b>Núcleo (0 m):</b> incluye únicamente hogares cuyas viviendas caen <b>dentro</b> del polígono de amenaza.</li>
  <li><b>Buffer (&gt; 0 m):</b> agrega un anillo de seguridad alrededor de la amenaza (en metros o kilómetros, hasta 25 km) para proteger a familias muy cercanas al cauce, ladera o falla.</li>
  <li><b>Modo Uniforme <span class="num-pill">1</span>:</b> aplica el mismo radio a todas las amenazas (presets rápidos <code>0m</code>, <code>500m</code>, <code>1km</code>, <code>2km</code>, <code>5km</code> o slider exacto).</li>
  <li><b>Modo ⚡ Por Amenaza <span class="num-pill">2</span>:</b> permite asignar radios distintos en un análisis multi-amenaza; por ejemplo, <code>1.5 km</code> para Sismo, <code>1 km</code> para Inundación, <code>500 m</code> para Deslizamiento y <code>0 m</code> para Sequía. Cada anillo se dibuja con su color en el mapa.</li>
  <li><b>Botones rápidos <span class="num-pill">3</span>:</b> <code>📐 Técnico</code> carga valores sugeridos (1000m / 500m / 0m / 1500m); <code>🟰 Igualar</code> copia el radio uniforme a los 4; <code>0m Todos</code> deja solo núcleo directo.</li>
</ul>

<h3>4.2 ¿Para qué sirve cada botón del Ciclo de Lote?</h3>
<table>
  <tr><td class="th-cell" style="width:31%;">Botón</td><td class="th-cell">Efecto operativo y en el resto de la plataforma</td></tr>
  <tr><td><b>⏳ Guardar EN_TRAMITE</b></td><td>Guarda en base de datos la simulación actual (montos, cupos, pesos éticos, firmas y narrativa) como borrador en trámite. <b>No bloquea</b> la nómina, por lo que puedes seguir editando. En Fase 4 DELTA, los montos en trámite <b>no se descuentan</b> de la brecha de recuperación hasta que se desembolsen.</td></tr>
  <tr><td><b>✓ Marcar DESEMBOLSADO y Bloquear NA</b></td><td><b>Cierre oficial:</b> guarda la Nómina Anticipatoria (NA), genera un sello criptográfico (<code>folio_hash_bloqueo</code>), congela la lista de beneficiarios para evitar alteraciones, sincroniza los hogares hacia <b>Fase 3 BRÚJULA</b> y habilita el descuento financiero en <b>Fase 4 DELTA</b>.</td></tr>
  <tr><td><b>✕ CANCELADO_SIN_IMPACTO</b></td><td>Se usa cuando el fenómeno se disipa o desvía sin causar daños. Deja constancia auditada de la cancelación preventiva con monto desembolsado <code>Q 0</code>.</td></tr>
  <tr><td><b>🔓 Desbloquear Listado (Admin)</b></td><td>Solo visible para el rol <b>Admin</b> cuando un listado ya está bloqueado. Solicita un motivo escrito (auditado en bitácora) para reabrir la nómina y permitir ajustes extraordinarios.</td></tr>
  <tr><td><b>📋 Boleta EDAN Pre-Cargada (.xlsx / .csv)</b></td><td>Descarga una plantilla oficial para brigadas en campo con la lista priorizada por ESCUDO, lista para cotejar daños reales en Fase 3 BRÚJULA.</td></tr>
</table>
</body></html>"""

    sec4 = f"""<!DOCTYPE html><html lang="es"><body>
<h2>5. Visor Geoespacial y Dashboard Espejo de RADAR (T-1 → T-0)</h2>
<p>ESCUDO muestra lado a lado el mapa geoespacial y un resumen espejo de RADAR para que nunca pierdas de vista el territorio mientras simulas el presupuesto.</p>

<div class="fig-box">
  {img3}
  <div class="fig-cap">Figura 3. Barra GIS y Visor WebGL (1-2) junto al Dashboard Espejo de RADAR: selector de estrato y KPIs (3), gráfica de partición (4) y comunidades (5).</div>
</div>

<table>
  <tr><td class="th-cell" style="width:10%;">N°</td><td class="th-cell" style="width:27%;">Elemento</td><td class="th-cell">¿Qué muestra y cómo se utiliza?</td></tr>
  <tr>
    <td><span class="num-pill">1</span></td>
    <td><b>Barra GIS del Mapa</b></td>
    <td>Permite filtrar la amenaza mostrada, cambiar entre vista <b>3D / 2D</b>, dibujar nuevas zonas de peligro (polígono, línea, punto por coordenada), conectar capas <b>WFS</b> externas, subir un <b>Shapefile (.zip)</b> y encender/apagar capas o ver la leyenda en <b>Capas y Leyenda</b>.</td>
  </tr>
  <tr>
    <td><span class="num-pill">2</span></td>
    <td><b>Lienzo WebGL y Contador</b></td>
    <td>Muestra municipios, ríos, cultivos, polígonos de amenaza, anillos de buffer diferenciados por color, hexágonos H3 de concentración, albergues y puntos de hogar (ocultos para el rol <i>visualizador</i>). Arriba a la derecha muestra el total de hogares expuestos recalculado en vivo.</td>
  </tr>
  <tr>
    <td><span class="num-pill">3</span></td>
    <td><b>Selector Estrato t0 y<br/>5 Tarjetas KPI Espejo</b></td>
    <td><b>Estrato t0:</b> elige la medición socioeconómica de referencia (<code>PMT Oficial</code>, <code>NBI</code> o <code>IPM Mixto</code>).<br/>• <b>Hogares Únicos / Personas:</b> conteo deduplicado (un hogar en dos amenazas se cuenta una sola vez), separado en Núcleo vs. Buffer.<br/>• <b>Traslape Multi-Amenaza:</b> hogares golpeados por 2 o más amenazas a la vez.<br/>• <b>Cultivos [Dato Demo]:</b> hectáreas y manzanas agrícolas intersectadas (clave para elegibilidad de MAGA).<br/>• <b>Albergues Esfera:</b> capacidad segura disponible y déficit estimado frente a la demanda.</td>
  </tr>
  <tr>
    <td><span class="num-pill">4</span></td>
    <td><b>Gráfica de Partición Exclusiva</b></td>
    <td>Desglosa visualmente qué proporción de hogares corresponde exclusivamente a una amenaza (Inundación, Deslizamiento, Sequía o Sismo) y cuántos están en <b>Traslape Multi-Amenaza</b>, sumando exactamente el 100% sin duplicados.</td>
  </tr>
  <tr>
    <td><span class="num-pill">5</span></td>
    <td><b>Comunidades Espejo y<br/>🏘️ Mi Comunidad + pgRouting</b></td>
    <td>Lista las comunidades (<code>ig6_cod_poblado</code>) con más hogares expuestos. Al hacer clic en una comunidad o en <b>Mi Comunidad + pgRouting</b> se abre una ficha con el cálculo de ruta óptima de evacuación por carretera/caminata hacia el albergue apto más cercano.</td>
  </tr>
</table>
</body></html>"""

    sec5 = f"""<!DOCTYPE html><html lang="es"><body>
<h2>6. Priorización Ética Convergente y Simulador Presupuestario</h2>
<p>Este es el corazón analítico de ESCUDO: decide <b>en qué orden</b> se atiende a las familias cuando el presupuesto no alcanza para cubrir el 100% y calcula cuánto dinero falta.</p>

<div class="fig-box">
  {img4}
  <div class="fig-cap">Figura 4. Panel de Priorización Ética (1) y Simulador de Asignación Acumulable MIDES + MAGA + CONRED con Brecha Financiera (2-5).</div>
</div>

<h3>6.1 Priorización Ética Convergente <span class="num-pill">1</span> (0–100 puntos)</h3>
<p>En la parte superior verás cuántas familias tienen <b>Pobreza Extrema</b>, <b>Niñez (Ley PINA)</b>, <b>Jefatura Femenina [Demo]</b> y <b>Discapacidad [Demo]</b>. Debajo hay <b>5 deslizadores</b> que ajustan la importancia relativa de cada criterio para calcular el <b>Puntaje Ético ESCUDO</b> (el sistema los normaliza automáticamente para que siempre sumen 100%):</p>
<ul>
  <li><b>LPA-V Congelada (predeterminado 55%):</b> respeta la severidad de exposición y vulnerabilidad heredada de RADAR.</li>
  <li><b>Pobreza Extrema (15%):</b> da prioridad adicional a los hogares más pobres en RSH.</li>
  <li><b>Niñez / Sin Adulto (12%):</b> prioriza hogares con menores de edad y especialmente hogares sin adulto registrado (protección Ley PINA).</li>
  <li><b>Jefatura Femenina (9%) y Discapacidad (9%):</b> refuerzan la prelación para hogares liderados por mujeres o con personas con discapacidad.</li>
</ul>
<p>Cuanto más alto el puntaje ético, más arriba aparece el hogar en la Nómina Anticipatoria (<code>#1, #2, #3...</code>) y antes recibe cupo.</p>

<h3>6.2 Reglas de Elegibilidad por Programa <span class="num-pill">3</span></h3>
<table>
  <tr><td class="th-cell" style="width:22%;">Programa</td><td class="th-cell" style="width:28%;">¿Qué hogares califican?</td><td class="th-cell">Opciones configurables</td></tr>
  <tr><td><b>MIDES Bono</b><br/>(Asistencia Social)</td><td>Hogares en Pobreza o Pobreza Extrema, o con niñez, sin adulto, jefatura femenina o discapacidad (y LPA-V ≥ umbral).</td><td>Casilla activar/desactivar · <b>Monto Q</b> por hogar (predet. <code>Q 800</code>) · <b>Cupo Hog.</b> máximo (predet. <code>2,500</code>).</td></tr>
  <tr><td><b>MAGA Insumos</b><br/>(Apoyo Agropecuario)</td><td>Hogares registrados como agrícolas o con hectáreas de cultivo (<code>es_agricola</code> o <code>ha_cultivo &gt; 0</code>).</td><td>Casilla activar/desactivar · <b>Monto Q</b> por hogar (predet. <code>Q 650</code>) · <b>Cupo Hog.</b> máximo (predet. <code>1,800</code>).</td></tr>
  <tr><td><b>CONRED Kit</b><br/>(Kit Humanitario)</td><td>Hogares en zona de <b>Núcleo directo</b> o con severidad de amenaza <b>ALTA</b>.</td><td>Casilla activar/desactivar · <b>Monto Q</b> por hogar (predet. <code>Q 450</code>) · <b>Cupo Hog.</b> máximo (predet. <code>2,000</code>).</td></tr>
</table>

<h3>6.3 Modos de Presupuesto, Brecha, Agregador e IA <span class="num-pill">2</span> <span class="num-pill">4</span> <span class="num-pill">5</span></h3>
<ul>
  <li><b>Casilla "Acumulable en 1 hogar" <span class="num-pill">2</span>:</b> si está marcada, un mismo hogar agrícola en núcleo de inundación y pobreza extrema puede recibir <b>MIDES + MAGA + CONRED</b> a la vez. Si la desmarcas, cada hogar recibe únicamente el programa de mayor monto al que califique.</li>
  <li><b>Demanda Total (100%) vs. Techo de Cupos / Presupuesto Q <span class="num-pill">2</span>:</b> en <i>Demanda Total</i> se simula cuánto costaría atender al 100% de elegibles (brecha = Q 0). En <i>Techo de Cupos / Presupuesto Q</i> se aplican los límites de cupos por institución y el <b>Techo Presupuesto Global Q</b> (si pones <code>0</code>, solo aplican los cupos individuales; si pones ej. <code>Q 2,000,000</code>, se detiene la asignación cuando se agota ese fondo).</li>
  <li><b>Indicadores Financieros y Barra Verde/Roja <span class="num-pill">4</span>:</b> muestra la <b>Demanda Total Requerida</b>, el <b>Presupuesto Cubierto</b> (% verde), la <b>Brecha Financiera</b> (dinero faltante para cubrir a los hogares elegibles que quedaron sin cupo) y cuántos hogares reciben apoyo <b>Multiprograma (≥2 programas)</b>.</li>
  <li><b>📊 RshDynamicAggregator <span class="num-pill">5</span>:</b> resume variables reales del padrón (personas, menores, ingresos, hectáreas, etc.) usando 7 operaciones estadísticas: <code>SUM</code> (suma), <code>COUNT</code> (conteo), <code>COUNT_GT0</code> (hogares &gt; 0), <code>AVG</code> (promedio), <code>MIN</code>, <code>MAX</code> y <code>PCT</code> (porcentaje).</li>
  <li><b>🤖 Asistente Analítico Local Ollama <span class="num-pill">5</span>:</b> cuando el motor de IA local está en línea, el botón <b>✨ Generar Interpretación IA (Sin PII)</b> redacta automáticamente un resumen ejecutivo de brechas y prioridades usando <b>únicamente cifras agregadas</b> (cero nombres ni CUI) que luego se incluye en el Boletín PDF.</li>
</ul>
</body></html>"""

    sec6 = f"""<!DOCTYPE html><html lang="es"><body>
<h2>7. Salidas Oficiales: Boletín-Acta MERC-PSA y Nómina Anticipatoria</h2>
<p>En la parte inferior de la pantalla encuentras las dos pestañas de salida oficial y los 5 formatos de descarga con Sello Forense.</p>

<div class="fig-box">
  {img5}
  <div class="fig-cap">Figura 5. Pestaña Boletín y Acta Digital MERC-PSA: selector de salida (1), descargas (2), firmantes editables (3) y resumen por programa (4).</div>
</div>

<h3>7.1 Boletín y Acta Digital de Activación MERC-PSA (Figura 5)</h3>
<ul>
  <li><b>Pestañas de Salida <span class="num-pill">1</span>:</b> alterna entre el documento institucional (<i>Boletín y Acta</i>) y la lista nominal de beneficiarios (<i>Nómina Anticipatoria NA</i>).</li>
  <li><b>Botones de Exportación <span class="num-pill">2</span>:</b>
    <ul>
      <li><b>PDF / JPG 300DPI:</b> documento ejecutivo listo para firma o envío por WhatsApp/correo, con mapa cartográfico, tabla de brechas, narrativa IA y firmas.</li>
      <li><b>XLSX / CSV:</b> hojas de cálculo auditables (protegidas contra inyección de fórmulas) con el desglose financiero o la nómina prioritaria completa.</li>
      <li><b>GPKG (32616):</b> archivo GeoPackage SIG en proyección UTM 16N para abrir directamente en QGIS o ArcGIS.</li>
    </ul>
  </li>
  <li><b>Firmantes y Observaciones <span class="num-pill">3</span>:</b> campos editables para consignar los nombres o direcciones firmantes de <b>MIDES</b>, <b>MAGA</b> y <b>CONRED</b>, más las observaciones del comité de activación.</li>
  <li><b>Tabla Desglose por Programa <span class="num-pill">4</span>:</b> compara para cada institución el monto unitario, hogares elegibles, cubiertos, en brecha y montos en Quetzales.</li>
</ul>

<div class="fig-box">
  {img6}
  <div class="fig-cap">Figura 6. Pestaña Nómina Anticipatoria (NA): filtros (1), fuente de datos (2), tabla priorizada (3), integrantes Ley PINA (4) y paginación (5).</div>
</div>

<h3>7.2 Nómina Anticipatoria (NA) con Listado Bloqueado (Figura 6)</h3>
<table>
  <tr><td class="th-cell" style="width:10%;">N°</td><td class="th-cell" style="width:26%;">Control</td><td class="th-cell">¿Qué significa y para qué sirve?</td></tr>
  <tr><td><span class="num-pill">1</span></td><td><b>Filtros de la Nómina</b><br/><code>ALL</code> · <code>CUBIERTO</code> · <code>MULTIPROGRAMA</code> · <code>BRECHA</code></td><td>Filtra rápidamente la tabla: <b>ALL</b> muestra todos los elegibles; <b>CUBIERTO</b> solo hogares que alcanzaron al menos 1 programa; <b>MULTIPROGRAMA</b> quienes reciben 2 o 3 apoyos simultáneos; <b>BRECHA</b> los hogares que califican pero quedaron sin cupo o presupuesto.</td></tr>
  <tr><td><span class="num-pill">2</span></td><td><b>Selector Fuente</b></td><td><b>Simulación Parametrizable:</b> muestra en tiempo real el resultado de tus sliders y techos.<br/><b>Listado Bloqueado Guardado en BD:</b> muestra la foto oficial ya congelada y bloqueada cuando se presionó <i>DESEMBOLSADO y Bloquear NA</i>.</td></tr>
  <tr><td><span class="num-pill">3</span></td><td><b>Columnas de Prelación</b></td><td>Muestra el orden (<code>#</code>), titular (enmascarado o nominal según RBAC), comunidad, <code>LPA-V</code>, <b>Puntaje Ético</b>, <b>Programas Asignados</b> (verde), <b>Brecha</b> (rojo), <b>Monto Q</b> y <b>Estado</b> (con candado 🔒 si está bloqueado).</td></tr>
  <tr><td><span class="num-pill">4</span></td><td><b>Despliegue de Integrantes (Ley PINA)</b></td><td>Al hacer clic en el nombre de un hogar (ej. <code>#3418</code>), se despliegan sus integrantes reales de <code>rsh_personas</code>. <b>Doble candado:</b> cualquier menor de edad permanece protegido con la etiqueta <code>[MENOR LEY PINA]</code> y nunca expone nombre ni CUI completo.</td></tr>
  <tr><td><span class="num-pill">5</span></td><td><b>Paginación</b></td><td>Navega entre páginas de 8 hogares por vista (<code>◀ Anterior</code> / <code>Siguiente ▶</code>). Al exportar XLSX/CSV se descarga el universo completo, no solo la página actual.</td></tr>
</table>
</body></html>"""

    sec7 = """<!DOCTYPE html><html lang="es"><body>
<h2>8. Permisos por Rol de Usuario (RBAC)</h2>
<p>La pantalla ESCUDO adapta automáticamente qué puedes ver y modificar según tu rol institucional:</p>
<table>
  <tr>
    <td class="th-cell" style="width:20%;">Rol</td>
    <td class="th-cell" style="width:26%;">Simulación y Triggers</td>
    <td class="th-cell" style="width:27%;">Nómina NA y Datos Personales</td>
    <td class="th-cell" style="width:27%;">Exportaciones Permitidas</td>
  </tr>
  <tr>
    <td><b>visualizador</b></td>
    <td>Puede consultar tablero, mapa (sin puntos de vivienda) y simular parámetros en pantalla. No guarda triggers ni lotes.</td>
    <td>La tabla nominal NA está <b>bloqueada</b> y no puede expandir integrantes de hogares.</td>
    <td>Solo agregados: <b>PDF</b>, <b>JPG 300DPI</b> y <b>GPKG</b> sin puntos de vivienda.</td>
  </tr>
  <tr>
    <td><b>analista_tecnico</b><br/>(MIDES / CONRED)</td>
    <td>Acceso completo a edición de triggers, presets, buffers, pesos éticos, cupos y guardado de lotes.</td>
    <td>Ve toda la tabla NA y sus integrantes con <b>nombres/CUI enmascarados</b> por defecto.</td>
    <td>PDF, JPG, GPKG, XLSX, CSV y Boletas EDAN (enmascaradas).</td>
  </tr>
  <tr>
    <td><b>validador_pii</b></td>
    <td>Igual que analista técnico; puede validar y desbloquear vista nominal.</td>
    <td>Puede activar <b>Desbloquear PII (15 min)</b> con número de Oficio para cotejo nominal (menores siempre protegidos).</td>
    <td>Todas las exportaciones (cuota máxima de 5,000 filas nominales por ventana).</td>
  </tr>
  <tr>
    <td><b>admin</b></td>
    <td>Control total, incluyendo el botón exclusivo <b>🔓 Desbloquear Listado (Admin)</b> para reabrir nóminas bloqueadas.</td>
    <td>Acceso total auditado a vista enmascarada o desbloqueada con Oficio.</td>
    <td>Todas las exportaciones y auditoría completa.</td>
  </tr>
</table>

<div class="card-sec">
  <b>Seguridad y Trazabilidad Forense:</b> cada guardado de trigger, cambio de estado de lote, desbloqueo de nómina o descarga de archivos queda registrado automáticamente en la bitácora inmutable (<code>APPEND-ONLY</code>) con usuario, institución, fecha UTC y huella del evento.
</div>

<h2>9. Tres Guías Rápidas Paso a Paso (Recetas de Uso)</h2>

<div class="card-info">
  <b>Guía A · Simular un presupuesto limitado y medir la brecha financiera</b>
  <ol>
    <li>En la barra superior, selecciona el municipio y el evento (o haz clic en el preset <b>🌊 Polochic (48 horas)</b>).</li>
    <li>En el panel de presupuesto, elige <b>Techo de Cupos / Presupuesto Q.</b></li>
    <li>Ajusta el <b>Monto Q</b> y <b>Cupo Hog.</b> de MIDES, MAGA y CONRED, y opcionalmente escribe un <b>Techo Presupuesto Global Q</b> (ej. <code>1500000</code>).</li>
    <li>Revisa la tarjeta roja <b>Brecha Financiera</b> y cambia a la pestaña <b>🔒 Nómina Anticipatoria (NA)</b> usando el filtro <b>BRECHA</b> para saber exactamente qué familias quedarían sin cobertura y cuánto dinero adicional se requiere gestionar.</li>
  </ol>
</div>

<div class="card">
  <b>Guía B · Cerrar oficialmente la activación y bloquear la Nómina Anticipatoria</b>
  <ol>
    <li>Verifica el <b>Umbral Técnico</b> y la <b>Ventana</b> en la cinta superior y guarda con <b>💾 Trigger</b> si hubo cambios.</li>
    <li>Ajusta los <b>5 pesos éticos</b> y el presupuesto hasta validar el alcance junto a MIDES, MAGA y CONRED.</li>
    <li>Si el asistente local está en línea, pulsa <b>✨ Generar Interpretación IA (Sin PII)</b> para añadir la síntesis ejecutiva.</li>
    <li>En la pestaña <b>📜 Boletín y Acta Digital</b>, llena los nombres de los 3 firmantes y las observaciones del acta.</li>
    <li>Pulsa <b>✓ Marcar DESEMBOLSADO y Bloquear NA</b> en la cinta superior y descarga el <b>PDF</b> del Acta y el <b>XLSX</b> de la Nómina.</li>
  </ol>
</div>

<div class="card-info">
  <b>Guía C · Usar buffers distintos por tipo de amenaza</b>
  <ol>
    <li>Asegúrate de tener seleccionado <b>ALL · Multi-Amenaza</b> en <i>Amenaza Trigger</i>.</li>
    <li>Haz clic en <b>⚡ Por Amenaza</b> dentro del control <i>🎯 Buffer</i>.</li>
    <li>Ajusta cada barra por separado (ej. <code>Inundación 1 km</code>, <code>Deslizamiento 500 m</code>, <code>Sequía 0 m</code>, <code>Sismo 1.5 km</code>).</li>
    <li>Observa cómo en el mapa cada anillo de buffer adopta su propio color y cómo el presupuesto y la nómina se recalculan automáticamente.</li>
  </ol>
</div>
</body></html>"""

    return [sec1, sec2, sec3, sec4, sec5, sec6, sec7]


def render_pdf(assets_dir: str, sizes: Dict[str, Tuple[int, int]]) -> None:
    os.makedirs(os.path.dirname(OUT_PRIMARY), exist_ok=True)
    os.makedirs(os.path.dirname(OUT_MIRROR), exist_ok=True)
    fecha = datetime.now().strftime("%Y-%m-%d %H:%M")
    sections = build_sections(sizes, fecha)

    mediabox = pymupdf.paper_rect("a4")
    where = mediabox + (36, 44, -36, -42)
    arch = pymupdf.Archive(assets_dir)

    raw_buf = io.BytesIO()
    writer = pymupdf.DocumentWriter(raw_buf)
    for sec_html in sections:
        story = pymupdf.Story(html=sec_html, user_css=CSS, archive=arch)
        more = 1
        guard = 0
        while more:
            guard += 1
            if guard > 25:
                raise RuntimeError("Bucle inesperado al maquetar una sección del PDF.")
            dev = writer.begin_page(mediabox)
            more, _ = story.place(where)
            story.draw(dev)
            writer.end_page()
    writer.close()

    doc = pymupdf.open("pdf", raw_buf.getvalue())
    total_pages = len(doc)
    for idx, page in enumerate(doc, start=1):
        if idx > 1:
            page.insert_text(
                pymupdf.Point(38, 28),
                "PLATAFORMA MERC V1.1 · MANUAL OPERATIVO FASE 2 ESCUDO (USUARIO FINAL)",
                fontsize=7.5,
                fontname="helv",
                color=(0.45, 0.35, 0.12),
            )
            page.draw_line(
                pymupdf.Point(38, 34),
                pymupdf.Point(557, 34),
                color=(0.95, 0.72, 0.25),
                width=0.8,
            )

        page.draw_line(
            pymupdf.Point(38, 804),
            pymupdf.Point(557, 804),
            color=(0.80, 0.85, 0.90),
            width=0.6,
        )
        page.insert_text(
            pymupdf.Point(38, 817),
            "MERC V1.1 · MIDES / MAGA / SE-CONRED · Acción Anticipatoria T-0 (ESCUDO)",
            fontsize=7.5,
            fontname="helv",
            color=(0.39, 0.45, 0.55),
        )
        page.insert_text(
            pymupdf.Point(498, 817),
            f"Página {idx} de {total_pages}",
            fontsize=7.5,
            fontname="helv",
            color=(0.39, 0.45, 0.55),
        )

    doc.save(OUT_PRIMARY, garbage=4, deflate=True)
    doc.close()
    shutil.copy2(OUT_PRIMARY, OUT_MIRROR)
    size_kb = os.path.getsize(OUT_PRIMARY) / 1024.0
    print(f"PDF generado OK: {OUT_PRIMARY} | copia: {OUT_MIRROR} | paginas={total_pages} | tamano={size_kb:.1f} KB")


def main() -> None:
    sizes = asyncio.run(capture_escudo_screenshots(ASSETS_DIR))
    render_pdf(ASSETS_DIR, sizes)


if __name__ == "__main__":
    main()
