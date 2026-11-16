import React from 'react';
import { createRoot } from 'react-dom/client';
import { ConversationCommandReview } from '../../src/ConversationCommandReview';

const command = {
  project_id: 'synthetic', expires_in: 60,
  approval: { approval_id: 'synthetic-approval', summary: 'Criar tarefa fictícia' },
  preview: { capability: 'tasks', action: 'create', data: { title: 'Tarefa fictícia' } },
};
createRoot(document.getElementById('root')).render(
  <ConversationCommandReview command={command} disabled={false} expiresAt={Date.now() + 60_000}
    onFinished={async () => { document.getElementById('root').textContent = 'Revisão encerrada'; }} />,
);
