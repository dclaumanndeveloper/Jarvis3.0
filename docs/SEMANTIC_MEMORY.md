# Busca semântica local (parcial)

Atualização: [regressões dedicadas](REGRESSION_VALIDATION.md) agora cobrem os
contratos do serviço com adaptador de modelo falso. A verificação da entrega
original abaixo é histórica; não houve inferência real nessa regressão.

Em **Memória → Busca por significado**, seção recolhível. Desabilitada por padrão
e configurada por projeto, sem variáveis de ambiente. Salve, após revisão, o
endereço loopback do Ollama e um modelo de embeddings (padrão sugerido:
`nomic-embed-text`). Consultar modelos é explícito. O download usa a configuração
salva, exige confirmação e pode consumir internet/disco no Ollama; não instala o
servidor Ollama. Um modelo de conversa não necessariamente gera embeddings.

Carregue e selecione até 100 trechos do índice textual. A prévia exibe exatamente
título + quebra de linha + excerpt enviados. Confirme a geração separadamente.
Não há indexação automática, acesso a arquivos arbitrários ou inclusão de saúde.
Somente os trechos do índice textual são considerados; não é o documento integral.

Uma consulta de até 500 caracteres também tem prévia e confirmação. Somente a
consulta é enviada para gerar seu vetor; a comparação é local, por cosseno, até
1.000 vetores. Os dez melhores resultados não são prova de relevância. Leve-os
à seleção de contexto, selecione até oito e confirme pelo fluxo existente antes
de perguntar à IA. Este painel não envia mensagens nem executa ferramentas.

## Identidade, limites e cancelamento

- Vetores normalizados finitos, até 4.096 dimensões. Modelo, endereço e digest
  devem corresponder; digest é conferido antes e depois. Trechos alterados ou
  ausentes do índice textual não aparecem. Um índice textual congelado por
  rollback pode conter versões anteriores: a interface sinaliza essa condição.
- `/api/embed` usa `truncate: false`, lotes de quatro, sem truncamento silencioso.
  Todo lote selecionado é preparado em RAM e gravado numa única transação; erro
  antes do commit não grava parcialmente. Timeout por requisição: 120 segundos
  (download: 600); a duração total de vários lotes pode ser maior.
- Cancelamento cooperativo: uma chamada já recebida pelo Ollama pode continuar.
  Download interrompido é efeito incerto. Não há repetição automática. Um lote
  já confirmado não é desfeito por descartar o resultado.
- `semantic.sqlite3`, até 64 MiB, guarda preferências, vetores e hashes, não o
  texto bruto dos trechos. Vetores ainda são derivados potencialmente sensíveis:
  exclusão do original não remove automaticamente esses vetores; use a exclusão
  explícita. Não é criptografia nem apagamento seguro. Backups incluem o arquivo
  e podem manter versões antigas. Backup/restauração são bloqueados durante jobs.
- Consultas, seleção e resultados são efêmeros; auditoria registra ação/recibo,
  não o conteúdo bruto desses dados. O servidor Ollama é outro processo local e
  suas políticas próprias de logs/armazenamento continuam aplicáveis.

Referências oficiais: [embed](https://docs.ollama.com/api/embed),
[tags/digest](https://docs.ollama.com/api/tags),
[pull](https://docs.ollama.com/api/pull).

Além das preferências salvas em `semantic.sqlite3` (que mantêm a chave opt-in de
ativação), a prévia aceita **perfis locais** do projeto (`ollama` e `llama_cpp`
em loopback via `/v1/embeddings`). O `binding` salvo em SQLite separa vetores
por provedor, endereço, modelo e identidade, impedindo mistura silenciosa entre
modelos ou provedores diferentes. **Todos os perfis em nuvem (`openai`,
`nvidia`) são recusados** em embeddings/busca semântica enquanto o consentimento
NVIDIA de embeddings estiver desligado. Com o consentimento ligado, o perfil
NVIDIA usa `https://integrate.api.nvidia.com/v1/embeddings` e o modelo
`nvidia/nemotron-3.5-embed-1b`, avaliado em português, com vetor nativo de 2048
dimensões. O pedido envia `input_type` (`passage` ao indexar, `query` ao
consultar), `modality: text`, `encoding_format: float` e `truncate: END`.
`nvidia/llama-nemotron-embed-1b-v2` não estava no catálogo hospedado consultado
e é recusado. Lotes de até 4 textos, erro 429 sem repetição, falha offline sem
fallback local, e troca de provedor ou de dimensão exige reindexar.

Verificação desta entrega: regressões offline em `test_semantic_memory.py` e
`test_semantic_profiles.py` com modelos falsos e rotas HTTP locais (`LocalApiServer`),
além de build TypeScript/Vite e `check --scope core`; inferência real e GUI nativa
continuam sem validação. Grafo de conhecimento semântico do 2.0 e recuperação
automática continuam não implementados.
