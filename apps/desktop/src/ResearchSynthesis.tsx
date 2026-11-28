export type ReadSource = { source_id: string; label?: string; url: string; title: string; text: string; truncated: boolean; retrieved_at: string };
export type LlamaProfile = { id: string; name: string; model: string };
export type OllamaProfile = { id: string; name: string; model: string };
export type CloudProfile = { id: string; name: string; provider: string; provider_label: string; model: string; url: string };
export type SynthesisPreview = { kind: "synthesize"; engine?: "ollama" | "ollama_profile" | "llama_cpp" | "cloud"; cloud?: boolean; provider?: string; provider_label?: string; profile_name?: string | null; key?: string; effect?: string; request_id: string; payload_hash: string; destination: string; expires_in: number; question: string; criteria: string[] | null; sources: ReadSource[]; identity: { name: string; digest: string } };
type Claim = { text: string; evidence: { source: string; quote: string }[] };
export type Comparison = { kind: "comparison"; cloud?: boolean; provider_label?: string; question: string; criteria: string[]; identity: { name: string; digest: string }; sources: ReadSource[]; rows: { source: string; cells: { criterion: string; value: string; quote: string | null; verified: boolean }[] }[]; recommendation: { source: string | null; reason: string } };
export type Synthesis = { kind?: undefined; cloud?: boolean; provider_label?: string; question: string; identity: { name: string; digest: string }; sources: ReadSource[]; findings: Claim[]; disagreements: Claim[]; gaps: string[] };

