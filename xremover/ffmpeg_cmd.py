"""Localização do ffmpeg, montagem de comandos e leitura de progresso."""
from __future__ import annotations

import glob
import math
import os
import random
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional

from .effects import EffectParams, duotone_filter

# Evita abrir janelas de console no Windows.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_COMMON = ["-progress", "pipe:1", "-nostats", "-loglevel", "error"]

# Ruído branco com pico de -70 dBFS; pequena folga evita somar acima do limite.
# c=same mantém os canais de cada faixa. Sem fonte extra, a duração não muda.
_LIGHT_NOISE_FILTER = "aeval=val(ch)*0.999683772234+0.000316227766*(2*random(0)-1):c=same"

# Modos de codificação (preset do x264, CRF). Medido em 1080x1920:
# "faster" ≈ 1,35x e "veryfast" ≈ 1,75x mais rápido que "medium", com qualidade quase igual.
QUALITY_PRESETS = {
    "maxima": ("medium", "18"),
    "equilibrada": ("faster", "18"),
    "rapida": ("veryfast", "19"),
}
DEFAULT_QUALITY = "maxima"

SPEED_MIN, SPEED_MAX = 0.5, 2.0

# Formatos de imagem sem perda: os pixels são regravados exatamente como entram.
LOSSLESS_IMAGE_EXTS = frozenset({".png", ".bmp", ".tif", ".tiff"})


def _signed(rng: random.Random, low: float, high: float) -> float:
    """Valor aleatório com módulo entre low e high e sinal aleatório (nunca zero)."""
    return rng.choice((-1, 1)) * rng.uniform(low, high)


# O tamanho do arquivo de saída deve mudar pelo menos isso (para mais ou para menos).
MIN_SIZE_CHANGE = 10 * 1024
# BMP não tem compressão: o tamanho depende só das dimensões.
FIXED_SIZE_EXTS = frozenset({".bmp"})

# Tabelas de quantização padrão do JPEG (Anexo K da norma), em ordem de linha.
_JPEG_LUMA = (16, 11, 10, 16, 24, 40, 51, 61, 12, 12, 14, 19, 26, 58, 60, 55,
              14, 13, 16, 24, 40, 57, 69, 56, 14, 17, 22, 29, 51, 87, 80, 62,
              18, 22, 37, 56, 68, 109, 103, 77, 24, 35, 55, 64, 81, 104, 113, 92,
              49, 64, 78, 87, 103, 121, 120, 101, 72, 92, 95, 98, 112, 100, 103, 99)
_JPEG_CHROMA = (17, 18, 24, 47, 99, 99, 99, 99, 18, 21, 26, 66, 99, 99, 99, 99,
                24, 26, 56, 99, 99, 99, 99, 99, 47, 66) + (99,) * 38


def _clamp_knob(knob: float) -> float:
    return min(1.0, max(-1.0, float(knob)))


def _jpeg_matrices(knob: float) -> list[str]:
    """Escala as tabelas de quantização: knob +1 → arquivo maior, -1 → menor.

    Dá um controle contínuo do tamanho do JPG sem aplicar filtro nenhum na imagem.
    """
    # 0,4 (mais detalhe) … 2,0 (mais compressão; ainda > 41 dB de PSNR)
    k = 2.5 ** -knob if knob >= 0 else 2.0 ** -knob

    def scaled(table):
        return ",".join(str(max(1, min(255, round(v * k)))) for v in table)
    return ["-intra_matrix", scaled(_JPEG_LUMA), "-chroma_intra_matrix", scaled(_JPEG_CHROMA)]


