# NETRUNNER//HUD

Painel cyberpunk com o estado do notebook, exibido num Galaxy Tab A (SM-P550). O Moto Z2 Force virou o servidor de IA local (Termux + llama-server) e aparece no painel NODES.

O servidor roda no notebook, em `127.0.0.1:9100`, e nunca escuta na rede. O tablet o recebe por um túnel SSH reverso e abre `http://127.0.0.1:9100/` no navegador.

## Painéis

- CPU, memória, disco, rede, temperaturas e processos.
- **PROC::INSPECT**: toque no PROC::TOP para ver os detalhes e encerrar processos. Só processos do seu usuário; alguns nomes são protegidos.
- **NODES**: bateria, tensão, temperatura e tempo ligado do Moto Z2 e do tablet.
- **CLAUDE::LINK**: limites do plano (5h e semanal), custo do dia e tokens.
- **AGY::LINK**: o mesmo painel do CLAUDE::LINK para o Antigravity, com os limites dos modelos Gemini (5h e semanal, com o tempo até o reset), os créditos extras de IA no lugar do custo e os tokens do dia. No tablet os dois ficam lado a lado no topo. A cota vem de `agy -p /usage` a cada 5 minutos e os créditos de `agy -p /credits` a cada hora, rodando numa pasta vazia (`~/.cache/motoz2-hud/agy-cwd`) e com um único arquivo de log, que é sobrescrito (`~/.cache/motoz2-hud/agy-usage.log`). Esses comandos não chamam o modelo nem criam conversas. Os tokens são lidos dos bancos locais de conversas (`~/.gemini/antigravity*/conversations/*.db`, só leitura), do CLI e do app. O plano Google AI não cobra por token, então não há valor em $. Só a cota dos modelos Gemini aparece. A dos modelos Claude/GPT dentro do Antigravity não é mostrada.
- **CLAUDE aguardando**: um alarme no meio da tela, com moldura magenta pulsante (como o de temperatura, em outra cor), avisa quando uma sessão do Claude Code pede permissão, faz uma pergunta ou termina e fica esperando você. Toque no aviso para dispensar: a dispensa vale para o tablet e o notebook e continua valendo depois de recarregar a página. Um evento novo da mesma sessão mostra o aviso de novo. Com o notebook bloqueado, o aviso acende o tablet por 2 minutos.
- **DOCKER**, **GITHUB** e **SYS::MAINT** (apt, systemd, espaço livre).
- **AUDIO::STREAM**: o que está tocando (MPRIS), com controles, volume do PC (toque ou arraste a barra) e mudo. Volume e mudo funcionam mesmo sem nada tocando.
- **ATALHOS** (só no tablet): bloquear o PC, suspender (os dois pedem um segundo toque para confirmar) e escolher a saída de áudio padrão. O que estiver tocando muda de saída junto.
- **RASCUNHO** (só no tablet): bloco de desenho para a S Pen, com espessura pela pressão e o botão lateral como borracha. O dedo é ignorado, a menos que você ative "DEDO". Ao salvar, o PNG vai para `~/Notas/rascunho-AAAAMMDD-HHMMSS.png` no notebook. Em **GALERIA** aparecem os 30 rascunhos mais recentes. Tocar num deles abre o desenho para continuar por cima; ao salvar, vira um arquivo novo e o original fica.

**Tela do tablet**: apaga quando o notebook bloqueia, suspende ou desliga, e acende ao desbloquear. Para desligar esse comportamento, defina `HUD_TABLET_SCREEN=0` no serviço.

Em tela de toque com 900 px ou mais de largura, em paisagem, a página usa o layout de tablet. Para forçar esse layout, use `?layout=tablet`.

## Arquivos

