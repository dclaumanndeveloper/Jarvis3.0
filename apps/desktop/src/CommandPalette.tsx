import { useEffect, useMemo, useRef, useState } from "react";

export type PaletteItem = { id: string; label: string; hint: string };

// "Ir para…": jump to any screen by typing. Ctrl+K / Cmd+K opens it from anywhere; Esc closes; arrows and Enter pick.
// It only navigates between screens: it never runs an action, so it needs no review or confirmation.
export function CommandPalette({ items, disabled, onSelect, onClose }: { items: PaletteItem[]; disabled?: boolean; onSelect: (id: string) => void; onClose: () => void }) {
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const matches = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return needle ? items.filter(item => `${item.label} ${item.hint}`.toLowerCase().includes(needle)) : items;
  }, [items, query]);
  useEffect(() => { input.current?.focus(); }, []);
  useEffect(() => { setActive(0); }, [query]);
  const choose = (item: PaletteItem | undefined) => { if (item && !disabled) { onSelect(item.id); onClose(); } };
  return <div className="palette-backdrop" onMouseDown={event => { if (event.target === event.currentTarget) onClose(); }}>
    <div className="palette" role="dialog" aria-modal="true" aria-label="Ir para" onKeyDown={event => {
      if (event.key === "Escape") { event.preventDefault(); onClose(); }
      else if (event.key === "ArrowDown") { event.preventDefault(); setActive(current => Math.min(current + 1, Math.max(matches.length - 1, 0))); }
      else if (event.key === "ArrowUp") { event.preventDefault(); setActive(current => Math.max(current - 1, 0)); }
      else if (event.key === "Enter") { event.preventDefault(); choose(matches[active]); }
    }}>
      <input ref={input} className="palette-input" type="text" role="combobox" aria-expanded="true" aria-controls="palette-list" aria-activedescendant={matches[active] ? `palette-${matches[active].id}` : undefined} aria-label="Buscar tela" placeholder="Ir para… (Notas, Tarefas, Sistema)" value={query} onChange={event => setQuery(event.target.value)} />
      <ul id="palette-list" role="listbox" aria-label="Telas">
        {matches.length === 0 && <li className="palette-empty" role="presentation">Nenhuma tela encontrada.</li>}
        {matches.map((item, index) => <li key={item.id} id={`palette-${item.id}`} role="option" aria-selected={index === active} aria-disabled={disabled || undefined} className={index === active ? "active" : ""} onMouseEnter={() => setActive(index)} onClick={() => choose(item)}><span>{item.label}</span><small>{item.hint}</small></li>)}
      </ul>
      {disabled && <p className="palette-note" role="status">Aguarde a resposta da IA terminar para trocar de tela.</p>}
      <p className="palette-keys" aria-hidden="true">↑↓ escolher · Enter abrir · Esc fechar</p>
    </div>
  </div>;
}
