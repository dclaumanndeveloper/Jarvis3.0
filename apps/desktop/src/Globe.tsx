import { useEffect, useMemo, useRef, useState } from "react";
import { clampZoom, nearest, project, rotate, toLimb, unproject, validRing, type View } from "./globeMath";

export type GlobeContact = { key: string; layer: string; id: string; label: string; lat: number; lon: number; stale: boolean };
type Props = { contacts: GlobeContact[]; view: View; onView: (view: View) => void; selected: string | null; onSelect: (key: string | null) => void; center?: [number, number] | null; picking?: boolean; zoom?: number; onZoom?: (zoom: number) => void; onPick?: (lat: number, lon: number) => void };

const colors: Record<string, string> = { earthquakes: "#ff6b6b", satellites: "#ffd166", flights: "#6ee7ff", ships: "#7bd88f", traffic: "#c792ea", cameras: "#ffb86c", cameras_ca: "#ffb86c", cameras_sg: "#ffb86c", cameras_uk: "#ffb86c" };

export function Globe({ contacts, view, onView, selected, onSelect, center: chosen = null, picking = false, onPick, zoom = 1, onZoom }: Props) {
  const canvas = useRef<HTMLCanvasElement | null>(null);
  const drag = useRef<{ x: number; y: number; moved: number } | null>(null);
  const [rings, setRings] = useState<[number, number][][]>([]);
  useEffect(() => {
    // The outline is loaded only when a globe is shown, as its own chunk.
    let alive = true;
    void import("./earthLand.json").then(module => { if (alive) setRings((module.default as { rings: unknown[] }).rings.filter(validRing)); }).catch(() => undefined);
    return () => { alive = false; };
  }, []);
  const visible = useMemo(() => contacts.filter(contact => project(contact.lat, contact.lon, view).z > 0).length, [contacts, view]);

  useEffect(() => {
    const element = canvas.current;
    if (!element) return;
    const draw = () => {
      const size = Math.max(200, Math.min(element.clientWidth || 480, 720));
      const scale = window.devicePixelRatio || 1;
      element.width = element.height = Math.round(size * scale);
      const context = element.getContext("2d");
      if (!context) return;
      context.setTransform(scale, 0, 0, scale, 0, 0);
      const radius = (size / 2 - 6) * zoom, center = size / 2;
      const at = (x: number, y: number) => [center + x * radius, center - y * radius] as const;
      context.clearRect(0, 0, size, size);
      context.fillStyle = "#0b1730";
      context.beginPath(); context.arc(center, center, radius, 0, Math.PI * 2); context.fill();
      context.save();
      context.beginPath(); context.arc(center, center, radius, 0, Math.PI * 2); context.clip();
      context.strokeStyle = "rgba(160,190,255,0.16)"; context.lineWidth = 1;
      for (let lat = -60; lat <= 60; lat += 30) line(context, at, view, (i) => [lat, -180 + i * 3], 121);
      for (let lon = -180; lon < 180; lon += 30) line(context, at, view, (i) => [-90 + i * 3, lon], 61);
      context.fillStyle = "rgba(94,160,120,0.55)"; context.strokeStyle = "rgba(190,230,205,0.8)";
      for (const ring of rings) {
        context.beginPath();
        ring.forEach(([lon, lat], index) => { const [x, y] = at(...pair(toLimb(project(lat, lon, view)))); if (index === 0) context.moveTo(x, y); else context.lineTo(x, y); });
        context.closePath(); context.fill(); context.stroke();
      }
      context.restore();
      context.strokeStyle = "rgba(160,190,255,0.5)"; context.lineWidth = 1.5;
      context.beginPath(); context.arc(center, center, radius, 0, Math.PI * 2); context.stroke();
      for (const contact of contacts) {
        const point = project(contact.lat, contact.lon, view);
        if (point.z <= 0) continue;
        const [x, y] = at(point.x, point.y);
        context.globalAlpha = contact.stale ? 0.45 : 1;
        context.fillStyle = colors[contact.layer] ?? "#ffffff";
        context.beginPath(); context.arc(x, y, contact.layer === "satellites" ? 6 : contact.layer === "earthquakes" ? 4.5 : 3, 0, Math.PI * 2); context.fill();
        if (contact.key === selected) { context.globalAlpha = 1; context.strokeStyle = "#ffffff"; context.lineWidth = 2; context.beginPath(); context.arc(x, y, 10, 0, Math.PI * 2); context.stroke(); }
      }
      context.globalAlpha = 1;
      if (chosen) {
        const point = project(chosen[0], chosen[1], view);
        if (point.z > 0) {
          const [x, y] = at(point.x, point.y);
          context.strokeStyle = "#ffffff"; context.lineWidth = 2;
          context.beginPath(); context.arc(x, y, 7, 0, Math.PI * 2); context.moveTo(x - 12, y); context.lineTo(x + 12, y); context.moveTo(x, y - 12); context.lineTo(x, y + 12); context.stroke();
        }
      }
    };
    draw();
    const observer = new ResizeObserver(draw);
    observer.observe(element);
    return () => observer.disconnect();
  }, [contacts, view, selected, rings, chosen, zoom]);

  function geometry() {
    const element = canvas.current!;
    const size = Math.max(200, Math.min(element.clientWidth || 480, 720));
    return { size, radius: (size / 2 - 6) * zoom, center: size / 2 };
  }
  function pick(event: React.PointerEvent<HTMLCanvasElement>) {
    const { radius, center } = geometry();
    const rect = canvas.current!.getBoundingClientRect();
    const x = (event.clientX - rect.left - center) / radius, y = -(event.clientY - rect.top - center) / radius;
    if (picking && onPick) {
      const spot = unproject(x, y, view);
      if (spot) onPick(spot.lat, spot.lon);
      return;
    }
    const projected = contacts.map(contact => ({ contact, ...project(contact.lat, contact.lon, view) }));
    onSelect(nearest(projected, x, y, 14 / radius)?.contact.key ?? null);
  }

  return <canvas ref={canvas} className="globe" role="img" tabIndex={0}
    aria-label={`Globo: ${visible} de ${contacts.length} contato(s) visíveis. Arraste ou use as setas para girar e + e - para aproximar; a lista abaixo tem os mesmos dados.${picking ? " Clique no globo para escolher o ponto central; também é possível escolher uma cidade ou digitar as coordenadas." : ""}`}
    style={{ width: "min(100%, 520px)", aspectRatio: "1", touchAction: "none", cursor: picking ? "crosshair" : "grab", display: "block" }}
    onPointerDown={event => { event.currentTarget.setPointerCapture(event.pointerId); drag.current = { x: event.clientX, y: event.clientY, moved: 0 }; }}
    onPointerMove={event => { const state = drag.current; if (!state) return; const dx = event.clientX - state.x, dy = event.clientY - state.y; state.x = event.clientX; state.y = event.clientY; state.moved += Math.abs(dx) + Math.abs(dy); onView(rotate(view, dx, dy, geometry().radius)); }}
    onPointerUp={event => { const state = drag.current; drag.current = null; if (state && state.moved < 4) pick(event); }}
    onPointerCancel={() => { drag.current = null; }}
    onKeyDown={event => { const step = 10; const moves: Record<string, [number, number]> = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, step], ArrowDown: [0, -step] }; if (onZoom && ["+", "=", "-", "_"].includes(event.key)) { event.preventDefault(); onZoom(clampZoom(zoom * (event.key === "+" || event.key === "=" ? 1.5 : 1 / 1.5))); return; }
      const move = moves[event.key]; if (!move) return; event.preventDefault(); onView(rotate(view, move[0] * geometry().radius * Math.PI / 180, move[1] * geometry().radius * Math.PI / 180, geometry().radius)); }} />;
}

function pair(point: { x: number; y: number }) { return [point.x, point.y] as const; }

function line(context: CanvasRenderingContext2D, at: (x: number, y: number) => readonly [number, number], view: View, coordinate: (index: number) => [number, number], count: number) {
  let drawing = false;
  context.beginPath();
  for (let index = 0; index < count; index++) {
    const [lat, lon] = coordinate(index), point = project(lat, lon, view);
    if (point.z < 0) { drawing = false; continue; }
    const [x, y] = at(point.x, point.y);
    if (drawing) context.lineTo(x, y); else context.moveTo(x, y);
    drawing = true;
  }
  context.stroke();
}
