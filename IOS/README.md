# Xremover @forever404.exe — versão macOS (MacBook)

> [!NOTE]
> "iOS" é o sistema do iPhone/iPad. MacBook roda **macOS** — esta pasta gera o app para Mac
> (`Xremover.app` dentro de um `.dmg`). O código do app é o mesmo da versão Windows
> (pasta `xremover/`); aqui ficam só os arquivos de empacotamento para Mac.

## Por que precisa de um Mac (ou do GitHub)
O PyInstaller **não faz cross-compile**: um `.app`/`.dmg` só pode ser gerado *dentro* do macOS
(ferramentas `codesign`, `hdiutil`, `iconutil` e bibliotecas do Qt para Mac). Do Windows não dá.
Há duas formas:

| Opção | Precisa de | Resultado |
|---|---|---|
| **A. GitHub Actions** (recomendado) | Conta grátis no GitHub | DMGs para Apple Silicon **e** Intel, gerados na nuvem |
| **B. Num Mac** | Qualquer Mac com macOS 13+ | DMG da arquitetura daquele Mac |

### A. GitHub Actions (sem ter um Mac)
1. Crie um repositório no GitHub e envie o projeto:
   ```powershell
   git remote add origin https://github.com/SEU-USUARIO/xremover.git
   git add -A; git commit -m "Versão macOS"; git push -u origin HEAD
   ```
2. No GitHub: aba **Actions** → **Build macOS (DMG)** → **Run workflow**.
3. Após ~10–15 min, abra a execução e baixe em **Artifacts**:
   - `Xremover-macOS-arm64` → Macs com chip **M1/M2/M3/M4** (2020+)
   - `Xremover-macOS-x86_64` → MacBooks **Intel** (até 2020)
4. Opcional: `git tag v1.0.0; git push --tags` cria uma *Release* com os dois DMGs anexados.

> [!TIP]
> Repositório **público** = minutos de Mac ilimitados. Em repositório **privado** o plano grátis
> dá 2.000 min/mês, mas minuto de macOS conta ×10 (≈ 200 min reais ≈ 6–8 builds completos).

O workflow também roda **todos os testes** no macOS depois de gerar o DMG.

### B. Num Mac
```bash
bash IOS/build_mac.sh
# → IOS/dist/Xremover-1.0.0-macOS-arm64.dmg  (ou -x86_64 num Mac Intel)
```
Requisitos: Python 3.11+ (`brew install python@3.12`) e as *Command Line Tools*
(`xcode-select --install`). O script cria o venv, baixa o ffmpeg, gera o ícone, o `.app`,
testa o app empacotado e cria o DMG.

## O que o build faz
1. venv próprio (`IOS/.venv-<arch>`) com `requirements.txt`.
2. Baixa **ffmpeg + ffprobe estáticos** para a arquitetura (de
   [ffmpeg.martin-riedl.de](https://ffmpeg.martin-riedl.de), binários assinados) e confere se têm
   `libx264`, `aac` e `libwebp` — os mesmos usados no Windows. Eles vão **dentro do app**, então o
   usuário não precisa instalar nada. (Para não embutir: `XREMOVER_NO_FFMPEG=1`; aí o app usa o
   ffmpeg do Homebrew.)
3. Converte `xremover/assets/icon.png` em `.icns`.
4. PyInstaller com [Xremover-mac.spec](Xremover-mac.spec) → `Xremover.app`.
5. Assina ad-hoc e roda `Xremover.app/Contents/MacOS/Xremover --selftest`.
6. Cria o DMG com atalho para *Applications* e o [LEIA-ME.txt](LEIA-ME.txt).

## Diferenças da versão Windows (já tratadas no código)
| Windows | macOS |
|---|---|
| ffmpeg do `winget` / PATH | ffmpeg embutido no `.app`; senão Homebrew (`/opt/homebrew/bin`, `/usr/local/bin`) |
| Prioridade *abaixo do normal* | `nice 10` (o Mac continua leve) |
| Soltar arquivos no `.exe` | Soltar no ícone do Dock / "Abrir com" (`QFileOpenEvent`) |
| Notificação na bandeja | Ícone na barra de menus + Dock pulando |
| "Abrir pasta" no Explorer | Abre no Finder |
| Segoe UI 10pt | Fonte do sistema; `pt` → `px` para manter o mesmo tamanho |
| Tecla Delete remove da lista | Delete **ou** ⌫ Backspace |
| Barra de título escura (DWM) | Tema escuro nativo do Qt |

## Aviso do Gatekeeper (importante)
Sem uma conta **Apple Developer (US$ 99/ano)** o app não pode ser *notarizado*; na primeira vez o
macOS mostra um aviso. O usuário libera uma vez em **Ajustes → Privacidade e Segurança → Abrir
Mesmo Assim** (instruções no `LEIA-ME.txt` dentro do DMG).

Com a conta paga, o próprio script assina e notariza:
```bash
export XREMOVER_CODESIGN_ID="Developer ID Application: Seu Nome (TEAMID)"
export APPLE_ID="voce@exemplo.com" APPLE_TEAM_ID="TEAMID" APPLE_APP_PASSWORD="xxxx-xxxx-xxxx-xxxx"
bash IOS/build_mac.sh
```

## Arquivos
- [build_mac.sh](build_mac.sh) — build completo (venv → ffmpeg → ícone → .app → DMG)
- [Xremover-mac.spec](Xremover-mac.spec) — configuração do PyInstaller / `Info.plist`
- [entitlements.plist](entitlements.plist) — só usado com assinatura Developer ID
- [LEIA-ME.txt](LEIA-ME.txt) — vai dentro do DMG para o usuário final
- [../.github/workflows/build-macos.yml](../.github/workflows/build-macos.yml) — build na nuvem
