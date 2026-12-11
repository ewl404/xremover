# Xremover @forever404.exe

Remove metadados de **vídeos e imagens** em lote usando o ffmpeg, com espelhamento horizontal
opcional para ambos, ruído leve opcional no áudio dos vídeos, renomeação sequencial
e notificação do Windows ao terminar.

## Como usar
1. Abra `dist\Xremover\Xremover.exe` (ou `run.bat` para rodar pelo código-fonte).
2. **Adicionar arquivos** / **Adicionar pasta**, ou arraste e solte na janela
   (também dá para soltar arquivos/pastas em cima do `Xremover.exe` ou de um atalho dele).
3. **Escolher…** a pasta de destino.
4. Digite o **nome dos arquivos** (ex.: `VIDEO-TAL`).
5. **Espelhar imagens e vídeos** troca esquerda e direita, inclusive textos na imagem ou no vídeo.
   A opção começa marcada; desmarque para manter a orientação original. Sua escolha fica salva.
6. **Adicionar ruído leve ao áudio** é opcional e começa desmarcado. Sua escolha fica salva.
   **Velocidade do vídeo**: 1,00x é a velocidade normal; use 0,90x (10% mais lento) ou 1,10x
   (10% mais rápido), ou qualquer valor de 0,50x a 2,00x. O tom da voz é mantido. Só afeta vídeos.
   **Modo de codificação**: Máxima qualidade, Equilibrado (~35% mais rápido) ou Rápido (~75% mais rápido),
   com qualidade visual quase idêntica. Escolhas ficam salvas.
7. **Processar** → pode minimizar; quando terminar aparece uma notificação.

Saída: `VIDEO-TAL 1.mp4`, `VIDEO-TAL 2.jpg`, `VIDEO-TAL 3.mp4`… (imagens e vídeos na mesma sequência).
Se o número já existir na pasta, ele é pulado — **nada é sobrescrito**.

## O que é feito
- **Vídeos** → `.mp4`, reencodados com:
  `-map_metadata -1 -map_chapters -1 -map 0:v:0 -map 0:a? libx264 (medium CRF 18 / faster CRF 18 / veryfast CRF 19), AAC 192k, +faststart`
  (+ remoção das mensagens SEI do H.264, onde o x264 grava a versão e as opções usadas).
  (+ dimensões pares, `yuv420p` e flags `bitexact`, que removem a tag "encoder").
  Com **Espelhar imagens e vídeos** marcado, o filtro `hflip` é aplicado na mesma conversão.
  O áudio é mantido (reencodado em AAC), e os arquivos originais são preservados.
- **Imagens** (JPG, PNG, WEBP, BMP, TIFF) → mesmo formato, sem EXIF/GPS/comentários.
  O espelhamento horizontal também é aplicado às imagens quando a opção está marcada.
- **Ruído leve no áudio** → ruído branco com pico de −70 dBFS, aplicado às faixas de áudio
  existentes, preservando seus canais e duração. Há uma redução de aproximadamente 0,003 dB
  no sinal original para dar margem à soma. Vídeos sem áudio continuam sem áudio.
  O ruído pode ser percebido no silêncio ou com volume alto e pode ser atenuado pela compressão.
  A opção não garante imperceptibilidade nem que plataformas reconheçam o conteúdo como original.
- Um arquivo por vez, ffmpeg em prioridade baixa (o PC continua leve).
- Arquivos com erro não param o lote; um `xremover-log-*.txt` é salvo na pasta de saída.
  Clicar em **Processar** de novo tenta apenas os que falharam.

- **Arquivo sempre novo** → toda passada aplica uma variação aleatória e imperceptível
  (brilho/contraste mínimos e ganho de ±0,05 dB no vídeo; ±1–2 níveis numa fração dos pixels
  nas imagens). Mesmo uma mídia que já passou pelo app sai com hash diferente, e o tamanho
  muda pelo menos 10 KB (para mais ou para menos, num valor sorteado a cada vez).
  Exceção: BMP não tem compressão, então o tamanho fica igual (o hash muda).

- **Variação visível** (Leve / Média / Forte; padrão Média, escolha salva) → além do arquivo novo,
  a **aparência** muda a cada passada, com ou sem o efeito Tech / Digital: enquadramento sorteado
  (zoom, deslocamento, leve giro e perspectiva, sem borda preta e mantendo as dimensões) e cor
  (brilho, contraste, saturação e matiz). Com o efeito ligado, a variação entra depois da composição
  e a rede de pontos/bokeh também é sorteada de novo.
  Distância de pHash (0–63) entre duas saídas da mesma origem, medida numa foto real:
  Leve 2–4 · Média 2–6 · Forte 8–18. Leve/Média parecem a mesma foto; Forte é notável lado a lado
  e pode cortar textos encostados na borda. Nenhum nível garante que plataformas não reconheçam o conteúdo.

- **Garantia de imagem nova** (1.4.2) → o app guarda o pHash de cada saída por origem (identificada
  pelo conteúdo, não pelo nome; o histórico nunca zera) e só entrega um arquivo se o pHash **do arquivo
  final** ficar a uma distância mínima da origem e de todas as saídas anteriores: Leve 4 · Média 6 ·
  Forte 8 (0 = igual para um detector; implementações de pHash divergem em até ~2, por isso o mínimo é 4).
  Para chegar lá, testa centenas de sorteios numa prévia e usa o mais distante. Se o nível esgotar, sobe
  (Leve → Média → Forte); se até o Forte esgotar, o arquivo falha com aviso e nada repetido é salvo.
  Medido: 12 passadas da mesma imagem, 12/12 dentro do mínimo em todos os níveis (~2 s por imagem);
  foto real no Leve, 80/80 sem recusa; imagem sintética difícil, 29 passadas e depois recusa.
  Histórico em `~/Library/Application Support/Xremover/` (macOS) ou `%APPDATA%\Xremover\` (Windows);
  apagar o arquivo zera a memória.
- **Edições salvas** (1.4.3) → "Salvar edição" guarda com um nome tudo o que é edição (espelhar,
  variação visível, ruído, velocidade, modo de codificação e o efeito Tech / Digital inteiro). Escolher
  o nome na lista volta para ela na hora; mesmo nome atualiza; "Excluir" apaga. Pasta de destino e
  nome dos arquivos não fazem parte da edição.
- **Plexus e bokeh por faixa** (1.4.2) → posição sorteada a cada passada e opacidade sorteada entre
  "de" e "até" (valores iguais = fixa).

## Baixar (Windows)
O GitHub gera `Xremover-<versão>-Windows-x64.zip` (com o ffmpeg embutido) a cada push no master:
aba **Actions** > **Build Windows (ZIP)** > última execução > *Artifacts*. Extraia e abra `Xremover\Xremover.exe`.

## Requisitos
- Windows 10/11. O ZIP já traz o ffmpeg; rodando pelo código-fonte, precisa do ffmpeg no PATH
  (`winget install Gyan.FFmpeg`).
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
