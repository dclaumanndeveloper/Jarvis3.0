export type GraphNode = { id: string; source: string; title: string; degree: number; group: number };
export type GraphEdge = { a: string; b: string; score: number; terms: string[] };
export type Point = { x: number; y: number };

/** Deterministic force layout: the same graph always gives the same picture, with no randomness. */
export function layoutGraph(nodes: GraphNode[], edges: GraphEdge[], width: number, height: number, iterations = 160): Record<string, Point> {
  const n = nodes.length;
  const positions: Record<string, Point> = {};
  if (n === 0) return positions;
  const pad = 24;
  const cx = width / 2, cy = height / 2;
  const groups = Array.from(new Set(nodes.map(node => node.group))).sort((a, b) => a - b);
  const ring = Math.min(width, height) / 2 - pad - 30;
  const home: Record<number, Point> = {};
  const members: Record<number, GraphNode[]> = {};
  for (const node of nodes) (members[node.group] ??= []).push(node);
  groups.forEach((group, groupIndex) => {
    const angle = (2 * Math.PI * groupIndex) / groups.length;
    const gx = groups.length === 1 ? cx : cx + Math.cos(angle) * ring * 0.55;
    const gy = groups.length === 1 ? cy : cy + Math.sin(angle) * ring * 0.55;
    home[group] = { x: gx, y: gy };
    const list = members[group];
    const radius = Math.min(ring * 0.45, 12 + list.length * 5);
    list.forEach((node, index) => {
      const turn = (2 * Math.PI * index) / list.length;
      positions[node.id] = { x: gx + Math.cos(turn) * radius, y: gy + Math.sin(turn) * radius };
    });
  });
  const k = Math.sqrt((width * height) / Math.max(n, 1)) * 0.5;
  let temperature = Math.min(width, height) / 8;
  for (let step = 0; step < iterations; step++) {
    const force: Record<string, Point> = {};
    for (const node of nodes) force[node.id] = { x: 0, y: 0 };
    for (let i = 0; i < n; i++) {
      for (let j = i + 1; j < n; j++) {
        const a = positions[nodes[i].id], b = positions[nodes[j].id];
        let dx = a.x - b.x, dy = a.y - b.y;
        let distance = Math.hypot(dx, dy);
        if (distance < 0.01) { dx = ((i % 7) - 3) * 0.01 + 0.01; dy = ((j % 5) - 2) * 0.01 + 0.01; distance = Math.hypot(dx, dy); }
        if (distance > k * 2.2) continue; // far nodes do not push each other to the walls
        const push = Math.min((k * k) / distance, k * 4);
        force[nodes[i].id].x += (dx / distance) * push; force[nodes[i].id].y += (dy / distance) * push;
        force[nodes[j].id].x -= (dx / distance) * push; force[nodes[j].id].y -= (dy / distance) * push;
      }
    }
    for (const edge of edges) {
      const a = positions[edge.a], b = positions[edge.b];
      if (!a || !b) continue;
      const dx = a.x - b.x, dy = a.y - b.y;
      const distance = Math.max(Math.hypot(dx, dy), 0.01);
      const pull = (distance * distance) / k;
      force[edge.a].x -= (dx / distance) * pull; force[edge.a].y -= (dy / distance) * pull;
      force[edge.b].x += (dx / distance) * pull; force[edge.b].y += (dy / distance) * pull;
    }
    for (const node of nodes) {
      const p = positions[node.id], f = force[node.id];
      const anchor = home[node.group];
      f.x += (anchor.x - p.x) * 0.12 + (cx - p.x) * 0.01; f.y += (anchor.y - p.y) * 0.12 + (cy - p.y) * 0.01;
      const magnitude = Math.max(Math.hypot(f.x, f.y), 0.01);
      const move = Math.min(magnitude, temperature);
      p.x = Math.min(width - pad, Math.max(pad, p.x + (f.x / magnitude) * move));
      p.y = Math.min(height - pad, Math.max(pad, p.y + (f.y / magnitude) * move));
    }
    temperature *= 0.97;
  }
  return positions;
}
