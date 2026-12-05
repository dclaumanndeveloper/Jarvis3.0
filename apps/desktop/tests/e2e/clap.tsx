import { createRoot } from 'react-dom/client';
import { useState } from 'react';
import { WakeListener } from '../../src/WakeListener';

function Fixture() {
  const [draft, setDraft] = useState('');
  const [command, setCommand] = useState('');
  return <><WakeListener disabled={false} onBusy={() => {}} onDraft={setDraft} onCommand={setCommand} /><p data-testid="draft">{draft}</p><p data-testid="command">{command}</p></>;
}
createRoot(document.getElementById('root')!).render(<Fixture />);
