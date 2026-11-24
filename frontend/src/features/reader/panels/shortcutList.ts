/** The reader's keyboard map, in the order the "?" dialog shows it.
 *
 *  One list, imported by both the dialog and the test: a shortcut that exists
 *  in the listener but not here is invisible, and one listed here but not bound
 *  is a lie. The dialog used to carry its own copy. */
import { t } from "../../../lib/i18n";

export type ShortcutRow = { keys: string[]; label: string };

export const READER_SHORTCUTS: ShortcutRow[] = [
  { keys: ["Space"], label: t("Đọc / tạm dừng") },
  { keys: ["←", "→"], label: t("Trang trước / sau (hoặc chương)") },
  { keys: ["↑", "↓"], label: t("Cuộn lên / xuống") },
  { keys: ["+", "-"], label: t("Phóng to / thu nhỏ chữ") },
  { keys: ["0"], label: t("Cỡ chữ mặc định") },
  { keys: ["T"], label: t("Mục lục") },
  { keys: ["/"], label: t("Tìm trong sách") },
  { keys: ["N"], label: t("Ghi chú & đánh dấu") },
  { keys: ["B"], label: t("Ghim trang này") },
  { keys: ["Esc"], label: t("Đóng bảng đang mở") },
  { keys: ["?"], label: t("Danh sách phím tắt") },
];