export function ResearchSynthesis({ sources, selected, question, available, localAiReady = false, blocked, preview, result, mode, criteria, profiles, ollamaProfiles = [], cloudProfiles = [], profile, onProfile, onMode, onCriteria, onSelect, onQuestion, onPrepare, onRead }: {
  profiles: LlamaProfile[]; ollamaProfiles?: OllamaProfile[]; cloudProfiles?: CloudProfile[]; profile: string; onProfile: (id: string) => void; sources: ReadSource[]; selected: Set<string>; question: string; available: boolean; localAiReady?: boolean; blocked: boolean; preview: SynthesisPreview | null; result: Synthesis | Comparison | null;
  mode: "synthesis" | "comparison"; criteria: string; onMode: (mode: "synthesis" | "comparison") => void; onCriteria: (criteria: string) => void;
  onSelect: (id: string) => void; onQuestion: (question: string) => void; onPrepare: () => void; onRead: (url: string) => void;
}) {
  const count = sources.filter(source => selected.has(source.source_id)).length;
  const comparing = mode === "comparison";
  const chosenLlama = profiles.find(item => item.id === profile);
  const chosenOllama = ollamaProfiles.find(item => item.id === profile);
  const chosenCloud = cloudProfiles.find(item => item.id === profile);
  const hasSelection = Boolean(chosenLlama || chosenOllama || chosenCloud);
  const selectedValid = hasSelection || (localAiReady && profile === "");
  const target = chosenCloud ? `${chosenCloud.provider_label} (nuvem)` : chosenLlama ? "llama.cpp local" : "Ollama";
  const criteriaList = criteria.split("\n").map(item => item.trim()).filter(Boolean);
  const ready = comparing ? count >= 2 && criteriaList.length >= 1 && criteriaList.length <= 4 : count >= 1;
  const isCloudPreview = Boolean(preview && (preview.cloud || preview.engine === "cloud"));
  return <section className="research-synthesis"><h2>Síntese e comparação com IA e citações</h2>
    <fieldset disabled={blocked}><legend>O que fazer com as fontes</legend><label><input type="radio" name="research-mode" checked={!comparing} onChange={() => onMode("synthesis")} /> Sintetizar (1 a 3 fontes)</label> <label><input type="radio" name="research-mode" checked={comparing} onChange={() => onMode("comparison")} /> Comparar em tabela (2 a 3 fontes, até 4 critérios)</label></fieldset>
    <p>Leia primeiro as páginas desejadas. Até cinco leituras ficam nesta sessão; selecione de uma a três. Não há busca adicional nem envio automático ao modelo.</p>
    {!available && <p>Habilite a pesquisa e configure/habilite um modelo local em Sistema → IA local, ou cadastre um perfil local/cloud em Sistema → Provedores de IA. Nenhum envio ou download ocorre sem revisão.</p>}
    <fieldset disabled={blocked || !available}><legend>Escolher fontes já lidas</legend>
      <label>Modelo da síntese<select value={hasSelection ? profile : ""} onChange={event => onProfile(event.target.value)}><option value="">{localAiReady ? "Ollama local (Sistema → IA local)" : "Selecione um modelo…"}</option>{ollamaProfiles.map(item => <option key={item.id} value={item.id}>Ollama local · {item.name} ({item.model})</option>)}{profiles.map(item => <option key={item.id} value={item.id}>llama.cpp local · {item.name} ({item.model})</option>)}{cloudProfiles.map(item => <option key={item.id} value={item.id}>Nuvem ({item.provider_label}) · {item.name} ({item.model}) — envia textos</option>)}</select></label>
      {chosenCloud && <p role="note">Perfil em nuvem selecionado ({chosenCloud.provider_label} · {chosenCloud.model}): na revisão abaixo você verá os textos exatos por fonte e o alerta antes de qualquer envio.</p>}
      {sources.length === 0 && <p>Nenhuma página lida nesta sessão. Trechos do buscador não são fontes elegíveis.</p>}
      {sources.map(source => <label className="memory-entry" key={source.source_id}><input type="checkbox" checked={selected.has(source.source_id)} disabled={!selected.has(source.source_id) && count >= 3} onChange={() => onSelect(source.source_id)} /><span><strong>{source.title}</strong><span className="research-url">{source.url}</span><small>{source.text.length} caracteres disponíveis · consulta {source.retrieved_at}{source.truncated ? " · leitura limitada" : ""}</small></span></label>)}
      <label>{comparing ? "Objetivo da comparação" : "Pergunta para síntese"}<textarea maxLength={1000} value={question} onChange={event => onQuestion(event.target.value)} /></label>
      {comparing && <label>Critérios, um por linha (até 4, 80 caracteres cada)<textarea rows={4} value={criteria} onChange={event => onCriteria(event.target.value)} /></label>}
      <button disabled={!ready || !question.trim() || !selectedValid} onClick={onPrepare}>{comparing ? `Revisar comparação e envio ao ${target}` : `Revisar textos e envio ao ${target}`}</button>
    </fieldset>
    {preview && <aside className="proposal" aria-label={isCloudPreview ? "Prévia da síntese em nuvem" : "Prévia da síntese local"}><h3>Conteúdo selecionado para esta síntese</h3>
      {isCloudPreview && <p role="alert"><strong>Isto envia os textos exatos destas fontes para fora do seu computador.</strong></p>}
      {isCloudPreview ? <>
        <p>Destino (nuvem): {preview.profile_name} — {preview.provider_label}, modelo: {preview.identity.name}</p>
        <p className="research-url">Endereço fixo: <code>{preview.destination}</code></p>
        {preview.key && <p>Chave de API: {preview.key}</p>}
      </> : <>
        <p>Destino local: {preview.destination} · {preview.engine === "llama_cpp" ? `perfil llama.cpp: ${preview.profile_name} · ` : preview.engine === "ollama_profile" ? `perfil Ollama: ${preview.profile_name} · ` : ""}modelo: {preview.identity.name}</p>
        <small className="research-url">Digest: {preview.identity.digest}</small>
      </>}
      <pre className="note-content">{preview.question}</pre>
      {preview.criteria && <><h4>Critérios da tabela</h4><ul>{preview.criteria.map(item => <li key={item}>{item}</li>)}</ul></>}
      {preview.sources.map(source => <details key={source.source_id} open={isCloudPreview}><summary>{source.label} · {source.title} · {source.text.length} caracteres{source.truncated ? " · texto limitado/cortado" : ""}</summary><p className="research-url">{source.url}</p><small>Consulta: {source.retrieved_at} · ID: {source.source_id}</small><pre className="note-content synthesis-text">{source.text}</pre></details>)}
      <p>{isCloudPreview ? (preview.effect ?? "Envio externo sob sua confirmação.") : `Serão enviados somente estes textos (até 6.000 caracteres por fonte), pergunta e metadados, além das instruções fixas de síntese. ${preview.engine === "llama_cpp" ? "O servidor llama.cpp pode manter logs; revise a configuração dele." : "O Ollama pode manter logs/cache; revise a configuração dele."}`} A prévia expira em cinco minutos.</p>
    </aside>}
    {result && result.kind === "comparison" && <article aria-label="Comparação com citações"><h3>{result.cloud ? `Tabela gerada por IA em nuvem (${result.provider_label ?? "nuvem"} · envio revisado)` : "Tabela gerada pela IA local"}</h3><p>{result.question}</p><p role="note">Cada valor tem citação literal de uma fonte enviada. Isso não comprova veracidade, contexto nem preço vigente; “Não informado” significa que o modelo não trouxe citação verificável. A recomendação é opinião, sem autorização para agir.</p>
      <div className="table-scroll"><table><caption>Comparação por critério</caption><thead><tr><th scope="col">Fonte</th>{result.criteria.map(criterion => <th scope="col" key={criterion}>{criterion}</th>)}</tr></thead><tbody>{result.rows.map(row => { const source = result.sources.find(item => item.label === row.source); return <tr key={row.source}><th scope="row">[{row.source}] {source?.title}</th>{row.cells.map(cell => <td key={cell.criterion}>{cell.verified ? <><strong>{cell.value}</strong><blockquote>{cell.quote}</blockquote></> : <em>{cell.value}</em>}</td>)}</tr>; })}</tbody></table></div>
      <h3>Recomendação da IA (opinião)</h3><p>{result.recommendation.source ? `Sugere [${result.recommendation.source}]: ` : "Sem fonte sugerida: "}{result.recommendation.reason}</p>
      <h3>Bibliografia dos textos enviados</h3><ol className="research-sources">{result.sources.map(source => <li key={source.source_id}><strong>[{source.label}] {source.title}</strong><p className="research-url"><button type="button" role="link" className="source-link" disabled={blocked} onClick={() => onRead(source.url)}>{source.url}</button></p><small>Consulta {source.retrieved_at} · {source.text.length} caracteres usados{source.truncated ? " · texto limitado" : ""}</small></li>)}</ol>
      <small>Modelo: {result.identity.name}. Sem ferramentas, gravação de notas, inclusão em memória ou execução de instruções das páginas. Resultado apenas em RAM.</small>
    </article>}
    {result && result.kind !== "comparison" && <article aria-label="Síntese com referências"><h3>{result.cloud ? `Rascunho gerado por IA em nuvem (${result.provider_label ?? "nuvem"} · envio revisado)` : "Rascunho gerado pela IA local"}</h3><p>{result.question}</p><p role="note">Referências e trechos foram validados, não a veracidade ou a interpretação. Confira cada conclusão. Uma citação correta não comprova o achado.</p>
      {([['findings', 'Achados atribuídos às fontes'], ['disagreements', 'Divergências sugeridas pela IA']] as const).map(([group, title]) => <div key={group}><h3>{title}</h3>{result[group].length === 0 && <p>Nenhum item proposto pelo modelo.</p>}{result[group].map((claim, index) => <div className="proposal" key={index}><p>{claim.text}</p>{claim.evidence.map(evidence => <blockquote key={evidence.source}><a href={`#research-citation-${evidence.source}`}>[{evidence.source}]</a><p>{evidence.quote}</p></blockquote>)}</div>)}</div>)}
      <h3>Lacunas/limitações sugeridas — sem evidência suficiente</h3>{result.gaps.length === 0 ? <p>Nenhuma lacuna indicada pelo modelo; isso não significa pesquisa completa.</p> : <ul>{result.gaps.map((gap, index) => <li key={index}>{gap}</li>)}</ul>}
      <h3>Bibliografia dos textos enviados</h3><ol className="research-sources">{result.sources.map(source => <li id={`research-citation-${source.label}`} key={source.source_id}><strong>[{source.label}] {source.title}</strong><p className="research-url"><button type="button" role="link" className="source-link" disabled={blocked} onClick={() => onRead(source.url)}>{source.url}</button></p><small>Consulta {source.retrieved_at} · {source.text.length} caracteres usados{source.truncated ? " · texto limitado" : ""}</small><details><summary>Conferir texto enviado</summary><pre className="note-content synthesis-text">{source.text}</pre></details></li>)}</ol>
      <small>Modelo: {result.identity.name}. Sem ferramentas, gravação de notas, inclusão em memória ou execução de instruções das páginas. Resultado apenas em RAM.</small>
    </article>}
  </section>;
}
