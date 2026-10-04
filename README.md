# Xremover @for404

Remove metadados de **vídeos e imagens** em lote usando o ffmpeg, com renomeação sequencial
e notificação do Windows ao terminar.

## Como usar
1. Abra `dist\Xremover\Xremover.exe` (ou `run.bat` para rodar pelo código-fonte).
2. **Adicionar arquivos** / **Adicionar pasta**, ou arraste e solte na janela
   (também dá para soltar arquivos/pastas em cima do `Xremover.exe` ou de um atalho dele).
3. **Escolher…** a pasta de destino.
4. Digite o **nome dos arquivos** (ex.: `VIDEO-TAL`).
5. **Processar** → pode minimizar; quando terminar aparece uma notificação.

Saída: `VIDEO-TAL 1.mp4`, `VIDEO-TAL 2.jpg`, `VIDEO-TAL 3.mp4`… (imagens e vídeos na mesma sequência).
Se o número já existir na pasta, ele é pulado — **nada é sobrescrito**.

## O que é feito
- **Vídeos** → `.mp4`, reencodados com o mesmo comando de antes:
  `-map_metadata -1 -map_chapters -1 -map 0:v:0 -map 0:a? libx264 medium CRF 18, AAC 192k, +faststart`
  (+ dimensões pares, `yuv420p` e flags `bitexact`, que removem a tag "encoder").
- **Imagens** (JPG, PNG, WEBP, BMP, TIFF) → mesmo formato, sem EXIF/GPS/comentários.
- Um arquivo por vez, ffmpeg em prioridade baixa (o PC continua leve).
- Arquivos com erro não param o lote; um `xremover-log-*.txt` é salvo na pasta de saída.
  Clicar em **Processar** de novo tenta apenas os que falharam.

## Requisitos
- Windows 10/11 com ffmpeg no PATH (`winget install Gyan.FFmpeg`).
- Para desenvolver: Python 3.11+.

## macOS (MacBook)
Versão `.dmg` para Mac (Apple Silicon e Intel, com ffmpeg embutido): veja [IOS/README.md](IOS/README.md).

## Desenvolvimento
```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest -q     # testes (usam o ffmpeg real)
$env:XREMOVER_SLOW="1"; .\.venv\Scripts\python.exe -m pytest -q   # + teste com 1000 arquivos (~3 min)
.\build.bat                                  # gera dist\Xremover\Xremover.exe
```