def _image_variation(rng: random.Random, lossless: bool, knob: float = 0.0) -> str:
    """Altera levemente uma fração dos pixels, em posições sorteadas a cada execução.

    Sem isso, regravar uma imagem já limpa gera um arquivo idêntico ao de entrada.
    PNG/BMP/TIFF: ±1 nível em 0,1% dos pixels; com knob > 0, em até ~20%, o que
    deixa o arquivo maior (o tamanho desses formatos só cresce com mais "detalhe").
    JPG/WebP: ±2 níveis de luminância em ~1% dos pixels, para não sumir na compressão.
    """
    seed = rng.uniform(0, 1000)
    if lossless:
        density, delta = 0.001 + 0.2 * max(0.0, knob) ** 2, 1
    else:
        density, delta = 0.01, 2
    mask = (f"gt(mod(abs(sin(X*12.9898+Y*78.233+{seed:.6f})*43758.5453),1),"
            f"{1 - density:.6f})")

    def bump(plane: str) -> str:
        return f"{plane}(X,Y)+{mask}*if(lt({plane}(X,Y),{255 - delta}),{delta},-{delta})"

    if lossless:  # modo RGB: sem conversão de cor, sem perda; mantém a transparência
        return f"geq=r='{bump('r')}':g='{bump('g')}':b='{bump('b')}':a='alpha(X,Y)'"
    return f"geq=lum='{bump('lum')}':cb='cb(X,Y)':cr='cr(X,Y)':a='alpha(X,Y)'"


def _rgb_variation(rng: random.Random, knob: float = 0.0) -> str:
    """Variação imperceptível em RGB (~1% dos pixels, ±2 níveis), para a saída ser sempre nova.

    Usada no caminho do efeito "Tech / Digital", onde a composição já está em RGB (gbrp).
    """
    seed = rng.uniform(0, 1000)
    density, delta = 0.01, 2
    mask = (f"gt(mod(abs(sin(X*12.9898+Y*78.233+{seed:.6f})*43758.5453),1),"
            f"{1 - density:.6f})")

    def bump(plane: str) -> str:
        return f"{plane}(X,Y)+{mask}*if(lt({plane}(X,Y),{255 - delta}),{delta},-{delta})"

    return f"geq=r='{bump('r')}':g='{bump('g')}':b='{bump('b')}'"


def _image_effect_filtergraph(p: "EffectParams", rng: random.Random, knob: float,
                              mirror: bool, visible: str = "") -> str:
    """filter_complex do efeito em imagem: duotone (input 0) + overlay screen (input 1).

    Entradas: [0:v] = imagem original, [1:v] = PNG do overlay (halftone/plexus/bokeh).
    Saída: [out] já com a variação "sempre novo" aplicada.
    """
    tint = max(0.0, min(1.0, p.tint_strength * p.intensity))
    pre = "hflip," if mirror else ""
    parts: list[str] = []
    if not p.duotone:
        parts.append(f"[0:v]{pre}format=gbrp[base]")
    elif tint >= 0.999:
        parts.append(f"[0:v]{pre}{duotone_filter(p)}[base]")
    else:
        parts.append(f"[0:v]{pre}format=gbrp,split[o0][o1]")
        parts.append(f"[o1]{duotone_filter(p)}[duo]")
        parts.append(f"[o0][duo]blend=all_expr='A*(1-{tint:.4f})+B*{tint:.4f}'[base]")
    parts.append("[1:v]format=gbrp[ovl]")
    parts.append("[base][ovl]blend=all_mode=screen[lit]")
    parts.append(f"[lit]{visible + ',' if visible else ''}{_rgb_variation(rng, knob)}[out]")
    return ";".join(parts)


def _video_effect_filtergraph(p: "EffectParams", rng: random.Random, mirror: bool,
                              speed: float, visible: str = "") -> str:
    """filter_complex do efeito em vídeo: duotone (input 0) + overlay animado (input 1).

    Entradas: [0:v] = vídeo original, [1:v] = sequência de PNGs do overlay (já no tamanho
    par exato do vídeo). Saída [outv] = duotone -> screen do overlay -> variação (sempre
    novo) -> setpts (velocidade). O overlay é a 2ª entrada do `screen` com `shortest=1`,
    então a saída tem exatamente a duração do vídeo.
    """
    tint = max(0.0, min(1.0, p.tint_strength * p.intensity))
    base_pre = "scale=trunc(iw/2)*2:trunc(ih/2)*2" + (",hflip" if mirror else "")
    parts: list[str] = []
    if not p.duotone:
        parts.append(f"[0:v]{base_pre},format=gbrp[base]")
    elif tint >= 0.999:
        parts.append(f"[0:v]{base_pre},{duotone_filter(p)}[base]")
    else:
        parts.append(f"[0:v]{base_pre},format=gbrp,split[o0][o1]")
        parts.append(f"[o1]{duotone_filter(p)}[duo]")
        parts.append(f"[o0][duo]blend=all_expr='A*(1-{tint:.4f})+B*{tint:.4f}'[base]")
    parts.append("[1:v]format=gbrp[ovl]")
    parts.append("[base][ovl]blend=all_mode=screen:shortest=1[lit]")
    tail = (visible + "," if visible else "") + _video_variation(rng)
    if speed != 1.0:
        tail += f",setpts=PTS/{speed:g}"
    parts.append(f"[lit]{tail}[outv]")
    return ";".join(parts)


