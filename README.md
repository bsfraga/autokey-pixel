# AutoKey Pixel

Repetidor de tecla para Windows e Linux com **jitter configurável** e **captura de pixel do cursor** (cor, X e Y) por hotkey global.

![Interface](docs/screenshot.png)

## Download

O executável é gerado automaticamente pelo GitHub Actions:

- **Versão estável:** página [Releases](../../releases) → `AutoKeyPixel.exe` ou `AutoKeyPixel-v<versão>-windows.zip`
- **Último build de `main`:** aba [Actions](../../actions/workflows/build.yml) → execução mais recente → artefato `AutoKeyPixel-windows`

Não precisa instalar nada: é só executar o `.exe`.

### Linux (AppImage)

O build de Linux sai como `AutoKeyPixel-linux-x86_64.AppImage` (com `SHA256SUMS`), gerado no Ubuntu 22.04 para rodar em distros iguais ou mais novas. Por enquanto ele aparece como artefato `AutoKeyPixel-linux` no GitHub Actions.

```bash
chmod +x AutoKeyPixel-linux-x86_64.AppImage
./AutoKeyPixel-linux-x86_64.AppImage
```

- **Sessão X11 (Xorg):** tudo funciona (hotkeys, captura do pixel sob o cursor, envio de teclas).
- **Sessão Wayland (Ubuntu 25.10, Fedora 43, KDE Plasma 6):** funciona pelos portais do sistema, sem root. Na primeira vez o sistema pergunta se o programa pode **controlar o teclado** e se pode criar **atalhos globais**; aceite (a permissão fica guardada). Diferenças: quem escolhe os atalhos é o sistema (o programa só sugere; troque nas configurações de atalhos do ambiente), e o Wayland não mostra a posição do cursor, então a captura de pixel tira uma foto da tela e você **clica no ponto** (X e Y são os da foto, em pixels). "Sempre no topo" não está disponível.
- **Ubuntu / Debian / Mint:** se o AppImage reclamar de FUSE, instale `sudo apt install libfuse2` (Ubuntu 22.04+: `libfuse2t64` no 24.04) ou rode com `--appimage-extract-and-run`.
- **Fedora:** `sudo dnf install fuse-libs` (ou use `--appimage-extract-and-run`).
- A biblioteca `libxcb-cursor`, exigida pelo Qt, já vai dentro do AppImage.
- `./AutoKeyPixel-linux-x86_64.AppImage --selftest` confere o pacote sem abrir tela.
- Os perfis ficam em `~/.config/AutoKeyPixel/profiles/` (ou `$XDG_CONFIG_HOME`).

## Funcionalidades

| Área | O que faz |
|---|---|
| **Captura de pixel** | Hotkey global configurável (padrão `Ctrl+Shift+C`) lê a posição do cursor e a cor do pixel abaixo dele. Mostra X, Y, RGB, HEX, amostra da cor e histórico das últimas 10 capturas (duplo clique copia o HEX). |
| **Tecla a repetir** | Clique em **● Gravar** e pressione a tecla. Envio por **scan code** (padrão, compatível com jogos DirectInput) ou **virtual key**. |
| **Tempos** | Pausa entre pressionadas (padrão **100 ms**, de 10 ms a 60 min) e tempo com a tecla pressionada (padrão **50 ms**, de 10 ms a 10 s). Os campos aceitam `ms`, `s` e `min` (ex.: `1,5 s`, `2 min`). O ciclo completo é *pressionada + pausa*, e a janela mostra o ciclo efetivo resultante. Abaixo de 20 ms de pressionada aparece um aviso: jogos que leem o teclado uma vez por quadro (16,7 ms a 60 FPS) podem não perceber a tecla. |
| **Jitter** | Variação aleatória ± para o intervalo (padrão **15 ms**) e para o pressionamento (padrão **10 ms**), limitada a 50% do valor base. Distribuição **uniforme** ou **gaussiana truncada** (sorteia de novo até cair na faixa, sem acumular valores nas bordas). Perfis antigos com valores fora dos novos limites são ajustados na abertura, com aviso. |
| **Controle** | Hotkey iniciar/parar (padrão `F6`), parada de emergência (padrão `F12`), limite de repetições opcional. |
| **Perfis** | Salvar / salvar como / excluir, gravados em `%APPDATA%\AutoKeyPixel\profiles\*.json`. O perfil atual é salvo ao fechar. |

## Observações importantes

- **Escala de tela (DPI):** o app se declara *per-monitor DPI aware*, então X/Y são coordenadas físicas da tela e a cor é lida corretamente em 125%, 150% etc.
- **Janelas como administrador:** o Windows bloqueia teclas simuladas enviadas para programas elevados. Se o alvo roda como admin, use o botão **Reiniciar como admin**.
- **Antivírus:** executáveis PyInstaller que usam hook de teclado às vezes são marcados como suspeitos (falso positivo). O código-fonte e o build estão neste repositório.
- **Jogos online:** muitos proíbem automação de entrada nos termos de uso, com ou sem jitter. Verifique antes de usar.

## Atualização automática

Por padrão o programa confere, no máximo **uma vez a cada 24 h** (e quando você usa **Ajuda → Verificar atualizações agora**), se há uma [Release](../../releases) mais nova no GitHub. Quando há, baixa o arquivo da sua plataforma em segundo plano, **confere o SHA256** (o `digest` que o próprio GitHub publica, ou o `SHA256SUMS` da Release) e pergunta **"Reiniciar agora?"**. Se você escolher "Mais tarde", ela é instalada na próxima vez que abrir. Nunca instala nem reinicia com a repetição em andamento.

