"""Localização do ffmpeg, montagem de comandos e leitura de progresso."""
from __future__ import annotations

import glob
import os
import random
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional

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
                  seed: Optional[int] = None, size_knob: float = 0.0) -> list[str]:
    """Remove metadados, com espelhamento, ruído leve e velocidade opcionais.

    Toda execução aplica uma variação aleatória e imperceptível, para que o arquivo
    de saída seja sempre novo, mesmo quando a entrada já passou pelo app.
    `seed` fixa o sorteio (usado nos testes); None = aleatório a cada chamada.
    `size_knob` (-1 a 1) empurra o tamanho do arquivo para menos (<0) ou mais (>0).
    """
    knob = _clamp_knob(size_knob)
    rng = random.Random(seed)
    cmd = [ffmpeg, "-y", "-hide_banner", "-nostdin", "-i", str(src)]
    if kind == "video":
        speed = normalize_speed(speed)
        preset, crf = QUALITY_PRESETS.get(quality, QUALITY_PRESETS[DEFAULT_QUALITY])
        # CRF ±1 muda o tamanho do vídeo em ~10%, sem diferença visível (aceita fração).
        crf = format(round(min(30.0, max(12.0, int(crf) - 3 * knob)), 2), "g")
        video_filter = "scale=trunc(iw/2)*2:trunc(ih/2)*2"
        if mirror_media:
            video_filter += ",hflip"
        video_filter += "," + _video_variation(rng)
        if speed != 1.0:
            # Vídeo: encurta/alonga os timestamps. Áudio: atempo mantém o tom da voz.
            video_filter += f",setpts=PTS/{speed:g}"
        cmd += [
            "-map_metadata", "-1",
            "-map_chapters", "-1",
            "-map", "0:v:0",
            "-map", "0:a?",
            "-vf", video_filter,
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
        cmd += [
            "-map_metadata", "-1",
            "-map", "0:v:0",
            "-frames:v", "1",
            "-fflags", "+bitexact",
            "-flags:v", "+bitexact",
        ]
        ext = dst.suffix.lower()
        image_filters = ["hflip"] if mirror_media else []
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