# "Variação visível": faixas sorteadas a cada passada, por intensidade.
#   zoom: quanto do quadro é cortado (1,08 = 8%) · rot: rotação em graus
#   bri/con/sat: brilho, contraste e saturação · hue: giro de matiz em graus
VISIBLE_LEVELS = {
    "leve":  dict(zoom=(1.04, 1.07), rot=(0.6, 1.5), bri=(0.010, 0.025),
                  con=(0.02, 0.05), sat=(0.04, 0.08), hue=(2.0, 4.0)),
    "media": dict(zoom=(1.07, 1.11), rot=(1.2, 2.5), bri=(0.020, 0.040),
                  con=(0.04, 0.07), sat=(0.07, 0.13), hue=(3.0, 7.0)),
    "forte": dict(zoom=(1.11, 1.17), rot=(2.0, 3.5), bri=(0.030, 0.060),
                  con=(0.06, 0.10), sat=(0.12, 0.20), hue=(6.0, 11.0)),
}
VISIBLE_DEFAULT = "media"


def _visible_variation(rng: random.Random, level: str,
                       dims: Optional[tuple[int, int]] = None) -> str:
    """Muda a aparência da imagem: enquadramento novo + ajuste de cor, sorteados a cada vez.

    O enquadramento usa o filtro `perspective`, que leva um quadrilátero de dentro da imagem
    para o quadro inteiro, mantendo as dimensões: isso faz zoom, desloca o centro, gira e
    entorta um pouco a perspectiva de uma vez só, sem bordas pretas (os 4 cantos sempre
    caem dentro da imagem). `dims` (largura, altura) só serve para calcular essa margem;
    sem ele, assume proporção até 2:1 (cobre 9:16 e 4:5, em pé ou deitado).
    """
    cfg = VISIBLE_LEVELS.get(level, VISIBLE_LEVELS[VISIBLE_DEFAULT])
    if dims and dims[0] > 0 and dims[1] > 0:
        ratio = max(dims[0] / dims[1], dims[1] / dims[0])
    else:
        ratio = 2.0
    # Margem de folga para os dois eixos (vale com a imagem em pé ou deitada, ex. vídeo
    # de celular com rotação nos metadados).
    zoom = rng.uniform(*cfg["zoom"])
    theta = math.radians(_signed(rng, *cfg["rot"]))
    while True:
        c, s = math.cos(theta), abs(math.sin(theta))
        margin = 0.5 - (c + s * ratio) / (2 * zoom)
        if margin >= 0.004 or abs(theta) < 1e-4:
            break
        theta *= 0.7  # rotação grande demais para esse zoom/proporção: reduz
    margin = max(0.0, margin)
    cu = 0.5 + rng.uniform(-0.6, 0.6) * margin
    cv = 0.5 + rng.uniform(-0.6, 0.6) * margin
    c, s = math.cos(theta), math.sin(theta)
    corners = []
    # Ordem do `perspective`: sup-esq, sup-dir, inf-esq, inf-dir.
    for sx, sy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
        ju = rng.uniform(-0.35, 0.35) * margin  # leve "entortada" de perspectiva
        jv = rng.uniform(-0.35, 0.35) * margin
        # x = W*(cu + c*sx/2z + ju) - H*(s*sy/2z) ; y = H*(cv + c*sy/2z + jv) + W*(s*sx/2z)
        x = f"W*{cu + c * sx / (2 * zoom) + ju:.6f}{_term('H', -s * sy / (2 * zoom))}"
        y = f"H*{cv + c * sy / (2 * zoom) + jv:.6f}{_term('W', s * sx / (2 * zoom))}"
        corners.append((x, y))
    persp = "perspective=" + ":".join(
        f"x{i}='{x}':y{i}='{y}'" for i, (x, y) in enumerate(corners)) + ":interpolation=cubic"
    color = (f"eq=brightness={_signed(rng, *cfg['bri']):.4f}"
             f":contrast={1 + _signed(rng, *cfg['con']):.4f}"
             f":saturation={1 + _signed(rng, *cfg['sat']):.4f}")
    hue = f"hue=h={_signed(rng, *cfg['hue']):.3f}"
    return f"{persp},{color},{hue}"