- **Desligar:** desmarque **Atualizar automaticamente** na janela, ou abra com `--no-update` (nenhuma consulta de rede é feita). Fica gravado em `settings.json` (`"auto_update": false`).
- **Privacidade:** a consulta mostra o seu endereço IP ao GitHub, como qualquer download. Não envia nenhum dado do programa nem do seu uso, e não usa token.
- **Só aceita HTTPS e hosts do GitHub**, inclusive nos redirecionamentos. O SHA256 garante que o arquivo não foi corrompido ou trocado no caminho; **não** é uma assinatura de quem publicou.
- **Como instala:** no Windows, o `.exe` em uso é renomeado para `.old`, o novo toma o lugar e o `.old` é apagado na abertura seguinte (se a troca falhar, tudo volta como estava). No AppImage o arquivo é substituído. Em Flatpak, ou se a pasta não permite escrita, o programa só avisa e abre a página da Release.
- Se o GitHub limitar as consultas (60 por hora por IP, compartilhadas atrás de NAT/VPN), o programa espera o horário informado por ele e não insiste.
- Quem está na v0.1.0 precisa baixar a primeira versão com atualizador manualmente.

## Relatar um problema (diagnóstico)

O app mantém um log em `%APPDATA%\AutoKeyPixel\logs\autokey-pixel.log` (Linux: `~/.config/AutoKeyPixel/logs`), com rotação (5 arquivos de 1 MB). Ele registra versão e sistema, perfis carregados e salvos, hotkeys, início e fim da repetição com a precisão real dos tempos, e **erros que de outra forma não apareceriam** (o `.exe` não tem console).

Para pedir ajuda, use o menu **Ajuda → Exportar diagnóstico…** e anexe o `.zip` em uma [issue](../../issues/new/choose) ou envie ao desenvolvedor. Se o app nem abre, rode `AutoKeyPixel.exe --diagnostics` (gera o `.zip` na Área de Trabalho e mostra o caminho). Também há **Copiar resumo do sistema**, **Abrir pasta de logs** e **Log detalhado (DEBUG)**; `--debug` liga o log detalhado só naquela execução.

O pacote contém: log, `system.json` (versão, sistema, sessão X11/Wayland, Qt, telas), seus perfis exatamente como estão no disco e `settings.json` sem valores sensíveis. O nome de usuário nos caminhos é substituído por `<usuario>`. Nenhuma tecla digitada é registrada, só a tecla que você configurou para repetir.

## Rodar a partir do código

Requer Python 3.11+ (recomendado 3.12) no Windows.

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
python run.py
```

Testes:

```bash
pytest -q
```

Gerar o `.exe` localmente (o mesmo comando do pipeline):

```bash
pyinstaller --noconfirm --clean --onefile --windowed --name AutoKeyPixel --collect-submodules keyboard run.py
```

## Pipeline (GitHub Actions)

`.github/workflows/build.yml` roda em `windows-latest` a cada push, pull request ou execução manual:

1. instala as dependências;
2. roda os testes unitários e um *smoke test* da interface;
3. gera `AutoKeyPixel.exe` com PyInstaller;
4. publica o `.exe` como artefato do build;
5. em push na `main`, lê `__version__` e, se ainda não existir a Release `v<versão>`, **publica a Release** com `AutoKeyPixel.exe` e `AutoKeyPixel-v<versão>-windows.zip`;
6. se uma Release for criada manualmente pela página do GitHub (ou uma tag `v*` for enviada), anexa os mesmos dois arquivos a ela.

Para publicar uma nova versão, aumente `__version__` em `autokey_pixel/__init__.py` (e em `pyproject.toml`) e faça push na `main`. A Release sai em cerca de 2 minutos.

## Arquitetura

```
run.py                       # launcher (usado pelo PyInstaller)
autokey_pixel/
├── main.py                  # define DPI awareness ANTES do Qt e abre a janela
├── core/
│   ├── win32.py             # ctypes: SendInput, GetCursorPos, GetPixel, DPI, elevação
│   ├── pixel.py             # captura (x, y, r, g, b)
│   ├── timing.py            # jitter + espera interrompível de alta resolução
│   ├── repeater.py          # thread: pressiona → segura → solta → espera
│   └── hotkeys.py           # hotkeys globais (biblioteca keyboard)
├── config/profile.py        # perfil (dataclass) + persistência JSON
├── core/logging_setup.py    # log rotativo, captura de exceções, dados do sistema
├── core/diagnostics.py      # pacote .zip de diagnóstico
└── ui/
    ├── main_window.py       # janela PySide6
    └── widgets.py           # campo de hotkey e botão de captura de tecla
tests/                       # pytest (lógica independente de Windows)
```

Pontos de projeto:

- A repetição roda numa thread separada; os eventos voltam para a interface via *signals* do Qt.
- A tecla é **sempre liberada** ao parar, mesmo se a parada ocorrer no meio do pressionamento.
- A espera usa `time.sleep` (timer de alta resolução no Windows desde o Python 3.11) em fatias de 10 ms contra um prazo em `perf_counter`. Isso dá precisão de milissegundos e parada quase instantânea.

## Política de assinatura de código

Free code signing provided by [SignPath.io](https://signpath.io), certificate by [SignPath Foundation](https://signpath.org).

- O `AutoKeyPixel.exe` das Releases é compilado no GitHub Actions a partir deste repositório e assinado com o certificado da SignPath Foundation, que aparece como publicador.
- Papéis: autor, revisor e aprovador de cada release: [@bsfraga](https://github.com/bsfraga). Toda assinatura exige aprovação manual.
- Privacidade: o programa não envia dados a servidores externos, exceto a consulta de atualização ao GitHub (veja *Atualização automática*).
- Detalhes técnicos: [docs/ASSINATURA.md](docs/ASSINATURA.md).

## Licença

MIT
