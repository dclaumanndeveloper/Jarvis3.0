import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const versions = JSON.parse(readFileSync(new URL('../devtools/toolchain.json', import.meta.url), 'utf8'));

export function validateRuntime(node, agent) {
  const npm = /(?:^|\s)npm\/([^\s]+)/.exec(agent ?? '')?.[1];
  if (node !== versions.node || npm !== versions.npm) {
    throw new Error(`Use Node ${versions.node} e npm ${versions.npm}; consulte docs/DEVELOPMENT.md.`);
  }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try { validateRuntime(process.versions.node, process.env.npm_config_user_agent); }
  catch (error) { console.error(error.message); process.exitCode = 1; }
}
