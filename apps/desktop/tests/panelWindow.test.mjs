import { test } from "node:test";
import assert from "node:assert/strict";
import { panelView } from "../src/panelWindow.ts";

const views = ["overview", "tasks", "system"];
test("only a known view, never system, opens as a panel window", () => {
  assert.equal(panelView("#panel=tasks", views), "tasks");
  assert.equal(panelView("#panel=system", views), null);
  assert.equal(panelView("#panel=unknown", views), null);
  assert.equal(panelView("#panel=tasks&x=1", views), null);
  assert.equal(panelView("", views), null);
});