def _term(var: str, k: float) -> str:
    """'+W*0.01' / '-W*0.01': termo de expressão do ffmpeg com o sinal explícito."""
    return f"{'-' if k < 0 else '+'}{var}*{abs(k):.6f}"


def _visible_rng(seed: Optional[int]) -> random.Random:
    """Sorteio próprio da variação visível: não altera os outros sorteios do comando."""
    return random.Random(None if seed is None else f"visible:{seed}")


def visible_filter(level: str, dims: Optional[tuple[int, int]], visible_seed: int) -> str:
    """A cadeia exata da variação visível para essa semente (usada também na prévia)."""
    return _visible_variation(_visible_rng(visible_seed), level, dims)


def _video_variation(rng: random.Random) -> str:
    """Ajuste mínimo e aleatório de brilho/contraste/saturação, imperceptível a olho nu.

    O x264 é determinístico: sem isso, o mesmo vídeo processado duas vezes sai idêntico.
    """
    return (f"eq=brightness={_signed(rng, 0.002, 0.006):.5f}"
            f":contrast={1 + _signed(rng, 0.003, 0.008):.5f}"
            f":saturation={1 + _signed(rng, 0.005, 0.015):.5f}")


def _audio_variation(rng: random.Random) -> str:
    """Ganho aleatório de ±0,02–0,05 dB: inaudível, mas muda a faixa de áudio."""
    return f"volume={1 + _signed(rng, 0.002, 0.006):.5f}"


def normalize_speed(speed: float) -> float:
    """Limita a velocidade a 0,5x–2,0x e arredonda para 2 casas."""
    try:
        speed = float(speed)
    except (TypeError, ValueError):
        return 1.0
    return round(min(SPEED_MAX, max(SPEED_MIN, speed)), 2)


IS_MAC = sys.platform == "darwin"
# Comando sugerido ao usuário quando o ffmpeg não é encontrado.
INSTALL_HINT = "brew install ffmpeg" if IS_MAC else "winget install Gyan.FFmpeg"
# Apps abertos pelo Finder não herdam o PATH do terminal (Homebrew/MacPorts).
_POSIX_DIRS = ("/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin")


def find_tool(name: str) -> Optional[str]:
    """Procura ffmpeg/ffprobe: ao lado do exe, no PATH e na instalação do winget/Homebrew."""
    exe = f"{name}.exe" if os.name == "nt" else name
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).parent / exe)
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:  # .app do macOS: binários embutidos ficam em Contents/Frameworks
            candidates.append(Path(meipass) / exe)
    for c in candidates:
        if c.is_file():
            return str(c)
    found = shutil.which(name)
    if found:
        return found
    if os.name != "nt":
        for d in _POSIX_DIRS:
            p = Path(d) / name
            if p.is_file() and os.access(p, os.X_OK):
                return str(p)
    local = os.environ.get("LOCALAPPDATA")
    if local:
        link = Path(local) / "Microsoft" / "WinGet" / "Links" / exe
        if link.is_file():
            return str(link)
        pattern = str(Path(local) / "Microsoft" / "WinGet" / "Packages" / "*FFmpeg*" / "**" / "bin" / exe)
        matches = sorted(glob.glob(pattern, recursive=True))
        if matches:
            return matches[-1]
    return None


