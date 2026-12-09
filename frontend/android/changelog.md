# Ghi chú phát hành — hiện trong sheet "Có bản cập nhật" của app

> Mỗi bản một mục `## <versionName>` khớp đúng `versionName` trong
> `frontend/android/app/build.gradle`. `tools/android/release_manifest.py` đọc
> mục này và gửi lên điện thoại cùng thông tin bản mới, nên viết ngắn, tiếng
> Việt, mỗi dòng một việc người dùng thấy được. Không có mục cho version đang
> phát hành thì sheet chỉ hiện số bản + dung lượng.

## 1.18

- Đọc to **không còn nhảy sang chương sau**: nguồn audio kết thúc sớm (trình
  phát bị thay khi bấm nhanh "Đoạn sau") không được coi là "hết chương" nữa.
- Bấm "Đoạn sau" giữa lúc chương đang chuẩn bị audio không còn làm tắt đọc.
- Sửa mất tiếng khi bấm "Đoạn sau" nhiều lần liên tiếp trên Android.

## 1.17

- Đọc to **không còn tự dừng sau vài chương**: khi app tự sang chương mới, nó
  nạp thêm 2 chương kế vào hàng đợi của trình phát (trước đây hàng đợi chỉ có 2
  chương rồi cạn, hết là dừng).

## 1.16

- Khi đọc to tự sang chương mới, **highlight câu** cũng đi theo (trước đây chỉ
  còn highlight cả đoạn, mất phần tô sáng câu đang đọc).

## 1.15

- Đọc to sang chương mới thì **không còn bị mất tiếng**: trang chỉ chuyển chữ và
  highlight theo giọng đọc, không dừng rồi phát lại chương nữa.

## 1.14

- Khi đọc to tự chuyển sang chương sau, màn hình giờ đi theo giọng đọc: đúng
  chương, đúng đoạn đang đọc (trước đây tiếng đã sang chương mới mà chữ và
  highlight vẫn nằm ở chương cũ).

## 1.13

- Sửa lỗi bấm "Đoạn sau"/"Đoạn trước" liên tục bị chồng tiếng: mỗi lần đổi
  đoạn không còn để lại một trình phát cũ đang đọc dưới giọng mới (trước đây
  bấm 4 lần là 4 luồng âm thanh cùng lúc).
- App không còn tự tắt đột ngột khi chương phải tải lâu (dịch vụ phát nhạc
  không kịp lên foreground trong 5 giây).

## 1.12

- Sửa lỗi bấm "Chương sau" liên tục bị chồng tiếng (nhiều giọng đọc cùng lúc):
  chỉ một engine phát tại một thời điểm, và một lượt tải xong muộn không còn
  khởi động thêm trình phát cho chương đã bỏ.

## 1.11

- Chương chưa có audio: app **chờ máy chủ tạo audio** (có dòng tiến độ) rồi phát
  một file liền mạch, thay vì đọc từng câu rời rạc.

## 1.10

- Đọc aloud tự sang chương kế cả khi màn hình tắt, và về đúng chương khi mở lại.
- Tô sáng + tự cuộn lại chạy khi phát bằng service (trước đây có lúc không
  tô sáng gì cho tới khi bấm lại).

## 1.9

- Đọc aloud vẫn chạy khi tắt màn hình (foreground service, như app nghe nhạc):
  có thông báo và nút tạm dừng/tiếp tục trên màn hình khoá.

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
