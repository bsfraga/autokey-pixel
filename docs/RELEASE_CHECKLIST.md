### Antes de publicar

1. - [ ] **Baixar e conferir.** Baixe os arquivos do rascunho e confira o SHA256 (`sha256sum -c SHA256SUMS`, ou `Get-FileHash` no Windows). Abra o `.exe` e o AppImage.
2. - [ ] **Perfil.** Salve com valores não padrão, feche e reabra; troque de perfil com edição pendente (deve perguntar Salvar/Descartar/Cancelar); JSON corrompido (avisa e **não apaga** o arquivo; fica uma cópia `.bak`); "Salvar como" com nome já existente.
3. - [ ] **Captura de pixel** com outro app em foco: X/Y/RGB/HEX conferem; DPI 100% e 150%; dois monitores.
4. - [ ] **Repetição.** Grave uma tecla; envie para um editor e meça 30 s de pausa/pressionada/jitter; limite de repetições; `F6` inicia e para; `F12` para na hora; a tecla sempre é solta ao parar.
5. - [ ] **Limites.** Mínimo e máximo de cada campo (pressionada de 10 ms a 10 s, pausa de 10 ms a 60 min, com aviso abaixo de 20 ms); jitter no teto (50%); distribuição gaussiana.
6. - [ ] **Hotkeys.** Gravar, limpar, duplicadas, tecla repetida igual à hotkey (deve recusar iniciar).
7. - [ ] **Windows.** Janela alvo como administrador + **Reiniciar como admin**; SmartScreen e antivírus.
8. - [ ] **Linux.** Sessão X11; sessão Wayland (GNOME e KDE); sem `libxcb-cursor0` (o AppImage já leva; a mensagem de erro deve ser clara no modo fora do AppImage).
9. - [ ] **Auto-update.** Instale a versão anterior, publique esta e confira a atualização; o botão de desligar impede qualquer checagem.
10. - [ ] **Diagnóstico.** Ajuda → Exportar diagnóstico; abra o `.zip` e confira que o usuário aparece como `<usuario>`.
11. - [ ] **Jogo ou app real** do dono (principalmente a pressionada curta).

### Depois de publicar

- [ ] A página da Release mostra `AutoKeyPixel.exe`, o `.zip`, o AppImage e o `SHA256SUMS`.
- [ ] `https://api.github.com/repos/bsfraga/autokey-pixel/releases/latest` aponta para esta versão.
