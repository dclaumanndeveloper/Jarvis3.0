import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { clampLat, clampZoom, distanceKm, nearest, project, rotate, toLimb, unproject, validRing, wrapLon } from '../src/globeMath.ts';

const close = (a, b, epsilon = 1e-9) => assert.ok(Math.abs(a - b) <= epsilon, `${a} != ${b}`);

test('the center of the view projects to the middle, facing the viewer', () => {
  const p = project(10, 20, { lat: 10, lon: 20 });
  close(p.x, 0); close(p.y, 0); close(p.z, 1);
});

test('the antipode is behind the globe and the limb is on the horizon', () => {
  close(project(0, 180, { lat: 0, lon: 0 }).z, -1);
  const limb = project(0, 90, { lat: 0, lon: 0 });
  close(limb.x, 1); close(limb.z, 0);
  close(project(90, 0, { lat: 0, lon: 0 }).y, 1);
  const pole = project(90, 123, { lat: 90, lon: 0 });
  close(pole.x, 0); close(pole.y, 0); close(pole.z, 1);
});

test('east is to the right and north is up', () => {
  assert.ok(project(0, 30, { lat: 0, lon: 0 }).x > 0);
  assert.ok(project(0, -30, { lat: 0, lon: 0 }).x < 0);
  assert.ok(project(30, 0, { lat: 0, lon: 0 }).y > 0);
});

test('every projected point stays on the unit sphere', () => {
  for (let lat = -90; lat <= 90; lat += 15) for (let lon = -180; lon <= 180; lon += 20) {
    const p = project(lat, lon, { lat: 33, lon: -70 });
    close(p.x * p.x + p.y * p.y + p.z * p.z, 1, 1e-9);
  }
});

test('longitude wraps and latitude is clamped', () => {
  assert.equal(wrapLon(190), -170); assert.equal(wrapLon(-190), 170); assert.equal(wrapLon(540), 180); assert.equal(wrapLon(0), 0);
  assert.equal(clampLat(100), 85); assert.equal(clampLat(-100), -85); assert.equal(clampLat(10), 10);
});

test('dragging right moves the surface right and dragging down shows more north', () => {
  const east = rotate({ lat: 0, lon: 0 }, 10, 0, 100);
  assert.ok(east.lon < 0); assert.equal(east.lat, 0);
  assert.ok(rotate({ lat: 0, lon: 0 }, 0, 10, 100).lat > 0);
  assert.equal(rotate({ lat: 84, lon: 0 }, 0, 10000, 100).lat, 85);
  assert.equal(rotate({ lat: 0, lon: 179 }, -10000, 0, 100).lon > -180, true);
  assert.deepEqual(rotate({ lat: 5, lon: 5 }, 0, 0, 0), { lat: 5, lon: 5 }, 'a zero radius never divides by zero');
});

test('hidden points are pushed onto the limb and visible ones are untouched', () => {
  const visible = { x: 0.1, y: 0.2, z: 0.9 };
  assert.equal(toLimb(visible), visible);
  const hidden = toLimb({ x: 0.3, y: 0.4, z: -0.8 });
  close(Math.hypot(hidden.x, hidden.y), 1); assert.equal(hidden.z, 0);
  assert.deepEqual(toLimb({ x: 0, y: 0, z: -1 }), { x: 1, y: 0, z: 0 });
});

test('picking takes the nearest visible point within range and ignores the far side', () => {
  const points = [{ id: 'a', x: 0.1, y: 0, z: 0.9 }, { id: 'b', x: 0.12, y: 0, z: 0.9 }, { id: 'hidden', x: 0.2, y: 0, z: -0.9 }];
  assert.equal(nearest(points, 0.119, 0, 0.05).id, 'b');
  assert.equal(nearest(points, 0.2, 0, 0.01), null, 'the hidden point is not selectable');
  assert.equal(nearest(points, 0.9, 0.9, 0.05), null);
  assert.equal(nearest([], 0, 0, 1), null);
});

