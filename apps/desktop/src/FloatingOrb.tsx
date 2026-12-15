import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { listen } from "@tauri-apps/api/event";
import { Sphere } from "./AssistantOrb";
import { IDLE_SNAPSHOT, ORB_EVENT, parseOrbSnapshot, type OrbSnapshot } from "./orbWindow";

/**
 * The always-on-top orb window ("#orb"). It only draws the sphere from the snapshots the main window emits:
 * no core token, no core URL, no text. Drag anywhere to move it; double-click closes it.
 */
export function FloatingOrb() {
  const [snapshot, setSnapshot] = useState<OrbSnapshot>(IDLE_SNAPSHOT);
  useEffect(() => {
    document.documentElement.classList.add("orb-float");
    let off: (() => void) | undefined, gone = false;
    listen<unknown>(ORB_EVENT, event => { const next = parseOrbSnapshot(event.payload); if (next) setSnapshot(next); })
      .then(unlisten => { if (gone) unlisten(); else off = unlisten; })
      .catch(() => { /* outside Tauri the orb simply stays idle */ });
    return () => { gone = true; off?.(); document.documentElement.classList.remove("orb-float"); };
  }, []);
  return <div className="floating-orb" data-tauri-drag-region role="img" aria-label="Jarvis flutuante; arraste para mover, clique duas vezes para fechar"
    onDoubleClick={() => { void invoke("close_orb_window").catch(() => undefined); }}>
    <Sphere energy={snapshot.energy} mode={snapshot.mode} wakeBeat={snapshot.wakeBeat} effort={snapshot.effort} tools={snapshot.tools} alertKey={snapshot.alertKey} />
  </div>;
}