def build_command(ffmpeg: str, src: Path, dst: Path, kind: str,
                  *, mirror_media: bool = False, audio_noise: bool = False,
                  speed: float = 1.0, quality: str = DEFAULT_QUALITY,
                  seed: Optional[int] = None, size_knob: float = 0.0,
                  effect: Optional["EffectParams"] = None,
                  overlay_path: Optional[Path] = None,
                  overlay_fps: Optional[float] = None,
                  visible_level: Optional[str] = None,
                  dims: Optional[tuple[int, int]] = None,
                  visible_seed: Optional[int] = None) -> list[str]:
    """Remove metadados, com espelhamento, ruído leve e velocidade opcionais.

    Toda execução aplica uma variação aleatória e imperceptível, para que o arquivo
    de saída seja sempre novo, mesmo quando a entrada já passou pelo app.
    `seed` fixa o sorteio (usado nos testes); None = aleatório a cada chamada.
    `size_knob` (-1 a 1) empurra o tamanho do arquivo para menos (<0) ou mais (>0).
    `effect`/`overlay_path`: efeito visual "Tech / Digital" (imagem). `overlay_path` é o
    PNG já renderizado do overlay (halftone/plexus/bokeh); duotone é feito aqui no ffmpeg.
    `visible_level` ("leve"/"media"/"forte"; None desliga): variação VISÍVEL sorteada a cada
    passada (enquadramento + cor), com ou sem o efeito. `dims` = (largura, altura) da origem.
    `visible_seed` fixa só o sorteio da variação visível (padrão: `seed`); o runner usa
    para ficar com a variação escolhida longe das passadas anteriores.
    """
    knob = _clamp_knob(size_knob)
    rng = random.Random(seed)
    vseed = seed if visible_seed is None else visible_seed
    visible = (_visible_variation(_visible_rng(vseed), visible_level, dims)
               if visible_level else "")
    use_effect = bool(effect and effect.enabled and overlay_path is not None
                      and kind in ("image", "video"))
    cmd = [ffmpeg, "-y", "-hide_banner", "-nostdin", "-i", str(src)]
    if use_effect:
        if kind == "video":
            # Sequência de PNGs do overlay (animado), apresentada nesta taxa de quadros.
            cmd += ["-framerate", format(float(overlay_fps or 12.0), "g"), "-i", str(overlay_path)]
        else:
            cmd += ["-i", str(overlay_path)]
    if kind == "video":
        speed = normalize_speed(speed)
        preset, crf = QUALITY_PRESETS.get(quality, QUALITY_PRESETS[DEFAULT_QUALITY])
        # CRF ±1 muda o tamanho do vídeo em ~10%, sem diferença visível (aceita fração).
        crf = format(round(min(30.0, max(12.0, int(crf) - 3 * knob)), 2), "g")
        cmd += ["-map_metadata", "-1", "-map_chapters", "-1"]
        if use_effect:
            cmd += [
                "-filter_complex", _video_effect_filtergraph(effect, rng, mirror_media, speed,
                                                             visible),
                "-map", "[outv]",
                "-map", "0:a?",
            ]
        else:
            video_filter = "scale=trunc(iw/2)*2:trunc(ih/2)*2"
            if mirror_media:
                video_filter += ",hflip"
            if visible:
                video_filter += "," + visible
            video_filter += "," + _video_variation(rng)
            if speed != 1.0:
                # Vídeo: encurta/alonga os timestamps. Áudio: atempo mantém o tom da voz.
                video_filter += f",setpts=PTS/{speed:g}"
            cmd += ["-map", "0:v:0", "-map", "0:a?", "-vf", video_filter]
        cmd += [
            "-pix_fmt", "yuv420p",
            "-c:v", "libx264",
            "-preset", preset,
            "-crf", crf,
            "-c:a", "aac",
            "-b:a", "192k",
            "-movflags", "+faststart",
            "-fflags", "+bitexact",
            "-flags:v", "+bitexact",
            "-flags:a", "+bitexact",
            # Sem isso o ffmpeg grava "Lavc libx264" no cabeçalho de cada stream.
            "-metadata:s", "encoder=",
            # Remove as mensagens SEI do H.264, onde o x264 grava a própria
            # versão e todas as opções de codificação ("x264 - core 165 ...").
            "-bsf:v", "filter_units=remove_types=6",
        ]
        audio_filters = []
        if speed != 1.0:
            audio_filters.append(f"atempo={speed:g}")
        audio_filters.append(_audio_variation(rng))
        if audio_noise:
            audio_filters.append(_LIGHT_NOISE_FILTER)
        cmd += ["-af", ",".join(audio_filters)]
    else:
        ext = dst.suffix.lower()
        if use_effect:
            cmd += [
                "-map_metadata", "-1",
                "-frames:v", "1",
                "-fflags", "+bitexact",
                "-flags:v", "+bitexact",
                "-filter_complex", _image_effect_filtergraph(effect, rng, knob, mirror_media,
                                                             visible),
                "-map", "[out]",
            ]
        else:
            cmd += [
                "-map_metadata", "-1",
                "-map", "0:v:0",
                "-frames:v", "1",
                "-fflags", "+bitexact",
                "-flags:v", "+bitexact",
            ]
            image_filters = ["hflip"] if mirror_media else []
            if visible:
                image_filters.append(visible)
            image_filters.append(_image_variation(rng, lossless=ext in LOSSLESS_IMAGE_EXTS,
                                                  knob=knob))
            cmd += ["-vf", ",".join(image_filters)]
        if ext in (".jpg", ".jpeg"):
            cmd += ["-q:v", "2", *_jpeg_matrices(knob)]
        elif ext == ".webp":
            cmd += ["-c:v", "libwebp", "-quality", str(round(88 + 12 * knob))]
        elif ext == ".png" and knob < 0:  # compressão mais forte, mesmos pixels
            cmd += ["-compression_level", "9", "-pred", "mixed"]
        elif ext in (".tif", ".tiff") and knob < 0:
            cmd += ["-compression_algo", "deflate"]
        # Demais casos: codec padrão do ffmpeg, sem perda.
        cmd += ["-update", "1"]
    cmd += _COMMON + [str(dst)]
    return cmd


