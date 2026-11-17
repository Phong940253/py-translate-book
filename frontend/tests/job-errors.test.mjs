import assert from "node:assert/strict";
import { test } from "node:test";

import { jobErrorText } from "../src/features/jobs/jobErrors.mjs";

test("a refused resume explains that the job is running elsewhere", () => {
  const text = jobErrorText(new Error("cannot resume a running job"));
  assert.match(text, /Job vẫn đang chạy/);
  assert.match(text, /tab khác|server khác/);
});

test("editing a running job gets its own message", () => {
  assert.match(jobErrorText(new Error("cannot edit a running job")), /chưa sửa được/);
});

test("an unknown failure is passed through unchanged", () => {
  assert.equal(jobErrorText(new Error("HTTP 500")), "HTTP 500");
  assert.equal(jobErrorText("not found"), "not found");
  assert.equal(jobErrorText(null), "");
});
