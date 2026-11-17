# -*- coding: utf-8 -*-
"""Find candidate character names in the Vietnamese transcript."""
import collections
import re

text = open(
    r"C:\Users\phong\AppData\Local\Temp\opencode\yt_transcript_vi.txt",
    encoding="utf-8",
).read()

words = re.findall(r"\b[A-Z][a-zàáảãạăằắẳẵặâầấẩẫậèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵđ]{1,}\b", text)
cnt = collections.Counter(words)

skip = set(
    """Khi Nhưng Vậy Thế Trong Người Điều Không Chỉ Sau Trước Lúc Này Đó Được Đã Vì
    Như Nếu Dù Rất Còn Lại Cũng Phải Từ Ra Vào Đến Ở Bị Cho Bảo Nói Nhìn Giọng Giờ
    Ngày Hôm Đêm Sáng Tối Xe Nhà Con Gái Trai Ông Bà Anh Chị Em Tôi Cô Cháu Bác Đại
    Tiểu Thiếu Tiên Sinh Thầy Yến Đường Lâm Hạ Tô Lý Trần Vương Dương Phương Thảo Linh
    Trang Mai Hà Ngọc Thư Uyên Mẫn Khoa Minh Quân Phong Tinh Giao Rằng Đang Kể Thì Mà
    Để Hay Mới Chưa Gì Ai Nào Gì Có Hay Không Phải Thật Gặp Chạy Đứng Ngồi Khóc Cười
    Nhắc Còn Thì Vẫn Mới Chỉ Vừa Rồi Nữa Chỗ Đây Kia Hay Chứ Nhưng Mà Hay À Ơ Im
    Giọng Nói Hỏi Trả Lời Ôi Ha Kể Cho Rằng Nghĩ Tự Tay Chân Mắt Giọng Mặt Đầu Người
    Gã Ông Khiến Liền Gọi Đưa Đón Chở Mở Đóng Gõ Chạm Ôm Buông Nắm Rụng Rơi Đứng Lại
    """
    .split()
)

for w, c in cnt.most_common(200):
    if w not in skip and c >= 10:
        print(c, w)
