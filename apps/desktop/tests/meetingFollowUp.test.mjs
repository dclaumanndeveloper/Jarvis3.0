import test from "node:test";
import assert from "node:assert/strict";
import { extractSpeakerTags, followUpLabels, meetingFollowUps, renderMeetingTranscript, taskMeetingOrigin } from "../src/meetingFollowUp.ts";

const suggestion = (id, extra = {}) => ({ id, kind: "task", text: "Texto original", assignee: "Anterior", due_date: "2026-11-01", evidence: "Texto", applied: true, ...extra });
const meeting = (items) => ({ id: "meeting-1", title: "Revisão", transcript: "Texto", draft: "", created_at: "", suggestions: items });
const task = (id, extra = {}) => ({ id, title: "Título atual", status: "open", phase: "active", assignee: "Atual", due_date: "2026-11-12", steps: [], ...extra });

test("follow-up uses live task fields rather than the original suggestion", () => {
  const current = task("a", { steps: [{ id: "step", title: "Etapa", done: true }] });
  const result = meetingFollowUps(meeting([suggestion("a")]), [current]);
  assert.equal(result[0].task, current);
  assert.equal(result[0].state, "open");
  assert.equal(result[0].task.assignee, "Atual");
  assert.equal(result[0].task.due_date, "2026-11-12");
});

test("states reflect completion, pause, cancellation and resumption", () => {
  const source = meeting([suggestion("a")]);
  for (const [extra, state] of [[{}, "open"], [{ phase: "paused" }, "paused"], [{ phase: "cancelled" }, "cancelled"], [{ status: "completed" }, "completed"], [{ status: "completed", phase: "paused" }, "completed"], [{ phase: "active" }, "open"]]) {
    assert.equal(meetingFollowUps(source, [task("a", extra)])[0].state, state);
    assert.ok(followUpLabels[state]);
  }
});

test("missing and deleted tasks stay unavailable without creating replacements", () => {
  const source = meeting([suggestion("deleted")]);
  const before = JSON.stringify(source);
  const result = meetingFollowUps(source, [task("other")]);
  assert.equal(result[0].state, "unavailable");
  assert.equal(result[0].task, undefined);
  assert.equal(JSON.stringify(source), before);
});

test("pending suggestions, decisions and doubts are not counted as created tasks", () => {
  const source = meeting([suggestion("pending", { applied: false }), suggestion("decision", { kind: "decision" }), suggestion("question", { kind: "question" })]);
  assert.deepEqual(meetingFollowUps(source, [task("pending")]), []);
  assert.equal(taskMeetingOrigin([source], "pending"), undefined);
});

test("interrupted confirmation is discoverable without changing its approval state", () => {
  const source = meeting([suggestion("a", { applied: false, applying: true })]);
  const result = meetingFollowUps(source, [task("a")]);
  assert.equal(result[0].suggestion.applied, false);
  assert.equal(result[0].suggestion.applying, true);
  assert.equal(taskMeetingOrigin([source], "a"), source);
});

test("origin follows stable IDs even after title edits, restart and backup round-trip", () => {
  const source = JSON.parse(JSON.stringify(meeting([suggestion("a")])));
  assert.equal(taskMeetingOrigin([source], "a").id, source.id);
  assert.equal(meetingFollowUps(source, [task("a", { title: "Renomeada" })])[0].task.title, "Renomeada");
  assert.equal(taskMeetingOrigin([source], "unrelated"), undefined);
});

test("ordinary and legacy meetings without suggestions remain supported", () => {
  const source = { ...meeting([]), suggestions: undefined };
  assert.deepEqual(meetingFollowUps(source, []), []);
  assert.equal(taskMeetingOrigin([source], "a"), undefined);
});

test("joins never infer origin by duplicate titles or by other project data", () => {
  const first = meeting([suggestion("a")]);
  const other = { ...meeting([suggestion("b")]), id: "other-project-meeting" };
  assert.equal(meetingFollowUps(first, [task("b")])[0].state, "unavailable");
  assert.equal(taskMeetingOrigin([first], "b"), undefined);
  assert.equal(taskMeetingOrigin([other], "a"), undefined);
});

test("speaker tags and local aliases render per meeting without changing raw text", () => {
  const raw = "[Locutor 1] Abertura.\n[Locutor 2] Próximos passos.\n[Locutor 1] Encerramento.";
  assert.deepEqual(extractSpeakerTags(raw), ["Locutor 1", "Locutor 2"]);
  const rendered = renderMeetingTranscript(raw, { "Locutor 1": "Ana", "Locutor 2": "Carlos" });
  assert.match(rendered, /\[Locutor 1 — Ana\] Abertura\./);
  assert.match(rendered, /\[Locutor 2 — Carlos\] Próximos passos\./);
});
