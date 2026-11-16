import React, { useState } from 'react';
import { createRoot } from 'react-dom/client';
import { ProviderChat } from '../../src/AIProviders';

function Fixture() {
  const [draft, setDraft] = useState('Primeira mensagem revisada');
  const [, setBusy] = useState(false);
  return <><button onClick={() => setDraft('Nova mensagem ditada e ainda não enviada')}>Simular nova transcrição</button>
    <ProviderChat projectId="personal" draft={draft} onDraftChange={setDraft} disabled={false} onFinished={async () => {}} onBusyChange={setBusy}><p>Modo local</p></ProviderChat></>;
}
createRoot(document.getElementById('root')).render(<Fixture />);