test('only well-formed rings are drawn', () => {
  assert.equal(validRing([[0, 0], [1, 1], [2, 0]]), true);
  for (const bad of [[], [[0, 0], [1, 1]], [[0, 0], [1, 1], [200, 0]], [[0, 0], [1, 1], [2, 95]], [[0, 0], [1, 1], ['a', 0]], [[0, 0], [1, 1], [Number.NaN, 0]], [[0, 0], [1, 1], [2]], 'x', null]) {
    assert.equal(validRing(bad), false, JSON.stringify(bad));
  }
});

test('the bundled continent outline is sane and carries its public-domain provenance', () => {
  const land = JSON.parse(readFileSync(new URL('../src/earthLand.json', import.meta.url), 'utf8'));
  assert.match(land.license, /public domain/i);
  assert.match(land.source, /^https:\/\/raw\.githubusercontent\.com\/nvkelso\/natural-earth-vector\//);
  assert.match(land.source_sha256, /^[0-9a-f]{64}$/);
  assert.ok(land.rings.length > 100);
  assert.ok(land.rings.every(validRing), 'every ring is valid');
  assert.ok(land.rings.reduce((sum, ring) => sum + ring.length, 0) < 20000, 'the outline stays small');
});

test('unproject is the inverse of project for visible points, at any view', () => {
  const views = [{ lat: 0, lon: 0 }, { lat: -15, lon: -47 }, { lat: 60, lon: 170 }, { lat: -80, lon: -120 }];
  const points = [[0, 0], [-15.8, -47.9], [60.17, 24.94], [35.68, 139.69], [-33.87, 151.21], [10, -170]];
  for (const view of views) for (const [lat, lon] of points) {
    const p = project(lat, lon, view);
    if (p.z <= 0.05) continue;
    const back = unproject(p.x, p.y, view);
    close(back.lat, lat, 1e-6); close(wrapLon(back.lon - lon), 0, 1e-6);
  }
});

test('unproject refuses points outside the disc and keeps results in range', () => {
  assert.equal(unproject(1.01, 0, { lat: 0, lon: 0 }), null);
  assert.equal(unproject(0.8, 0.8, { lat: 0, lon: 0 }), null);
  assert.equal(unproject(Number.NaN, 0, { lat: 0, lon: 0 }), null);
  const middle = unproject(0, 0, { lat: 12, lon: 34 });
  close(middle.lat, 12); close(middle.lon, 34);
  const edge = unproject(1, 0, { lat: 0, lon: 0 });
  close(edge.lat, 0); close(edge.lon, 90);
  const pole = unproject(0, 0, { lat: 85, lon: 170 });
  assert.ok(pole.lat <= 90 && pole.lon >= -180 && pole.lon <= 180);
});

test('every listed place is a valid, unique coordinate', async () => {
  const { places } = await import('../src/places.ts');
  assert.ok(places.length >= 30);
  const names = new Set();
  for (const place of places) {
    assert.ok(place.name && !names.has(place.name)); names.add(place.name);
    assert.ok(place.lat >= -90 && place.lat <= 90 && place.lon >= -180 && place.lon <= 180);
  }
});

test('zoom stays within 1 to 6 and ignores bad values', () => {
  assert.equal(clampZoom(0.2), 1); assert.equal(clampZoom(99), 6); assert.equal(clampZoom(2.5), 2.5);
  assert.equal(clampZoom(Number.NaN), 1); assert.equal(clampZoom(Infinity), 1);
});

test('distanceKm is the great-circle distance', () => {
  close(distanceKm(10, 20, 10, 20), 0);
  assert.ok(Math.abs(distanceKm(0, 0, 0, 90) - 10007.5) < 15, 'a quarter of the equator');
  assert.ok(Math.abs(distanceKm(60.17, 24.94, 59.44, 24.75) - 82) < 4, 'Helsinki to Tallinn');
  close(distanceKm(-15.8, -47.9, 60.1, 24.9), distanceKm(60.1, 24.9, -15.8, -47.9), 1e-6);
});
