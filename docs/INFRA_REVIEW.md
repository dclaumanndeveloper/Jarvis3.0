# Revisão da infraestrutura — recorte Wake opt-in

Revisão de código/configuração e verificações locais desta entrega, não auditoria
de segurança exaustiva, pentest ou certificação de paridade completa.

## Confirmado

- Versões Python/uv/Node/npm coincidem com `devtools/toolchain.json`. Locks Python,
  npm e Cargo estão presentes; `scripts/dev.py` rejeita drift de versões/manifestos.
- O doctor local falha por **rustc ausente**. Isso impede validação nativa local;
  não foi ignorado nem apresentado como build Rust aprovado.
- CI tem seis jobs: core/frontend/Rust em Ubuntu 24.04 e Windows 2025. Actions por
  SHA, `contents: read`, checkout sem credencial persistida, timeouts de 35 minutos,
  fail-fast desativado e gate agregado que exige sucesso de todos os jobs.
- Testes são opt-in no script e explicitamente ativados na CI. O escopo Rust é
  `cargo check --all-targets` e testes `voice_`, não E2E de hardware ou suíte geral.
- `core_launch_paths` encontra `.venv` e código do core no checkout sem variáveis
  obrigatórias; valida caminhos absolutos e arquivos antes de executar.
- Inicialização do core usa handshake temporário, deadline de 60 segundos e
  mata/recolhe o processo em falha. React não recebe token/URL do handshake.
- CSP restringe origem e permissões Tauri não incluem shell genérico. Esta
  entrega usa os comandos de voz existentes, sem ampliar capabilities.
- Wake/Whisper usam reserva de job, cancelamento e arquivos temporários com
  limites no módulo `voice_transcription.rs`. Inferência não autoriza ferramentas.
- `npm audit --json`, executado em `apps/desktop`, retornou **zero advisories**
  nesta consulta. Isso não cobre Rust, Python, executáveis externos ou CVEs futuras.

## Problemas e lacunas reais

1. **Piper sem deadline/cancelamento equivalente**: `speak_text` em `main.rs`
   usa `worker.wait()` e, no Windows, `PowerShell ... PlaySync().status()` sem
   timeout. Um executável/dispositivo travado pode prender essa operação e
   deixar temporários em alguns caminhos de erro. Deve migrar para worker
   limitado/cancelável com guarda de limpeza em uma entrega própria. O Wake
   para quando reprodução está ativa, mas não corrige o subprocesso Piper.
2. **Mic/GUI reais não cobertos pela CI**: testes de áudio usam mocks. Permissões
   WebView, suspensão do dispositivo, minimização e latência Windows exigem
   validação no computador alvo antes de uso diário.
3. **Qualidade Wake insuficiente**: os diagnósticos locais registraram falsos
   disparos em sinais sintéticos e falhas com fala ruidosa. Opt-in experimental
   não significa aprovação acústica nem autoriza ativação padrão.
4. **Empacotamento incompleto**: inicialização depende do checkout/venv; sidecar
   empacotado, instalador e assinatura não estão validados por esse fluxo.
5. **Reprodutibilidade parcial do sistema**: bibliotecas Linux vêm de apt sem
   versão fixada e imagens dos runners mudam; locks não fixam SO/WebView/SDK.
6. **Segurança de dependências incompleta**: há histórico de alerta glib moderado
   e acesso limitado à API de alertas. Não foi confirmado nesta revisão que o
   alerta foi corrigido; `npm audit` verde não resolve nem cobre esse achado.
7. **Observabilidade do core**: stdout do sidecar é descartado e stderr herdado;
   a mensagem de falha remete ao terminal. Sem logs persistentes estruturados
   ou pacote de diagnóstico redigido para usuários de distribuição.
8. **HTTP ao core sem timeout explícito**: `validate_client` constrói o cliente
   sem `timeout/connect_timeout`, e `core_health` aguarda `send()`/JSON sem prazo.
   Core que aceita conexão e não responde pode manter a UI em espera. A correção
   deve distinguir leitura de escrita potencialmente executada: timeout de efeito
   não autoriza retry nem recibo de falha definitivo.
9. **Janela de permissão do handshake no Unix — corrigida nesta entrega**:
   antes, `write_text` precedia `chmod(0o600)` e o temporário nascia 0644 com
   umask 022; a sessão Rust não definia modo privado. Diagnóstico isolado com
   token fictício confirmou essa janela, sem ler credenciais reais. Agora o
   handshake usa criação exclusiva já com 0600 e a sessão Rust nasce 0700 no
   Unix, protegendo também WAVs temporários. As ACLs Windows continuam herdadas.
   Testes Python verificam modo antes da escrita e preservação de arquivo em
   colisão; teste Rust `voice_` verifica diretório 0700 na CI Unix. Não há
   evidência de exploração; validação de ACL/hardware Windows segue pendente.

## Limites da entrega

O acompanhamento pós-merge corrigiu também a corrida de fechamento HTTP em
recusas de autenticação, com drenagem limitada após half-close. Consulte
[causa, limites e regressões](HTTP_TRANSPORT.md). Isso não resolve os timeouts
gerais HTTP/Piper listados acima.

O Wake acrescenta captura finita, parada, descarte de respostas tardias e criação
privada de temporários/handshake no Unix. Não
altera CI/regras administrativas, não atualiza dependências para produzir verde,
não instala ferramentas ao iniciar e não inclui áudio pessoal no Git.
Paridade continua parcial. Próximo trabalho recomendado de infraestrutura:
limitar HTTP/Piper e validar a distribuição e o ciclo de microfone no Windows.
