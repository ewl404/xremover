"""Efeito visual "Tech / Digital" (overlay de dados/IA).

Composição de 4 camadas sobre a imagem/frame original:
  1. Duotone azul (gradient map)  -> feito no ffmpeg (filtro `curves`), ver `duotone_filter`.
  2. Halftone em ondas concêntricas, concentrado nas bordas.
  3. Plexus (rede de pontos conectados), determinístico com seed fixa.
  4. Partículas bokeh.

As camadas 2-4 são desenhadas com QPainter (já faz parte do PySide6; sem dependência
nova) sobre fundo preto e compostas no ffmpeg com `blend=screen`. As funções de
geometria (gradient map, máscara de borda, nós do plexus) são puras e sem Qt, para
poderem ser testadas sem interface.

Determinismo: a mesma entrada (dimensões, parâmetros, seed, índice de frame) gera
sempre a mesma saída -> sem flicker entre frames de vídeo.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, Optional

RGB = tuple[int, int, int]

# Cores padrão do efeito (iguais ao spec/referência).
DUOTONE_SHADOW: RGB = (0x0B, 0x1E, 0x33)  # #0B1E33
DUOTONE_MID: RGB = (0x3E, 0x6A, 0x8F)     # #3E6A8F
DUOTONE_HIGH: RGB = (0xA9, 0xC6, 0xDE)    # #A9C6DE
PLEXUS_COLOR: RGB = (0xD6, 0xE6, 0xF5)    # #D6E6F5


def hex_to_rgb(text: str) -> RGB:
    text = text.strip().lstrip("#")
    return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))


def rgb_to_hex(rgb: RGB) -> str:
    return "#{:02X}{:02X}{:02X}".format(*(max(0, min(255, int(c))) for c in rgb))


@dataclass
class EffectParams:
    """Parametros do efeito. Fracoes de comprimento sao relativas a LARGURA da midia."""
    enabled: bool = False
    intensity: float = 1.0           # 0..1 — escala todas as camadas (slider 0–100%)

    # 1. Duotone
    duotone: bool = True
    shadow: RGB = DUOTONE_SHADOW
    mid: RGB = DUOTONE_MID
    high: RGB = DUOTONE_HIGH
    contrast: float = 1.15
    tint_strength: float = 1.0       # 0..1 — mistura o duotone com o original

    # 2. Halftone
    halftone: bool = True
    dot_spacing: float = 0.012       # ~1,2% da largura entre anéis
    wave_amp: float = 0.0035         # amplitude da onda (fração da largura)
    wave_freq: float = 6.0           # ciclos por volta
    wave_speed: float = 1.0          # voltas de fase por ciclo de animação
    halftone_intensity: float = 1.0
    halftone_opacity: float = 0.5
    edge_feather: float = 0.35       # 0..1 — quanto do centro fica limpo
    center: tuple[float, float] = (0.5, 0.5)

    # 3. Plexus
    plexus: bool = True
    node_count: int = 80
    link_distance: float = 0.15      # ~15% da largura
    line_opacity: float = 0.4
    node_speed: float = 0.03         # deriva (fração da largura por ciclo)

    # 4. Bokeh
    bokeh: bool = True
    bokeh_count: int = 12
    bokeh_opacity: float = 0.25

    seed: int = 1234

    # Faixas sorteadas a cada passada (de x a y). None = usa só o valor fixo acima.
    line_opacity_max: Optional[float] = None
    bokeh_opacity_max: Optional[float] = None

    def scaled_alpha(self, base: float) -> float:
        return max(0.0, min(1.0, base)) * max(0.0, min(1.0, self.intensity))


def randomize_per_pass(p: "EffectParams", rng: random.Random) -> "EffectParams":
    """Sorteia o que muda a cada passada: posição da rede/bokeh e a opacidade de cada um
    dentro da faixa escolhida (line_opacity..line_opacity_max, bokeh_opacity..bokeh_opacity_max).
    """
    def pick(low: float, high: Optional[float]) -> float:
        if high is None:
            return low
        a, b = sorted((max(0.0, min(1.0, low)), max(0.0, min(1.0, high))))
        return rng.uniform(a, b)

    return replace(p, seed=rng.getrandbits(31),
                   line_opacity=pick(p.line_opacity, p.line_opacity_max),
                   bokeh_opacity=pick(p.bokeh_opacity, p.bokeh_opacity_max),
                   line_opacity_max=None, bokeh_opacity_max=None)


# --------------------------------------------------------------------------- #
# 1. Duotone (gradient map) — puro, montado como filtro ffmpeg `curves`.
# --------------------------------------------------------------------------- #

def gradient_stops(p: EffectParams) -> list[tuple[float, RGB]]:
    """Pontos do gradiente: Y=0 -> sombra, Y=0.5 -> meio, Y=1 -> luz."""
    return [(0.0, p.shadow), (0.5, p.mid), (1.0, p.high)]


def duotone_curve_points(p: EffectParams) -> dict[str, tuple[tuple[float, float], ...]]:
    """Pontos de controle (0..1) por canal para o filtro `curves` do ffmpeg.

    Como a imagem entra em cinza (R=G=B=Y), cada canal mapeia Y para a cor do gradiente.
    """
    stops = gradient_stops(p)
    return {
        "r": tuple((y, c[0] / 255.0) for y, c in stops),
        "g": tuple((y, c[1] / 255.0) for y, c in stops),
        "b": tuple((y, c[2] / 255.0) for y, c in stops),
    }


def duotone_filter(p: EffectParams) -> str:
    """Trecho de filtergraph ffmpeg: luminância -> contraste -> gradient map de 3 cores."""
    pts = duotone_curve_points(p)

    def chan(c: str) -> str:
        return " ".join(f"{x:.4f}/{y:.4f}" for x, y in pts[c])

    # format=gray usa a luma BT.601 (0.299/0.587/0.114), igual ao spec.
    return (f"format=gray,format=gbrp,eq=contrast={p.contrast:.4f},"
            f"curves=r='{chan('r')}':g='{chan('g')}':b='{chan('b')}'")


# --------------------------------------------------------------------------- #
# 2. Máscara de borda (vinheta radial) — pura.
# --------------------------------------------------------------------------- #

def edge_mask(nx: float, ny: float, center: tuple[float, float] = (0.5, 0.5),
              feather: float = 0.35) -> float:
    """0 no centro, 1 nas bordas, com transição suave (smoothstep).

    `nx`,`ny` em 0..1. A distância é normalizada pela distância do centro ao canto
    mais distante, então as quinas chegam a ~1.
    """
    dx, dy = nx - center[0], ny - center[1]
    max_d = math.hypot(max(center[0], 1 - center[0]), max(center[1], 1 - center[1]))
    d = math.hypot(dx, dy) / max_d if max_d else 0.0
    lo = max(0.0, min(0.999, feather))
    t = (d - lo) / (1.0 - lo)
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)  # smoothstep


# --------------------------------------------------------------------------- #
# 3. Plexus — nós determinísticos (puro).
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Node:
    x: float   # 0..1
    y: float   # 0..1
    vx: float  # fração da largura por ciclo
    vy: float
    big: bool  # ~10% maiores, com brilho


def plexus_nodes(count: int, seed: int, speed: float = 0.03) -> list[Node]:
    """`count` nós com posição e velocidade lenta aleatória. Seed fixa = determinístico."""
    rng = random.Random(seed)
    nodes: list[Node] = []
    for _ in range(max(0, int(count))):
        x, y = rng.random(), rng.random()
        ang = rng.uniform(0, 2 * math.pi)
        spd = speed * rng.uniform(0.3, 1.0)
        big = rng.random() < 0.10
        nodes.append(Node(x, y, math.cos(ang) * spd, math.sin(ang) * spd, big))
    return nodes


def advance_nodes(nodes: list[Node], t: float) -> list[Node]:
    """Posição no tempo `t` (0..1), atravessando as bordas (wrap). Determinístico."""
    out: list[Node] = []
    for n in nodes:
        out.append(Node((n.x + n.vx * t) % 1.0, (n.y + n.vy * t) % 1.0, n.vx, n.vy, n.big))
    return out


def plexus_links(nodes: list[Node], link_distance: float) -> list[tuple[int, int, float]]:
    """Pares com distância < link_distance; alpha = (1 - d/link_distance). O(n²)."""
    links: list[tuple[int, int, float]] = []
    n = len(nodes)
    for i in range(n):
        xi, yi = nodes[i].x, nodes[i].y
        for j in range(i + 1, n):
            d = math.hypot(xi - nodes[j].x, yi - nodes[j].y)
            if d < link_distance:
                links.append((i, j, 1.0 - d / link_distance))
    return links


# --------------------------------------------------------------------------- #
# Render do overlay (QPainter — Qt). Importado só quando chamado.
# --------------------------------------------------------------------------- #

def _qcolor(rgb: RGB, alpha: float):
    from PySide6.QtGui import QColor
    c = QColor(int(rgb[0]), int(rgb[1]), int(rgb[2]))
    c.setAlphaF(max(0.0, min(1.0, alpha)))
    return c


def _draw_halftone(qp, w: int, h: int, p: EffectParams,
                   lum: Optional[Callable[[float, float], float]], t: float) -> None:
    from PySide6.QtCore import QPointF
    spacing = max(2.0, p.dot_spacing * w)
    wave_amp = p.wave_amp * w
    phase = t * p.wave_speed * 2 * math.pi
    cx, cy = p.center[0] * w, p.center[1] * h
    max_r = math.hypot(max(cx, w - cx), max(cy, h - cy))
    color = p.high
    alpha = p.scaled_alpha(p.halftone_opacity)
    if alpha <= 0:
        return
    qp.setPen(_qcolor((0, 0, 0), 0))  # sem contorno
    r = spacing
    while r <= max_r + spacing:
        ring = int(max(6, round(2 * math.pi * r / spacing)))
        for k in range(ring):
            theta = 2 * math.pi * k / ring
            rr = r + wave_amp * math.sin(theta * p.wave_freq + phase)
            x = cx + rr * math.cos(theta)
            y = cy + rr * math.sin(theta)
            if x < -spacing or x > w + spacing or y < -spacing or y > h + spacing:
                continue
            nx, ny = x / w, y / h
            mask = edge_mask(nx, ny, p.center, p.edge_feather)
            if mask <= 0.01:
                continue
            l = lum(nx, ny) if lum else 0.6
            coverage = l * mask * p.halftone_intensity
            if coverage <= 0.02:
                continue
            dot = (spacing / 2) * min(1.0, coverage)
            if dot < 0.4:
                continue
            qp.setBrush(_qcolor(color, alpha))
            qp.drawEllipse(QPointF(x, y), dot, dot)
        r += spacing


def _draw_plexus(qp, w: int, h: int, p: EffectParams, t: float) -> None:
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QPen, QRadialGradient, QBrush
    from PySide6.QtCore import Qt
    nodes = advance_nodes(plexus_nodes(p.node_count, p.seed, p.node_speed), t)
    links = plexus_links(nodes, p.link_distance)
    line_a = p.scaled_alpha(p.line_opacity)
    for i, j, strength in links:
        pen = QPen(_qcolor(PLEXUS_COLOR, line_a * strength))
        pen.setWidthF(1.0)
        qp.setPen(pen)
        qp.drawLine(QPointF(nodes[i].x * w, nodes[i].y * h),
                    QPointF(nodes[j].x * w, nodes[j].y * h))
    node_a = p.scaled_alpha(min(1.0, p.line_opacity * 1.8))
    qp.setPen(_qcolor((0, 0, 0), 0))
    for n in nodes:
        x, y = n.x * w, n.y * h
        if n.big:
            rad = max(2.0, 0.006 * w)
            grad = QRadialGradient(x, y, rad * 2.2)
            grad.setColorAt(0.0, _qcolor(PLEXUS_COLOR, node_a))
            grad.setColorAt(1.0, _qcolor(PLEXUS_COLOR, 0.0))
            qp.setBrush(QBrush(grad))
            qp.drawEllipse(QPointF(x, y), rad * 2.2, rad * 2.2)
            qp.setBrush(_qcolor(PLEXUS_COLOR, node_a))
            qp.drawEllipse(QPointF(x, y), rad, rad)
        else:
            qp.setBrush(_qcolor(PLEXUS_COLOR, node_a))
            qp.drawEllipse(QPointF(x, y), max(1.0, 0.0022 * w), max(1.0, 0.0022 * w))


def _draw_bokeh(qp, w: int, h: int, p: EffectParams, t: float) -> None:
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QRadialGradient, QBrush
    rng = random.Random(p.seed ^ 0x9E3779B9)
    qp.setPen(_qcolor((0, 0, 0), 0))
    for _ in range(max(0, int(p.bokeh_count))):
        bx, by = rng.random(), rng.random()
        ang = rng.uniform(0, 2 * math.pi)
        drift = 0.04 * rng.uniform(0.3, 1.0)
        x = ((bx + math.cos(ang) * drift * t) % 1.0) * w
        y = ((by + math.sin(ang) * drift * t) % 1.0) * h
        rad = rng.uniform(0.02, 0.08) * w
        a = p.scaled_alpha(rng.uniform(0.15, 0.35) * (p.bokeh_opacity / 0.25))
        grad = QRadialGradient(x, y, rad)
        grad.setColorAt(0.0, _qcolor(PLEXUS_COLOR, a))
        grad.setColorAt(0.6, _qcolor(PLEXUS_COLOR, a * 0.4))
        grad.setColorAt(1.0, _qcolor(PLEXUS_COLOR, 0.0))
        qp.setBrush(QBrush(grad))
        qp.drawEllipse(QPointF(x, y), rad, rad)


def render_overlay(width: int, height: int, p: EffectParams,
                   lum: Optional[Callable[[float, float], float]] = None,
                   frame: int = 0, frames: int = 1):
    """Desenha halftone + plexus + bokeh sobre fundo PRETO e devolve um QImage RGB32.

    Fundo preto porque a composição no ffmpeg é `blend=screen` (preto = sem efeito).
    `lum(nx,ny)->0..1` dá a luminância local da origem (modula o halftone); None = 0.6.
    """
    from PySide6.QtGui import QImage, QPainter
    img = QImage(int(width), int(height), QImage.Format_RGB32)
    img.fill(0x000000)
    qp = QPainter(img)
    try:
        qp.setRenderHint(QPainter.Antialiasing, True)
        t = (frame % max(1, frames)) / max(1, frames)  # 0..1
        if p.halftone:
            _draw_halftone(qp, int(width), int(height), p, lum, t)
        if p.plexus:
            _draw_plexus(qp, int(width), int(height), p, t)
        if p.bokeh:
            _draw_bokeh(qp, int(width), int(height), p, t)
    finally:
        qp.end()
    return img


def luminance_sampler_from_image(src: Path, mirror: bool = False, grid: int = 160
                                 ) -> tuple[Optional[Callable[[float, float], float]], Optional[tuple[int, int]]]:
    """Carrega a imagem e devolve (sampler, (w,h)). sampler(nx,ny)->luminância 0..1.

    Faz downscale para `grid` no maior lado (amostragem barata, poucos acessos a pixel).
    """
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    img = QImage(str(src))
    if img.isNull():
        return None, None
    w, h = img.width(), img.height()
    small = img.scaled(grid, grid, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    small = small.convertToFormat(QImage.Format_Grayscale8)
    sw, sh = small.width(), small.height()

    def sampler(nx: float, ny: float) -> float:
        if mirror:
            nx = 1.0 - nx
        px = min(sw - 1, max(0, int(nx * sw)))
        py = min(sh - 1, max(0, int(ny * sh)))
        return small.pixelColor(px, py).valueF()  # 0..1

    return sampler, (w, h)


def render_overlay_png(src: Path, out_path: Path, p: EffectParams, *, mirror: bool = False,
                       frame: int = 0, frames: int = 1) -> Optional[tuple[int, int]]:
    """Gera o PNG do overlay no tamanho da imagem de origem. Devolve (w,h) ou None."""
    lum, size = luminance_sampler_from_image(src, mirror=mirror)
    if not size:
        return None
    w, h = size
    img = render_overlay(w, h, p, lum=lum, frame=frame, frames=frames)
    return (w, h) if img.save(str(out_path), "PNG") else None


def render_overlay_sequence(size: tuple[int, int], out_dir: Path, p: EffectParams, *,
                            frames: int, prefix: str = "ov_") -> Optional[Path]:
    """Renderiza `frames` PNGs animados do overlay (vídeo) em `out_dir`.

    O frame i usa t = i/frames, então a animação percorre 0→1 uma única vez ao longo
    do clipe (sem laço, portanto sem costura/salto entre o fim e o início) e é totalmente
    determinística (mesmos parâmetros -> mesmos arquivos). Devolve o padrão `.../ov_%05d.png`
    pronto para o ffmpeg, ou None em caso de falha.

    Sem amostrador de luminância aqui: amostrar cada frame do vídeo seria caro; o halftone
    usa o valor neutro (0,6) e continua concentrado nas bordas pela máscara radial.
    """
    w, h = int(size[0]), int(size[1])
    if w < 2 or h < 2 or frames < 1:
        return None
    out_dir.mkdir(parents=True, exist_ok=True)
    for i in range(frames):
        img = render_overlay(w, h, p, lum=None, frame=i, frames=frames)
        if not img.save(str(out_dir / f"{prefix}{i:05d}.png"), "PNG"):
            return None
    return out_dir / f"{prefix}%05d.png"
