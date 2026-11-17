/** Job API refusals arrive as short English strings ("cannot resume a running
 *  job"); the job page shows them next to the buttons, in the page language. */
export const CANNOT_RESUME_RUNNING = "cannot resume a running job";

export function jobErrorText(err) {
  const message =
    err instanceof Error ? err.message : typeof err === "string" ? err : "";
  if (message.includes(CANNOT_RESUME_RUNNING)) {
    return "Job vẫn đang chạy (có thể ở tab khác hoặc tiến trình server khác) — trạng thái đã được cập nhật.";
  }
  if (message.includes("cannot edit a")) {
    return "Job đang chạy nên chưa sửa được thuộc tính.";
  }
  if (message.includes("cannot stop a")) {
    return "Job đã kết thúc nên không cần dừng nữa.";
  }
  return message;
}