| Arquivo | Papel |
|---|---|
| `hud_server.py` | servidor HTTP, coleta de métricas e as rotas `/api/*` |
| `hud_integrations.py` | feeds lentos (Docker, GitHub, Claude, Antigravity, mídia, manutenção) |
| `hud_claude.py` | uso do Claude Code |
| `hud_antigravity.py` | uso do Antigravity: cota, créditos e tokens |
| `hud_system.py` | MPRIS e manutenção do sistema |
| `hud_kill.py` | detalhes de processos e encerramento com travas |
| `hud_nodes.py` | bateria e uptime dos aparelhos via SSH |
| `hud_quick.py` | atalhos: bloquear e suspender o notebook |
| `hud_screen.py` | apaga e acende a tela do tablet junto com o bloqueio do notebook |
| `claude_attention.py` | hook do Claude Code: registra as sessões que esperam por você |
| `agy_attention.py` | hook do Antigravity (`agy`): registra as conversas que terminaram |
| `hud_attention.py` | lê esse registro para o alarme de aviso e acende o tablet |
| `claude_statusline.py` | statusLine do Claude Code; salva os limites do plano para o HUD |
| `index.html` | a página inteira (HTML, CSS e JS) |
| `fonts/` | Orbitron e Share Tech Mono (licença SIL OFL), servidas pelo próprio HUD para a página carregar sem internet |
| `deploy/systemd/` | serviços `--user`: o servidor, o túnel para o tablet e o túnel do llama-server do Moto Z2 |
| `deploy/tablet/` | `adb-wifi.sh`: script do Magisk que liga o adb na porta 5555 do tablet e bloqueia essa porta para quem vem da rede; `adb-tunnel.sh`: conecta o adb do notebook pelo SSH (`adb -s 127.0.0.1:15555`); `sshd-watchdog.sh`: script do Magisk que religa o sshd do Termux quando o Android o encerra, já que o SSH é o único acesso remoto ao tablet |
| `tests/` | testes automatizados (`unittest`, sem dependências extras) |

## Instalar ou atualizar

```sh
cp deploy/systemd/*.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now motoz2-hud tabletp550-hud-tunnel
```

O túnel e o NODES usam os aliases `motoz2` e `tabletp550` do `~/.ssh/config`.

## llama-server do Moto Z2

O HUD não consulta mais o llama-server. A interface web dele é aberta no navegador do notebook por um túnel SSH, para a chave da API não passar aberta pelo Wi-Fi:

```sh
systemctl --user enable --now motoz2-llama-tunnel
```

Depois abra `http://127.0.0.1:18080/`. Como é outro endereço, o navegador pede a chave de novo, e as conversas salvas no endereço antigo não aparecem nesse.

Com o túnel funcionando, o llama-server no celular pode escutar só em `127.0.0.1` (`--host 127.0.0.1` em `~/.termux/boot/start-llama`). Assim a porta 8080 deixa de ser acessível pela rede.

## Testes

```sh
python3 -m unittest discover -s tests -t .
```

Cobertura (usa o `coverage` via `uv`, sem instalar nada no sistema):

```sh
uv run --no-project --with coverage python -m coverage run --source=. --omit='tests/*' -m unittest discover -s tests -t .
uv run --no-project --with coverage python -m coverage report -m
```

Os testes do `hud_kill` criam e encerram processos `sleep` próprios. Nunca tocam em processos que já existiam. Os de rascunho gravam numa pasta temporária, nunca em `~/Notas`.

## Hook do Claude Code

O aviso depende de `claude_attention.py` registrado como hook assíncrono em `~/.claude/settings.json`, nos eventos `Notification`, `Stop`, `PreToolUse`, `PostToolUse`, `UserPromptSubmit` e `SessionEnd`:

```json
{"hooks": [{"type": "command", "command": "python3 ~/moto-z2-lineage/hud/claude_attention.py", "async": true}]}
```

O script não imprime nada e sempre sai com 0, para não afetar as sessões. Ele guarda só o nome do projeto, o estado e a hora em `~/.cache/motoz2-hud/claude-attention.json`, nunca o texto das conversas.

## Hook do Antigravity

O mesmo alarme mostra "ANTIGRAVITY · PRONTO" quando uma conversa do Antigravity termina. `agy_attention.py` fica registrado em `~/.gemini/config/hooks.json`, nos eventos `Stop` e `PreInvocation`. Isso foi testado no `agy` (CLI). Ainda não foi confirmado se o app do Antigravity também lê esse arquivo:

```json
{"netrunner-hud": {
  "Stop": [{"type": "command", "command": "python3 ~/moto-z2-lineage/hud/agy_attention.py", "timeout": 5}],
  "PreInvocation": [{"type": "command", "command": "python3 ~/moto-z2-lineage/hud/agy_attention.py", "timeout": 5}]}}
```

Os hooks do Antigravity são síncronos e precisam responder JSON: o script sempre imprime `{}` e sai com 0. Ele não é registrado em `PreToolUse`, cuja resposta obrigatória mudaria a aprovação das ferramentas. O Antigravity não tem evento para pedido de permissão nem pergunta, então só o "terminou" aparece. Parar a conversa (`USER_CANCELED`) não gera aviso, e uma nova mensagem apaga o aviso. O texto digitado (`lastUserInput`) nunca é guardado.
