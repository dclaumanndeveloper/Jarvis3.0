// Orthographic globe math. Plain functions only, so Node can test them without a browser.

export type View = { lat: number; lon: number };
export type Projected = { x: number; y: number; z: number };

const RAD = Math.PI / 180;
export const MAX_LAT = 85;

export function wrapLon(value: number): number {
  let lon = ((value + 180) % 360 + 360) % 360 - 180;
  if (lon === -180 && value > 0) lon = 180;
  return lon;
}

export function clampLat(value: number): number {
  return Math.max(-MAX_LAT, Math.min(MAX_LAT, value));
}

/** Unit-sphere orthographic projection. z < 0 is behind the globe. */
export function project(lat: number, lon: number, view: View): Projected {
  const phi = lat * RAD, delta = (lon - view.lon) * RAD, center = view.lat * RAD;
  return {
    x: Math.cos(phi) * Math.sin(delta),
    y: Math.cos(center) * Math.sin(phi) - Math.sin(center) * Math.cos(phi) * Math.cos(delta),
    z: Math.sin(center) * Math.sin(phi) + Math.cos(center) * Math.cos(phi) * Math.cos(delta),
  };
}

export const MIN_ZOOM = 1, MAX_ZOOM = 6;

export function clampZoom(value: number): number {
  return Number.isFinite(value) ? Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, value)) : MIN_ZOOM;
}

/** Great-circle distance in kilometres. */
export function distanceKm(lat1: number, lon1: number, lat2: number, lon2: number): number {
  const a = Math.sin(((lat2 - lat1) * RAD) / 2) ** 2 + Math.cos(lat1 * RAD) * Math.cos(lat2 * RAD) * Math.sin(((lon2 - lon1) * RAD) / 2) ** 2;
  return 12742 * Math.asin(Math.sqrt(Math.min(1, Math.max(0, a))));
}

/** Inverse of `project` for a point inside the disc (x, y in unit-sphere coordinates); null outside the globe. */
export function unproject(x: number, y: number, view: View): View | null {
  const rho2 = x * x + y * y;
  if (!Number.isFinite(rho2) || rho2 > 1) return null;
  const z = Math.sqrt(1 - rho2), center = view.lat * RAD;
  const sinPhi = Math.max(-1, Math.min(1, y * Math.cos(center) + z * Math.sin(center)));
  const delta = Math.atan2(x, z * Math.cos(center) - y * Math.sin(center));
  return { lat: Math.asin(sinPhi) / RAD, lon: wrapLon(view.lon + delta / RAD) };
}

/** Drag by a pixel delta on a globe of the given radius: dragging right moves the surface right. */
export function rotate(view: View, dx: number, dy: number, radius: number): View {
  const scale = 1 / Math.max(1, radius) / RAD;
  return { lat: clampLat(view.lat + dy * scale), lon: wrapLon(view.lon - dx * scale) };
}

/** A hidden point is pushed onto the horizon so filled shapes follow the limb instead of crossing the globe. */
export function toLimb(point: Projected): Projected {
  if (point.z >= 0) return point;
  const length = Math.hypot(point.x, point.y);
  return length === 0 ? { x: 1, y: 0, z: 0 } : { x: point.x / length, y: point.y / length, z: 0 };
}

export function nearest<T extends { x: number; y: number; z: number }>(points: T[], x: number, y: number, maxDistance: number): T | null {
  let best: T | null = null, bestDistance = maxDistance;
  for (const point of points) {
    if (point.z < 0) continue;
    const distance = Math.hypot(point.x - x, point.y - y);
    if (distance <= bestDistance) { best = point; bestDistance = distance; }
  }
  return best;
}

export function validRing(ring: unknown): ring is [number, number][] {
  return Array.isArray(ring) && ring.length >= 3 && ring.every(point => Array.isArray(point) && point.length === 2
    && typeof point[0] === "number" && typeof point[1] === "number" && Number.isFinite(point[0]) && Number.isFinite(point[1])
    && point[0] >= -180 && point[0] <= 180 && point[1] >= -90 && point[1] <= 90);
}
