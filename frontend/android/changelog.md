# Ghi chú phát hành — hiện trong sheet "Có bản cập nhật" của app

> Mỗi bản một mục `## <versionName>` khớp đúng `versionName` trong
> `frontend/android/app/build.gradle`. `tools/android/release_manifest.py` đọc
> mục này và gửi lên điện thoại cùng thông tin bản mới, nên viết ngắn, tiếng
> Việt, mỗi dòng một việc người dùng thấy được. Không có mục cho version đang
> phát hành thì sheet chỉ hiện số bản + dung lượng.

## 1.8

- Font chữ đọc đổi được trên app (trước đây app nạp font qua `http` nên
  trình duyệt chặn, chỉ hiện font hệ thống).
- App tự tải và cài bản mới từ máy chủ (chưa có nút trên giao diện).

## 1.7

- Thử nghiệm: app tự tải và cài bản mới (chưa có nút trên giao diện).

## 1.6

- Toàn màn hình giờ trả lại cả dải status bar, không chỉ ẩn biểu tượng.
- APK tự cập nhật trong app: bấm Cập nhật là tải và cài, không cần chép file.

## 1.5

- Toàn màn hình trên app đã chiếm đúng toàn bộ màn hình.
- Sửa lỗi thước đo `--safe-top` còn giữ 49 px khi thanh hệ thống đã ẩn.
