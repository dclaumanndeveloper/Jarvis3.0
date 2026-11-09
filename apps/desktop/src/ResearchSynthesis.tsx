export type ReadSource = { source_id: string; label?: string; url: string; title: string; text: string; truncated: boolean; retrieved_at: string };
export type SynthesisPreview = { kind: "synthesize"; request_id: string; payload_hash: string; destination: string; expires_in: number; question: string; sources: ReadSource[]; identity: { name: string; digest: string } };
type Claim = { text: string; evidence: { source: string; quote: string }[] };
export type Synthesis = { question: string; identity: { name: string; digest: string }; sources: ReadSource[]; findings: Claim[]; disagreements: Claim[]; gaps: string[] };

export function ResearchSynthesis({ sources, selected, question, available, blocked, preview, result, onSelect, onQuestion, onPrepare, onRead }: {
  sources: ReadSource[]; selected: Set<string>; question: string; available: boolean; blocked: boolean; preview: SynthesisPreview | null; result: Synthesis | null;
  onSelect: (id: string) => void; onQuestion: (question: string) => void; onPrepare: () => void; onRead: (url: string) => void;
}) {
  const count = sources.filter(source => selected.has(source.source_id)).length;
  return <section className="research-synthesis"><h2>Síntese com IA local e citações</h2>
    <p>Leia primeiro as páginas desejadas. Até cinco leituras ficam nesta sessão; selecione de uma a três. Não há busca adicional nem envio automático ao modelo.</p>
    {!available && <p>Habilite a pesquisa e configure/habilite um modelo de texto local em Sistema → IA local. O modelo será verificado ao preparar a revisão; nenhum download automático.</p>}
    <fieldset disabled={blocked || !available}><legend>Escolher fontes já lidas</legend>
      {sources.length === 0 && <p>Nenhuma página lida nesta sessão. Trechos do buscador não são fontes elegíveis.</p>}
      {sources.map(source => <label className="memory-entry" key={source.source_id}><input type="checkbox" checked={selected.has(source.source_id)} disabled={!selected.has(source.source_id) && count >= 3} onChange={() => onSelect(source.source_id)} /><span><strong>{source.title}</strong><span className="research-url">{source.url}</span><small>{source.text.length} caracteres disponíveis · consulta {source.retrieved_at}{source.truncated ? " · leitura limitada" : ""}</small></span></label>)}
      <label>Pergunta para síntese<textarea maxLength={1000} value={question} onChange={event => onQuestion(event.target.value)} /></label>
      <button disabled={count === 0 || !question.trim()} onClick={onPrepare}>Revisar textos e envio ao Ollama</button>
    </fieldset>
    {preview && <aside className="proposal" aria-label="Prévia da síntese local"><h3>Conteúdo selecionado para esta síntese</h3><p>Destino local: {preview.destination} · modelo: {preview.identity.name}</p><small className="research-url">Digest: {preview.identity.digest}</small><pre className="note-content">{preview.question}</pre>
      {preview.sources.map(source => <details key={source.source_id}><summary>{source.label} · {source.title} · {source.text.length} caracteres{source.truncated ? " · texto limitado/cortado" : ""}</summary><p className="research-url">{source.url}</p><small>Consulta: {source.retrieved_at} · ID: {source.source_id}</small><pre className="note-content synthesis-text">{source.text}</pre></details>)}
      <p>Serão enviados somente estes textos (até 6.000 caracteres por fonte), pergunta e metadados, além das instruções fixas de síntese. O Ollama pode manter logs/cache; revise a configuração dele. A prévia expira em cinco minutos.</p>
    </aside>}
    {result && <article aria-label="Síntese com referências"><h3>Rascunho gerado pela IA local</h3><p>{result.question}</p><p role="note">Referências e trechos foram validados, não a veracidade ou a interpretação. Confira cada conclusão. Uma citação correta não comprova o achado.</p>
      {([['findings', 'Achados atribuídos às fontes'], ['disagreements', 'Divergências sugeridas pela IA']] as const).map(([group, title]) => <div key={group}><h3>{title}</h3>{result[group].length === 0 && <p>Nenhum item proposto pelo modelo.</p>}{result[group].map((claim, index) => <div className="proposal" key={index}><p>{claim.text}</p>{claim.evidence.map(evidence => <blockquote key={evidence.source}><a href={`#research-citation-${evidence.source}`}>[{evidence.source}]</a><p>{evidence.quote}</p></blockquote>)}</div>)}</div>)}
      <h3>Lacunas/limitações sugeridas — sem evidência suficiente</h3>{result.gaps.length === 0 ? <p>Nenhuma lacuna indicada pelo modelo; isso não significa pesquisa completa.</p> : <ul>{result.gaps.map((gap, index) => <li key={index}>{gap}</li>)}</ul>}
      <h3>Bibliografia dos textos enviados</h3><ol className="research-sources">{result.sources.map(source => <li id={`research-citation-${source.label}`} key={source.source_id}><strong>[{source.label}] {source.title}</strong><p className="research-url"><button type="button" role="link" className="source-link" disabled={blocked} onClick={() => onRead(source.url)}>{source.url}</button></p><small>Consulta {source.retrieved_at} · {source.text.length} caracteres usados{source.truncated ? " · texto limitado" : ""}</small><details><summary>Conferir texto enviado</summary><pre className="note-content synthesis-text">{source.text}</pre></details></li>)}</ol>
      <small>Modelo: {result.identity.name}. Sem ferramentas, gravação de notas, inclusão em memória ou execução de instruções das páginas. Resultado apenas em RAM.</small>
    </article>}
  </section>;
}