def probe_duration(ffprobe: Optional[str], src: Path) -> Optional[float]:
    """Duração em segundos via ffprobe, ou None se indisponível."""
    if not ffprobe:
        return None
    try:
        out = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(src)],
            capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW,
        )
        value = float(out.stdout.strip().splitlines()[0])
        return value if value > 0 else None
    except (ValueError, IndexError, OSError, subprocess.SubprocessError):
        return None


def probe_dimensions(ffprobe: Optional[str], src: Path) -> Optional[tuple[int, int]]:
    """Largura e altura do 1º stream de vídeo via ffprobe, ou None se indisponível."""
    if not ffprobe:
        return None
    try:
        out = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height", "-of", "csv=s=x:p=0", str(src)],
            capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW,
        )
        w, h = out.stdout.strip().splitlines()[0].split("x")
        w, h = int(w), int(h)
        return (w, h) if w > 0 and h > 0 else None
    except (ValueError, IndexError, OSError, subprocess.SubprocessError):
        return None


def parse_version(first_line: str) -> str:
    """'ffmpeg version 9.0-full_build-www.gyan.dev Copyright…' → '9.0'."""
    parts = first_line.split()
    if len(parts) >= 3 and parts[1] == "version":
        return parts[2].split("-")[0]
    return ""


def ffmpeg_version(ffmpeg: Optional[str]) -> str:
    if not ffmpeg:
        return ""
    try:
        out = subprocess.run([ffmpeg, "-version"], capture_output=True, text=True,
                             timeout=15, creationflags=NO_WINDOW)
        return parse_version(out.stdout.splitlines()[0])
    except (IndexError, OSError, subprocess.SubprocessError):
        return ""


def parse_progress_line(line: str) -> Optional[float]:
    """Converte 'out_time_us=…' (ou out_time_ms, também em µs) em segundos."""
    line = line.strip()
    for key in ("out_time_us=", "out_time_ms="):
        if line.startswith(key):
            try:
                return int(line[len(key):]) / 1_000_000
            except ValueError:
                return None
    return None
