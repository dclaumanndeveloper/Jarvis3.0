import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { activeTimers, beep, finished, formatRemaining, type AgendaItem, type Timer } from "./timerCountdown";

// Phase 16.4: reads the local agenda every 5 s (no network), ticks every second, and when a timer ends
// shows a notice on screen and, if enabled, plays three short beeps. It never creates or changes anything.
export function TimerCountdown() {
  const [items, setItems] = useState<AgendaItem[]>([]), [now, setNow] = useState(Date.now());
  const [ended, setEnded] = useState<Timer[]>([]);
  const [sound, setSound] = useState(() => { try { return localStorage.getItem("jarvis.timerSound") !== "off"; } catch { return true; } });
  const seen = useRef(new Map<string, Timer>()), announced = useRef(new Set<string>());
  useEffect(() => {
    let alive = true;
    const load = () => invoke<{ items: AgendaItem[] }>("local_agenda", { action: "read", parameters: {} }).then(value => { if (alive) setItems(value.items); }).catch(() => {});
    void load();
    const poll = setInterval(load, 5000), tick = setInterval(() => setNow(Date.now()), 1000);
    return () => { alive = false; clearInterval(poll); clearInterval(tick); };
  }, []);
  const timers = activeTimers(items, now);
  useEffect(() => {
    timers.filter(item => item.remaining > 0).forEach(item => seen.current.set(item.id, item));
    const done = finished(seen.current, items, now, announced.current);
    if (done.length) { setEnded(list => [...list, ...done].slice(-3)); if (sound) beep(); }
  }, [now]);
  function toggle(next: boolean) { setSound(next); try { localStorage.setItem("jarvis.timerSound", next ? "on" : "off"); } catch {} }
  if (!timers.length && !ended.length) return null;
  return <div className="timer-countdown" role="region" aria-label="Temporizadores">
    {timers.filter(item => item.remaining > 0).map(item => <p key={item.id} role="timer" aria-live="off">⏱ {item.label}: <strong>{formatRemaining(item.remaining)}</strong></p>)}
    {ended.map(item => <p key={item.id} role="alert">⏰ {item.label} terminou. <button onClick={() => setEnded(list => list.filter(other => other.id !== item.id))}>Dispensar</button></p>)}
    <label className="toggle"><input type="checkbox" checked={sound} onChange={event => toggle(event.target.checked)} />Tocar som ao terminar</label>
  </div>;
}
