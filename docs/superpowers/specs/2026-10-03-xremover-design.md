# Xremover @for404 — Design

**Data:** 2026-10-03 · **Status:** aprovado pelo usuário

## Objetivo
App desktop Windows que remove metadados de vídeos e imagens em lote (até milhares de
arquivos) usando ffmpeg, renomeando a saída com um nome base sequencial e notificando
o Windows ao terminar.

## Stack
- Python 3.11 + PySide6 (Qt 6), tema escuro customizado (QSS).
- ffmpeg/ffprobe encontrados no PATH (já instalados via winget).
- Empacotamento: PyInstaller → `Xremover.exe` (janela, sem console).
- Testes: pytest (unitários + integração com ffmpeg real e mídia gerada via `lavfi`).

## Fluxo do usuário
1. Importa arquivos (botão "Adicionar arquivos", botão "Adicionar pasta" — só nível
   superior, ou arrastar e soltar arquivos/pastas). Duplicatas (mesmo caminho) ignoradas.
   Extensões não suportadas são ignoradas silenciosamente com contagem no status.
2. Escolhe a pasta de saída.
3. Digita o nome base (ex.: `VIDEO-TAL`). Pré-visualização: `VIDEO-TAL 1.mp4, VIDEO-TAL 2.jpg …`.
4. Clica **Processar**. Vê progresso geral (N/total), progresso do arquivo atual (%),
   tempo estimado restante, e pode **Cancelar**.
5. Ao terminar: notificação do Windows (bandeja), taskbar pisca, diálogo de resumo
   com falhas e botão "Abrir pasta".

## Regras de nomeação
- Saída = `"{base} {n}{ext}"`, n começa em 1, **todos numerados**.
- Imagens e vídeos compartilham **a mesma sequência**, na ordem da lista.
- Um número n está ocupado se já existir na pasta de saída qualquer arquivo cujo
  nome sem extensão seja `"{base} {n}"` (comparação case-insensitive). Números ocupados
  são pulados → **nunca sobrescreve**.
- Nome base é saneado: remove `< > : " / \ | ? *` e caracteres de controle, apara espaços
  e pontos finais. Vazio após saneamento → botão Processar bloqueado com aviso.
- Os nomes são planejados no clique em Processar.

## Processamento (sequencial, 1 arquivo por vez)
- ffmpeg roda com `BELOW_NORMAL_PRIORITY_CLASS` e `CREATE_NO_WINDOW`.
- Saída é gravada primeiro em `"{base} {n}.tmp{ext}"` e renomeada ao concluir; em
  falha/cancelamento o temporário é apagado.
- Progresso via `-progress pipe:1 -nostats`, duração via `ffprobe`.
- **Vídeos** (`.mp4 .mov .mkv .avi .webm .m4v .wmv .flv .3gp .ts .mts .m2ts`) → sempre `.mp4`:
  ```
  ffmpeg -y -hide_banner -nostdin -i IN
    -map_metadata -1 -map_chapters -1 -map 0:v:0 -map 0:a?
    -vf scale=trunc(iw/2)*2:trunc(ih/2)*2 -pix_fmt yuv420p
    -c:v libx264 -preset medium -crf 18 -c:a aac -b:a 192k
    -movflags +faststart -fflags +bitexact -flags:v +bitexact -flags:a +bitexact
    -progress pipe:1 -nostats -loglevel error OUT
  ```
  (idêntico ao comando do usuário + garantias de compatibilidade: dimensões pares,
  yuv420p, e flags bitexact que removem a tag "encoder" do contêiner.)
- **Imagens** (`.jpg .jpeg .png .webp .bmp .tif .tiff`) → mesma extensão:
  `-map_metadata -1 -map 0:v:0 -frames:v 1 -fflags +bitexact -flags:v +bitexact` +
  JPG `-q:v 1`, WEBP `-c:v libwebp -quality 95`, PNG/BMP/TIFF codec padrão (sem perda).
- Erro em um arquivo → registra mensagem (últimas linhas do ffmpeg) e segue.
- Se houver falhas, grava `xremover-log-AAAAMMDD-HHMMSS.txt` na pasta de saída.
- ffmpeg ausente → aviso claro na abertura e Processar bloqueado.

## Persistência
QSettings: última pasta de saída e último nome base.

## Arquitetura (pacote `xremover/`)
| Módulo | Responsabilidade |
|---|---|
| `media.py` | Classificar extensão (video/image/None), extensão de saída |
| `naming.py` | Sanear nome base, planejar nomes de saída sem colisão |
| `ffmpeg_cmd.py` | Localizar ffmpeg/ffprobe, montar comandos, ler duração, parsear progresso |
| `runner.py` | Executar um arquivo (subprocess, prioridade baixa, temp+rename, cancelamento) — sem Qt |
| `worker.py` | QObject em QThread que percorre a fila usando `runner` e emite sinais |
| `ui/` | `style.py` (QSS), `file_model.py` (tabela), `main_window.py`, `notifier.py` |
| `app.py` / `__main__.py` | Bootstrap (AppUserModelID, ícone, janela) |

## Testes
- `naming`, `media`, `ffmpeg_cmd`: unitários puros.
- `runner`: integração com ffmpeg real — gera vídeo/imagem com metadados via lavfi,
  processa e verifica via ffprobe que tags sumiram e arquivo é válido; testa cancelamento.
- UI: verificação manual + teste de fumaça (janela abre offscreen).
