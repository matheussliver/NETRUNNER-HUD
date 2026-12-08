# NETRUNNER//HUD

Painel cyberpunk que mostra o estado de um notebook Linux numa segunda tela, de preferência um tablet Android velho preso na parede. Mostra CPU, memória, temperaturas, processos, Docker, GitHub e a música que está tocando. Mostra também o uso do **Claude Code** e do **Antigravity**, e dispara um alarme quando um agente de IA termina ou espera por você.

O servidor é Python puro, roda no notebook e escuta só em `127.0.0.1`. O tablet chega até ele por um túnel SSH reverso e abre a página no Chrome em tela cheia. Também dá para usar só no navegador do próprio notebook.

![NETRUNNER//HUD no layout de tablet](docs/screenshot.png)

<sub>Captura com dados de demonstração.</sub>

## O que aparece

| Painel | O que mostra |
|---|---|
| **CPU::CORE / CPU::TRACE** | uso total e por núcleo, load average, gráfico dos últimos 60 s |
| **MEM::BANK / DISK::NVME / NET::UPLINK** | memória e swap, leitura e escrita do disco, tráfego de rede |
| **THERMAL** | CPU, GPU e SSD, ventoinha e bateria, com alerta pulsante quando esquenta |
| **PROC::TOP** | processos que mais consomem. Um toque abre os detalhes e permite encerrar um processo (só os seus, com nomes protegidos) |
| **CLAUDE::LINK** | limites do plano do Claude Code (5h e semanal, com o tempo até o reset), custo estimado e tokens do dia |
| **AGY::LINK** | o mesmo para o Antigravity: cota dos modelos Gemini, créditos extras e tokens do dia |
| **DOCKER / GITHUB / SYS::MAINT** | containers, notificações e PRs, atualizações do apt, serviços com falha, espaço livre |
| **AUDIO::STREAM** | o que está tocando (MPRIS) com controles, volume e mudo do PC |
| **NODES** | bateria, tensão, temperatura e tempo ligado de aparelhos acessados por SSH |

Só no layout de tablet:

- **ATALHOS**: uma tela em abas, no estilo do menu rápido do Steam Deck. Tudo acontece na tela do PC; o tablet é o controle.
  - **APPS**: abre Terminal, VS Code, Firefox e outros apps com um toque.
  - **PROJETOS**: as pastas de projeto mais recentes, cada uma com botões para abrir no VS Code ou num terminal já dentro dela.
  - **CHAMADA**: mutar o microfone e desligar a webcam, em qualquer app de chamada (Meet, Zoom, Teams, Discord…).
  - **SISTEMA**: bloquear, suspender, reiniciar ou desligar o PC (pedem um segundo toque).
  - **ÁUDIO**: trocar a saída de áudio.
- **RASCUNHO**: bloco de desenho para caneta, com pressão e borracha. Salva PNG em `~/Notas` e tem uma galeria para continuar desenhos antigos.
- **Alarme dos agentes**: um aviso no meio da tela quando uma sessão do Claude Code pede permissão, faz uma pergunta ou termina, ou quando uma conversa do Antigravity termina. Um toque dispensa.
- **MIC e CAM no cabeçalho**: mostram se o microfone e a webcam estão ligados (vermelho quando desligados) e alternam com um toque, sem sair da tela principal.
- **Tela que acompanha o PC**: o tablet apaga quando o notebook bloqueia ou suspende e acende ao desbloquear. Se um agente precisar de você com o PC bloqueado, acende por 2 minutos.

O layout de tablet entra sozinho em telas de toque com 900 px ou mais em paisagem. Para forçar, use `?layout=tablet`.

## Requisitos

- Linux com systemd (sessão de usuário) e Python 3 (testado no 3.12).
- `psutil` e `dbus-python`. No Debian, Ubuntu e Mint: `sudo apt install python3-psutil python3-dbus`.

Os painéis abaixo dependem de ferramentas que você talvez já tenha. Sem elas, o painel correspondente fica vazio e o resto funciona:

| Recurso | Precisa de |
|---|---|
| Volume, mudo, saída de áudio | PipeWire (`wpctl`, `pw-dump`) |
| ATALHOS > APPS e PROJETOS | `python3-gi` (nomes e ícones dos apps), `gtk-launch`, uma sessão X11 |
| Mídia | um player com MPRIS (Firefox, Spotify, VLC…) |
| DOCKER | acesso ao socket do Docker |
| GITHUB | [`gh`](https://cli.github.com/) autenticado |
| SYS::MAINT | `apt` |
| Bloquear o PC, tela que acompanha o PC | Cinnamon (`cinnamon-screensaver`) |
| NODES, tablet | aparelhos acessíveis por `ssh` (Termux no Android) |
| CLAUDE::LINK, AGY::LINK | Claude Code e Antigravity (`agy`), ver [Integrações](#integrações) |

## Início rápido

```sh
git clone https://github.com/matheussliver/NETRUNNER-HUD.git
cd NETRUNNER-HUD
HUD_TABLET_SCREEN=0 python3 hud_server.py
```

Abra `http://127.0.0.1:9100/`. Para ver o layout de tablet no PC, use `http://127.0.0.1:9100/?layout=tablet`.

`HUD_TABLET_SCREEN=0` desliga o controle da tela do tablet, útil enquanto você não tem um.

## Rodar como serviço

A unit espera o repositório em `~/NETRUNNER-HUD`. Se você clonou em outro lugar, ajuste o `ExecStart` antes de copiar.

```sh
mkdir -p ~/.config/systemd/user
cp deploy/systemd/motoz2-hud.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now motoz2-hud
```

| Variável | Padrão | Para quê |
|---|---|---|
| `HUD_PORT` | `9100` | porta local do servidor |
| `HUD_TABLET_SCREEN` | `1` | `0` desliga o apagar e acender da tela do tablet |

## Apps e projetos dos ATALHOS

A lista fica em `~/.config/netrunner-hud/launcher.json`. Todos os campos são opcionais, e as mudanças valem sem reiniciar o servidor:

```json
{
  "apps": ["org.gnome.Terminal", "com.microsoft.VSCode", "firefox", "nemo", "steam"],
  "project_roots": ["~/projetos"],
  "projects_max": 8,
  "editor": ["code", "{dir}"],
  "terminal": ["gnome-terminal", "--working-directory={dir}"]
}
```

- `apps`: ids dos arquivos `.desktop`, sem a extensão (veja em `/usr/share/applications`). Apps não instalados são ignorados.
- `project_roots`: pastas cujas subpastas mais recentes aparecem em PROJETOS. Sem essa chave, a aba fica vazia.
- `editor` e `terminal`: comandos para abrir um projeto; `{dir}` vira a pasta.

O tablet só envia o id de um item da lista atual, nunca um comando ou um caminho. Cada app abre no seu próprio escopo do systemd, então reiniciar o HUD não fecha o que ele abriu.

## Microfone e webcam

- **Microfone:** mutado no PipeWire (`wpctl`), então todo app recebe silêncio. Não precisa configurar nada.
- **Webcam:** desligada abaixo dos apps. O script `deploy/camera/netrunner-camera` desautoriza a câmera USB: a luz apaga e nenhum app consegue abri-la até ela ser religada. Na chamada, a câmera aparece como desconectada; depois de religar, reative o vídeo no app. Como isso exige root, instale uma vez o script e uma regra sudo que libera só `on` e `off`, sem senha:
  ```sh
  sudo deploy/camera/install.sh
  ```
  Ao reiniciar o PC, a câmera volta ligada.

## Temas

Na aba **TEMA** dos ATALHOS há três visuais:

- **Cyberpunk** (padrão): neon ciano e magenta, com brilho e linhas de varredura.
- **Game Boy** (8 bits): os quatro verdes da tela original e a fonte Press Start 2P. Alertas, botões armados e MIC/CAM desligados aparecem como blocos invertidos.
- **RPG** (16 bits): janelas azuis com moldura branca e títulos dourados, como os menus dos RPGs de Super Nintendo.

A escolha fica salva no notebook (`~/.config/netrunner-hud/theme.json`), e toda tela com o HUD aberto troca junto em até um segundo. Para ver um tema só numa tela, sem salvar, abra a página com `?theme=gameboy`.

Para criar um tema, acrescente o nome em `THEMES` no `hud_theme.py` e no `index.html`. No CSS, crie um bloco `[data-theme="nome"]` com as cores em trio RGB (`--cyan-rgb: 0 240 255`, etc.) e as fontes, e, se quiser, regras `html[data-theme="nome"] …` para bordas e efeitos. Por fim, adicione um cartão na aba TEMA.

## Tablet Android

O tablet só precisa do **Termux** com `sshd` e do Chrome. Root é opcional.

1. **No Termux:** `pkg install openssh`, rode `sshd` e copie a sua chave pública para `~/.ssh/authorized_keys`. Para o `sshd` subir sozinho, use o **Termux:Boot** com um script em `~/.termux/boot/` contendo `termux-wake-lock` e `sshd`.
2. **No notebook:** crie um alias no `~/.ssh/config`. O código usa `tabletp550`; para usar outro nome, mude `TABLET_HOST` em `hud_screen.py` e `NODES` em `hud_nodes.py` (onde também ficam os outros aparelhos do painel NODES).
   ```
   Host tabletp550
       HostName <ip do tablet>
       Port 8022
       User <usuário do Termux>
   ```
3. **Túnel reverso:** o tablet passa a enxergar o HUD em `127.0.0.1:9100`.
   ```sh
   cp deploy/systemd/tabletp550-hud-tunnel.service ~/.config/systemd/user/
   systemctl --user daemon-reload
   systemctl --user enable --now tabletp550-hud-tunnel
   ```
4. **No Chrome do tablet:** abra `http://127.0.0.1:9100/` e toque em **JACK-IN** para entrar em tela cheia. Deixe "Permanecer ativo" ligado nas opções do desenvolvedor e o tablet no carregador.

**Com root (Magisk)**, o HUD também apaga e acende a tela e volta sozinho para a tela cheia. Em `deploy/tablet/` há scripts opcionais para `/data/adb/service.d/`:

- `sshd-watchdog.sh`: religa o `sshd` do Termux (via Termux:Boot) quando o Android o encerra.
- `mem-guard.sh`: em tablets com pouca RAM, fecha os apps que ficaram em segundo plano (`am kill-all`) quando a memória aperta, antes que o tablet comece a travar. Não mexe no Chrome com o HUD nem no Termux. Registra a memória a cada 10 minutos em `/data/local/tmp/mem-guard.log`.
- `adb-wifi.sh`: liga o adb por Wi-Fi, mas bloqueia a porta 5555 para a rede. Para usar o adb a partir do notebook, rode `deploy/tablet/adb-tunnel.sh`, que passa pelo SSH, e depois `adb -s 127.0.0.1:15555 …`.

O layout de tablet foi ajustado para 1024×768. Em outras telas funciona, mas o espaçamento pode pedir ajuste no CSS de `index.html`.

## Integrações

Nos exemplos, troque `/caminho/para/NETRUNNER-HUD` pelo caminho onde você clonou o repositório.

### Claude Code

- **Limites do plano (5h e semanal):** registre `claude_statusline.py` como statusLine em `~/.claude/settings.json`. Ele mostra uma linha de status curta e guarda os limites para o HUD.
  ```json
  {"statusLine": {"type": "command", "command": "python3 /caminho/para/NETRUNNER-HUD/claude_statusline.py"}}
  ```
- **Tokens do dia:** lidos dos registros locais do Claude Code (`~/.claude/projects`). Não precisa configurar nada.
- **Custo do dia:** vem do rastreador de custos do plugin [ECC](https://github.com/affaan-m/everything-claude-code) (`~/.claude/metrics/costs.jsonl`). Sem ele, o campo mostra `—`.
- **Alarme:** registre `claude_attention.py` como hook assíncrono nos eventos `Notification`, `Stop`, `PreToolUse`, `PostToolUse`, `UserPromptSubmit` e `SessionEnd`. Em cada um:
  ```json
  {"hooks": [{"type": "command", "command": "python3 /caminho/para/NETRUNNER-HUD/claude_attention.py", "async": true}]}
  ```
  O hook não imprime nada, sempre sai com 0 e guarda só o nome do projeto, o estado e a hora. Nunca guarda o texto das conversas.

### Antigravity

- **Cota e créditos:** o HUD roda `agy -p /usage` a cada 5 minutos e `agy -p /credits` a cada hora. Esses comandos não chamam o modelo nem criam conversas. O plano não cobra por token, então não há valor em $.
- **Tokens do dia:** lidos dos bancos locais de conversas (`~/.gemini/antigravity*/conversations/*.db`), só leitura.
- **Alarme:** crie `~/.gemini/config/hooks.json`:
  ```json
  {"netrunner-hud": {
    "Stop": [{"type": "command", "command": "python3 /caminho/para/NETRUNNER-HUD/agy_attention.py", "timeout": 5}],
    "PreInvocation": [{"type": "command", "command": "python3 /caminho/para/NETRUNNER-HUD/agy_attention.py", "timeout": 5}]}}
  ```
  O Antigravity não tem evento de pedido de permissão, então só aparece o aviso de "terminou". Testado com o `agy` (CLI).

## Segurança

O HUD controla o PC (encerrar processos, bloquear, suspender, volume), então ele se protege:

- Escuta só em `127.0.0.1`. O tablet entra pelo túnel SSH; nada fica exposto na rede.
- Recusa requisições cujo `Host` ou `Origin` não seja `localhost` ou `127.0.0.1`, o que barra ataques de DNS rebinding vindos de sites abertos no navegador.
- Toda ação exige o cabeçalho `X-HUD: 1`, que força uma verificação de CORS.
- Os atalhos só abrem apps e pastas da lista do `launcher.json`; nenhum comando vem do navegador.
- Encerrar processos só vale para processos do seu usuário e nunca atinge a sessão gráfica, o SSH nem o próprio HUD. Valores com cara de segredo na linha de comando (`--token`, `API_KEY=…`, senhas em URLs) aparecem como `•••`.
- Os arquivos de estado ficam em `~/.cache/motoz2-hud/`, com permissão 700.
- As fontes são servidas localmente; a página não carrega nada de fora.

## Testes

Só biblioteca padrão (`unittest`):

```sh
python3 -m unittest discover -s tests -t .
```

Os testes não tocam em processos, arquivos nem configurações reais: usam pastas temporárias e processos `sleep` próprios. Um teste de `test_kill.py` assume que o PID 1 pertence ao root, o que não vale dentro de alguns containers.

## Arquivos

| Arquivo | Papel |
|---|---|
| `hud_server.py` | servidor HTTP, coleta de métricas e rotas `/api/*` |
| `index.html` | a página inteira (HTML, CSS e JS, sem build) |
| `hud_integrations.py` | feeds lentos: Docker, GitHub, Claude, Antigravity, mídia, manutenção, nodes |
| `hud_claude.py`, `hud_antigravity.py` | uso do Claude Code e do Antigravity |
| `hud_system.py` | mídia (MPRIS), volume e saídas de áudio (PipeWire), manutenção |
| `hud_kill.py` | detalhes de processos e encerramento com travas |
| `hud_nodes.py` | bateria e tempo ligado dos aparelhos via SSH |
| `hud_quick.py` | atalhos de bloquear, suspender, reiniciar e desligar |
| `hud_launcher.py` | abas APPS e PROJETOS dos atalhos |
| `hud_privacy.py` | microfone mudo e webcam desligada (aba CHAMADA, MIC e CAM) |
| `hud_theme.py` | tema escolhido na aba TEMA |
| `hud_screen.py` | tela do tablet junto com o bloqueio do PC |
| `hud_attention.py` | lê o estado dos agentes para o alarme |
| `claude_attention.py`, `agy_attention.py` | hooks do Claude Code e do Antigravity |
| `claude_statusline.py` | statusLine do Claude Code |
| `fonts/` | Orbitron, Share Tech Mono, Press Start 2P, VT323 e Pixelify Sans (SIL Open Font License) |
| `deploy/systemd/` | serviços de usuário: o servidor, o túnel para o tablet e um túnel opcional para um llama-server remoto |
| `deploy/tablet/` | scripts opcionais do Magisk e o túnel de adb |
| `deploy/camera/` | script root que liga e desliga a webcam, e o instalador da regra sudo |
| `tests/` | testes automatizados |

## Licença

Código sob a licença [MIT](LICENSE). As fontes Orbitron, Share Tech Mono, Press Start 2P, VT323 e Pixelify Sans são distribuídas sem modificação sob a SIL Open Font License 1.1; os textos estão em `fonts/OFL-*.txt`.
