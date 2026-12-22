-- Generated from story_data/seed_glossaries/soft_voice_surfaces.json v36
-- Soft-voice bulk mop for story 1a1af87a-e85e-476f-87b7-1aeac2dadb1d ch1-80
-- Surfaces: 207 (longest-first, case-insensitive) preset=calques
-- Mode: UPDATE

BEGIN;

WITH updated AS (
  UPDATE chapters
  SET polished_text_content = regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(polished_text_content, 'việc\ vượt\ qua\ võ\ công\ mà\ tôi\ theo\ đuổi\ suốt\ đời\ trong\ thế\ Võ\ Lâm', 'việc siêu việt võ đạo Võ Lâm mà tôi theo đuổi suốt đời', 'gi'), 'Kỹ\ Thuật\ Tu\ Luyện\ Vượt\ Trội\ và\ Tiêu\ Hết\ Võ\ Thuật', 'Việt Tu Cùng Võ Lục', 'gi'), 'Công\ pháp\ Nhìn\ Thấu\ Tu\ Chân\ và\ vượt\ qua\ võ\ thuật', 'Điều Tu Việt Võ Lục', 'gi'), 'Thứ\ mười\ bảy\ Biến\ Hóa\ Núi\ Rừng\ Bùng,\ Đùng\ Đùng!', 'Thức thứ chín: Sơn Thủy Họa!', 'gi'), 'Kinh\ Văn\ Nhìn\ Thấu\ Tu\ Chân\ và\ Vượt\ Qua\ Võ\ Thuật', 'Điều Tu Việt Võ Lục', 'gi'), 'Thuật\ Phá\ Sơn\.\ Động\ 19\.\ Vang\ Sơn,\ Đáp\ Thung\.', 'Đoạn Sơn Kiếm Pháp. Thức thứ mười chín: Sơn Minh Cốc Ứng.', 'gi'), 'Kỷ\ Lục\ Nhìn\ Thấy\ Tu\ Đạo\ và\ Vượt\ Qua\ Võ\ Thuật', 'Điều Tu Việt Võ Lục', 'gi'), 'Thuật\ Đoạn\ Sơn\.\ Động\ 20\.\ Chín\ Núi\ Tám\ Biển\.', 'Đoạn Sơn Kiếm Pháp. Thức thứ hai mươi: Cửu Sơn Bát Hải.', 'gi'), 'Thuật\ Đoạn\ Sơn\.\ Động\ 20\.\ Chín\ Núi\ Tám\ Biển', 'Đoạn Sơn Kiếm Pháp. Thức thứ hai mươi: Cửu Sơn Bát Hải', 'gi'), 'Văn\ Bước\ Qua\ Tu\ Chân\ và\ Hết\ Hồn\ Võ\ Thuật', 'Việt Tu Cùng Võ Lục', 'gi'), 'Phương\ Pháp\ Dao\ Mạch,\ Động\ 9,\ Núi\ Rồng\.', 'Đoạn Mạch Đao Pháp, Thức thứ chín: Long Khâu.', 'gi'), 'Phương\ Pháp\ Dao\ Mạch,\ Động\ 9,\ Núi\ Rồng', 'Đoạn Mạch Đao Pháp, Thức thứ chín: Long Khâu', 'gi'), 'thế\ giới\ vượt\ qua\ Ngũ\ Khí\ Hướng\ Nguyên', 'cảnh giới vượt qua Ngũ Khí Hướng Nguyên', 'gi'), 'Thứ\ mười\ hai\ Chín\ Ánh\ Sáng\ Nổi\ Lên\ Núi', 'Thức thứ mười hai: Thập Nhị Quang Nhật Xuất Phong', 'gi'), 'Nhìn\ Thấu\ Tu\ Chân\ và\ vượt\ qua\ võ\ thuật', 'Điều Tu Việt Võ Lục', 'gi'), 'Phương\ Pháp\ Dao\ Mổ\ Xuyên\ Mạch\ Gió\ Núi', 'Đoạn Mạch Đao Pháp, Sơn Phong', 'gi'), '''Ký\ Ức\ Tu\ Tiên''\ và\ ''Hết\ Sức\ Võ\ Công''', 'Việt Tu Cùng Võ Lục', 'gi'), 'hai\ mươi\ động\ tác\ Đoạn\ Sơn\ Kiếm\ Pháp', 'hai mươi thức Đoạn Sơn Kiếm Pháp', 'gi'), 'hai\ mươi\ động\ tác\ Công\ pháp\ Phá\ Sơn', 'hai mươi thức Đoạn Sơn Kiếm Pháp', 'gi'), 'Thế\ giới\ sử\ dụng\ Cương\ Khí\ Nén\ Cầu', 'Cảnh giới dùng Cương Khí Nén Cầu', 'gi'), 'kết\ quả\ của\ việc\ vượt\ qua\ võ\ công', 'kết quả của việc siêu việt võ đạo', 'gi'), 'Ký\ Ức\ Tu\ Tiên\ và\ Hết\ Sức\ Võ\ Thuật', 'Việt Tu Cùng Võ Lục', 'gi'), 'Ký\ Ức\ Tu\ Tiên\ và\ Hết\ Môn\ Võ\ Thuật', 'Việt Tu Cùng Võ Lục', 'gi'), 'Bước\ thứ\ tám,\ Tiếng\ Gào\ Thanh\ Sơn', 'Thức thứ tám: Sơn Khiếu', 'gi'), 'Ký\ Ức\ Tu\ Tiên\ và\ Hết\ Sức\ Võ\ Công', 'Việt Tu Cùng Võ Lục', 'gi'), 'Ký\ ức\ tu\ tiên\ và\ hết\ sức\ võ\ công', 'Việt Tu Cùng Võ Lục', 'gi'), 'Ký\ Ức\ Tu\ Tiên\ và\ Hết\ Hồn\ Võ\ Pháp', 'Việt Tu Cùng Võ Lục', 'gi'), 'Phương\ Pháp\ Kiếm\ Mạch\ Cắt\ Mở\ Núi', 'Đoạn Sơn Kiếm Pháp', 'gi'), 'Phá\ Mạch,\ Bước\ Thứ\ Tư,\ Gió\ Núi\.', 'Đoạn Mạch Đao Pháp, Thức thứ tư: Sơn Phong.', 'gi'), 'vươn\ lên\ đến\ thế\ giới\ tiếp\ theo', 'vươn lên đến cảnh giới tiếp theo', 'gi'), 'Phương\ Pháp\ Dao\ Mổ\ Núi\ Nhập\ Sơn', 'Đoạn Sơn Kiếm Pháp, Nhập Sơn', 'gi'), 'Núi\ vọng\ âm,\ Thung\ lũng\ đáp\ lại', 'Sơn Minh Cốc Ứng', 'gi'), 'Phá\ Mạch,\ Bước\ Thứ\ Tư,\ Gió\ Núi', 'Đoạn Mạch Đao Pháp, Thức thứ tư: Sơn Phong', 'gi'), 'gia\ tộc\ thiên\ sứ\ của\ các\ tu\ sĩ', 'tiên tộc của các tu sĩ', 'gi'), 'Lưỡi\ Dao\ Đoạn\ Mạch,\ Long\ Khâu', 'Đoạn Mạch Đao Pháp, Long Khâu', 'gi'), 'thế\ giới\ Ngũ\ Khí\ Triều\ Nguyên', 'cảnh giới Ngũ Khí Hướng Nguyên', 'gi'), 'thế\ giới\ Ngũ\ Khí\ Hướng\ Nguyên', 'cảnh giới Ngũ Khí Hướng Nguyên', 'gi'), 'Mười\ Hai\ Ánh\ Sáng\ Nổi\ Lên\ Núi', 'Thập Nhị Quang Nhật Xuất Phong', 'gi'), 'Núi\ vang,\ thung\ lũng\ đáp\ lại', 'Sơn Minh Cốc Ứng', 'gi'), 'Đoạn\ Mạch\ Đao\ Pháp\.\ Gió\ Núi\.', 'Đoạn Mạch Đao Pháp. Sơn Phong.', 'gi'), 'thoát\ khỏi\ mệnh\ số\ trời\ định', 'thoát khỏi thiên mệnh', 'gi'), 'thế\ giới\ Ngũ\ Năng\ Hợp\ Nguyên', 'cảnh giới Ngũ Khí Hướng Nguyên', 'gi'), 'người\ thiên\ hạ\ đệ\ nhất\ nhân', 'thiên hạ đệ nhất nhân', 'gi'), 'bước\ vào\ thế\ giới\ tiếp\ theo', 'bước vào cảnh giới tiếp theo', 'gi'), 'Lưỡi\ Dao\ Cắt\ Mạch,\ Gió\ Núi', 'Đoạn Mạch Đao Pháp, Sơn Phong', 'gi'), 'dẫn\ đến\ thế\ giới\ tiếp\ theo', 'dẫn đến cảnh giới tiếp theo', 'gi'), 'thoát\ khỏi\ vị\ trí\ hàng\ đầu', 'thoát khỏi bậc nhất lưu', 'gi'), 'Thứ\ mười\ tám\ Hưởng\ Cốc\ Vù!', 'Thức thứ mười tám: Hưởng Cốc!', 'gi'), 'Chín\ Ánh\ Sáng\ Nổi\ Trên\ Núi', 'Thập Nhị Quang Nhật Xuất Phong', 'gi'), 'Chín\ Ánh\ Sáng\ Nổi\ Lên\ Núi', 'Thập Nhị Quang Nhật Xuất Phong', 'gi'), 'Mười\ Hai\ Ánh\ Sáng\ Mọc\ Núi', 'Thập Nhị Quang Nhật Xuất Phong', 'gi'), 'động\ thứ\ chín,\ Phong\ Cảnh', 'Thức thứ chín: Sơn Thủy Họa', 'gi'), 'Phương\ Pháp\ Khí\ Mạch\ Rồng', 'Long Mạch Khí Công', 'gi'), 'Hình\ Thành\ Hồn\ Cốt\ Tu\ Sĩ', 'tu sĩ Kim Đan', 'gi'), 'tu\ sĩ\ Giai\ Đoạn\ Tinh\ Khí', 'tu sĩ Luyện Khí', 'gi'), 'tu\ sĩ\ luyện\ hóa\ tinh\ khí', 'tu sĩ Luyện Khí', 'gi'), 'thế\ giới\ Tam\ Hoa\ Tụ\ Đỉnh', 'cảnh giới Tam Hoa Tụ Đỉnh', 'gi'), 'thế\ giới\ Tam\ Hoa\ Tụ\ đỉnh', 'cảnh giới Tam Hoa Tụ Đỉnh', 'gi'), 'thế\ giới\ Tam\ Hoa\ tụ\ hội', 'cảnh giới Tam Hoa Tụ Đỉnh', 'gi'), 'Công\ Pháp\ Khí\ Mạch\ Rồng', 'Long Mạch Khí Công', 'gi'), 'đẳng\ cấp\ nhất\ cấp\ thấp', 'nhất phẩm hạ', 'gi'), 'Công\ Pháp\ Dao\ Mạch\ Hủy', 'Đoạn Mạch Đao Pháp', 'gi'), 'Biến\ Hóa\ Núi\ Rừng\ Bùng', 'Sơn Thủy Họa', 'gi'), 'Vui\ Sướng\ Cùng\ Núi\ Non', 'Sơn Nhạc Chi Hỷ', 'gi'), 'tu\ sĩ\ luyện\ khôi\ hình', 'tu sĩ Kim Đan', 'gi'), 'lấy\ dụng\ cụ\ anh\ ta\ tế', 'lấy dụng cụ y tế', 'gi'), 'đạo\ sĩ\ luyện\ hình\ cốt', 'đạo sĩ Kim Đan', 'gi'), 'thế\ giới\ của\ đỉnh\ cao', 'cảnh giới đỉnh cao', 'gi'), 'Thức\ thứ\ sáu\.\ Sơn\ Hổ\.', 'Thức thứ sáu: Kỳ Thạch.', 'gi'), 'năng\ lượng\ tinh\ thần', 'tinh thần lực', 'gi'), 'Phương\ Pháp\ Dao\ Mạch', 'Đoạn Mạch Đao Pháp', 'gi'), 'đỉnh\ cao\ và\ hàng\ đầu', 'đỉnh phong và nhất lưu', 'gi'), 'hàng\ đầu\ và\ đỉnh\ cao', 'nhất lưu và đỉnh phong', 'gi'), 'tinh\ khí\ 1,\ 2,\ 3\ sao', 'Luyện Khí 1, 2, 3 sao', 'gi'), 'Thung\ Lũng\ Vang\ Dội!', 'Hưởng Cốc!', 'gi'), 'Thức\ thứ\ sáu\.\ Sơn\ Hổ', 'Thức thứ sáu: Kỳ Thạch', 'gi'), 'mạnh\ nhất\ dưới\ trời', 'thiên hạ đệ nhất nhân', 'gi'), 'đạo\ nhân\ luyện\ hạch', 'tu sĩ Kim Đan', 'gi'), 'nhiều\ kiếp\ đầu\ thai', 'nhiều lần hồi quy', 'gi'), 'Vang\ Sơn,\ Đáp\ Thung', 'Sơn Minh Cốc Ứng', 'gi'), 'Thuật\ Kiếm\ Phá\ Mạch', 'Đoạn Mạch Đao Pháp', 'gi'), 'Đòn\ đâm\ của\ Gió\ Núi', 'Đòn đâm của Sơn Phong', 'gi'), 'Tinh\ Khí\ Tinh\ luyện', 'Luyện Khí', 'gi'), 'Thung\ Lũng\ Vang\ Dội', 'Hưởng Cốc', 'gi'), 'Tiếng\ Gào\ Thanh\ Sơn', 'Sơn Khiếu', 'gi'), 'Văn\ cảnh\ xung\ quanh', 'Địa thế xung quanh', 'gi'), 'văn\ cảnh\ xung\ quanh', 'địa thế xung quanh', 'gi'), 'Thung\ lũng\ hẻo\ lánh', 'U Cốc', 'gi'), 'Thung\ Lũng\ Hẻo\ Lánh', 'U Cốc', 'gi'), 'Vương\ Quốc\ Ngũ\ Năng', 'cảnh giới Ngũ Khí Hướng Nguyên', 'gi'), 'Đoạn\ Sơn\ Ma\ Đao\ Lối', 'Đoạn Sơn Kiếm Pháp', 'gi'), 'đẳng\ cấp\ nhất\ phẩm', 'nhất phẩm', 'gi'), 'Công\ Pháp\ Dao\ Mạch', 'Đoạn Mạch Đao Pháp', 'gi'), 'Phá\ Mạch\ Kiếm\ Pháp', 'Đoạn Mạch Đao Pháp', 'gi'), 'Chín\ Núi,\ Tám\ Biển', 'Cửu Sơn Bát Hải', 'gi'), 'thế\ giới\ tiếp\ theo', 'cảnh giới tiếp theo', 'gi'), 'đạt\ được\ chất\ thần', 'đạt được linh tính', 'gi'), 'Giai\ Đoạn\ Tinh\ Khí', 'cảnh giới Luyện Khí', 'gi'), 'giai\ đoạn\ Tinh\ Khí', 'cảnh giới Luyện Khí', 'gi'), 'công\ pháp\ Tinh\ Khí', 'công pháp Luyện Khí', 'gi'), 'Cắt\ Mạch,\ Núi\ Rồng', 'Đoạn Mạch, Long Khâu', 'gi'), 'Biến\ Hóa\ Núi\ Thung', 'Sơn Thủy Họa', 'gi'), 'Khí\ Pháp\ Mạch\ Rồng', 'Long Mạch Khí Công', 'gi'), 'Lưỡi\ Dao\ Đoạn\ Mạch', 'Đoạn Mạch Đao Pháp', 'gi'), 'Võ\ thuật\ Sơn\ Vương', 'Sơn Quân Võ', 'gi'), 'mỉm\ cười\ đắng\ đót', 'mỉm cười đắng', 'gi'), 'ý\ thức\ không\ gian', 'thần thức không gian', 'gi'), 'Chín\ Núi\ Tám\ Biển', 'Cửu Sơn Bát Hải', 'gi'), 'Bước\ Qua\ Núi\ Thật', 'Việt Nhạc Bộ', 'gi'), 'mệnh\ số\ trời\ định', 'thiên mệnh', 'gi'), 'giai\ đoạn\ Cốt\ Khí', 'cảnh giới Kim Đan', 'gi'), 'thế\ giới\ Ngũ\ Năng', 'cảnh giới Ngũ Khí Hướng Nguyên', 'gi'), 'Biến\ Hóa\ Núi\ Rừng', 'Sơn Thủy Họa', 'gi'), 'Động\ Tác\ Đầu\ Tiên', 'Thức thứ nhất', 'gi'), 'Động\ tác\ đầu\ tiên', 'Thức thứ nhất', 'gi'), 'Công\ pháp\ Phá\ Sơn', 'Đoạn Sơn Kiếm Pháp', 'gi'), 'Công\ Pháp\ Phá\ Sơn', 'Đoạn Sơn Kiếm Pháp', 'gi'), 'Tâm\ Thiên\ Khí\ Sơn', 'Khí Sơn Tâm Thiên', 'gi'), 'Tứ\ Thức,\ Lưu\ Lăng', 'Thức thứ tư: Lưu Lăng', 'gi'), 'Tứ\ Thức,\ Dòng\ Núi', 'Thức thứ tư: Lưu Lăng', 'gi'), 'Lưỡi\ Dao\ Cắt\ Mạch', 'Đoạn Mạch Đao Pháp', 'gi'), 'Thế\ Giới\ Tối\ Cao', 'Cực Cảnh', 'gi'), 'thế\ giới\ tối\ cao', 'Cực Cảnh', 'gi'), 'nụ\ cười\ đắng\ đót', 'nụ cười đắng', 'gi'), 'vượt\ qua\ võ\ công', 'siêu việt võ đạo', 'gi'), 'Hết\ Sức\ Võ\ Thuật', 'Cùng Võ', 'gi'), 'Hết\ Môn\ Võ\ Thuật', 'Cùng Võ', 'gi'), 'quái\ vật\ cực\ hạn', 'Cực Hạn Quái', 'gi'), 'Quái\ vật\ cực\ hạn', 'Cực Hạn Quái', 'gi'), 'gia\ tộc\ thiên\ sứ', 'tiên tộc', 'gi'), 'Tranh\ Phong\ Cảnh', 'Sơn Thủy Họa', 'gi'), 'Bát\ Thức,\ Hư\ Cốc', 'Thức thứ tám: U Cốc', 'gi'), 'Dãy\ Núi\ Thoát\ Lũ', 'Lưu Lăng', 'gi'), 'Hình\ Thành\ Hạch', 'Kim Đan', 'gi'), 'Hạch\ Hành\ Tu\ Sĩ', 'tu sĩ Kim Đan', 'gi'), 'năng\ lượng\ kiếm', 'kiếm khí', 'gi'), 'năng\ lượng\ linh', 'linh khí', 'gi'), 'võ\ giả\ hàng\ đầu', 'võ giả nhất lưu', 'gi'), 'môn\ võ\ thân\ thể', 'môn võ luyện thể', 'gi'), 'luyện\ khôi\ hình', 'Kim Đan', 'gi'), 'tu\ sĩ\ Khí\ Xưởng', 'tu sĩ Trúc Cơ', 'gi'), 'đạo\ sĩ\ Tinh\ Khí', 'đạo sĩ Luyện Khí', 'gi'), 'gọi\ là\ Tinh\ Khí', 'gọi là Luyện Khí', 'gi'), 'Hết\ Sức\ Võ\ Công', 'Cùng Võ', 'gi'), 'Hết\ Hồn\ Võ\ Pháp', 'Cùng Võ', 'gi'), 'Thăng\ Tĩnh\ Mạch', 'Đăng Mạch', 'gi'), 'Dãy\ Núi\ Lững\ Lờ', 'Lưu Lăng', 'gi'), 'Pinnacle\ Realm', 'Cực Cảnh', 'gi'), 'Thiên\ Chiến\ Sĩ', 'Thiên Võ Giả', 'gi'), 'tu\ sĩ\ cấp\ thấp', 'tu sĩ tầng thấp', 'gi'), 'với\ "Gió\ Núi\."', 'với "Sơn Phong."', 'gi'), 'Thuật\ Đoạn\ Sơn', 'Đoạn Sơn Kiếm Pháp', 'gi'), 'võ\ sĩ\ hàng\ đầu', 'võ sĩ nhất lưu', 'gi'), 'chất\ thần\ linh', 'linh tính', 'gi'), 'luyện\ hình\ cốt', 'Kim Đan', 'gi'), 'tu\ sĩ\ Cốt\ Hành', 'tu sĩ Kim Đan', 'gi'), 'tinh\ khí\ 4\ sao', 'Luyện Khí 4 sao', 'gi'), 'chữ\ ''tinh\ khí''', 'chữ ''Luyện Khí''', 'gi'), 'kiếm\ Gang\ Tiếu', 'Kiếm Cương', 'gi'), 'Kiếm\ Gang\ Tiếu', 'Kiếm Cương', 'gi'), 'Tranh\ Sơn\ Thủy', 'Sơn Thủy Họa', 'gi'), 'đẳng\ cấp\ nhất', 'nhất phẩm', 'gi'), 'kiếp\ đầu\ thai', 'lần hồi quy', 'gi'), 'Võ\ Lâm\ Yanguo', 'Võ Lâm nước Yan', 'gi'), 'Thuật\ Phá\ Sơn', 'Đoạn Sơn Kiếm Pháp', 'gi'), 'Bước\ Qua\ Đỉnh', 'Việt Nhạc Bộ', 'gi'), 'Bước\ Núi\ Thần', 'Việt Nhạc Bộ', 'gi'), 'tu\ sĩ\ hóa\ cốt', 'tu sĩ Kim Đan', 'gi'), 'Gang\ linh\ khí', 'Cương Khí', 'gi'), 'Gang\ Linh\ Khí', 'Cương Khí', 'gi'), 'Ký\ Ức\ Tu\ Tiên', 'Việt Tu Cùng Võ Lục', 'gi'), 'Hưởng\ Cốc\ Vù!', 'Hưởng Cốc!', 'gi'), 'Vui\ Sướng\ Núi', 'Sơn Nhạc Chi Hỷ', 'gi'), 'Núi\ Mênh\ Mông', 'Trùng Sơn', 'gi'), 'Bước\ Mạo\ Núi', 'Việt Nhạc Bộ', 'gi'), 'bước\ mạo\ núi', 'Việt Nhạc Bộ', 'gi'), 'Tinh\ Khí\ cấp', 'Luyện Khí Tầng', 'gi'), 'của\ Tinh\ Khí', 'của Luyện Khí', 'gi'), 'Hưởng\ Cốc\ Vù', 'Hưởng Cốc', 'gi'), 'Động\ Tác\ Thứ', 'Thức thứ', 'gi'), 'Động\ tác\ thứ', 'Thức thứ', 'gi'), 'Bước\ Qua\ Núi', 'Việt Nhạc', 'gi'), 'võ\ thân\ thể', 'võ luyện thể', 'gi'), 'là\ Tinh\ Khí', 'là Luyện Khí', 'gi'), 'Núi\ vọng\ âm', 'Sơn Minh Cốc Ứng', 'gi'), 'Thiên\ Hồ\ Sư', 'Thiên Hồ', 'gi'), 'luyện\ hạch', 'Kim Đan', 'gi'), 'Phong\ Cảnh', 'Sơn Thủy Họa', 'gi'), 'khôi\ hình', 'Kim Đan', 'gi'), 'chất\ thần', 'linh tính', 'gi'), 'Khí\ Xưởng', 'Trúc Cơ', 'gi'), 'Tinh\ Khí\.', 'Luyện Khí.', 'gi'), 'Tinh\ Khí!', 'Luyện Khí!', 'gi'), 'Gang\ Tiếu', 'Kiếm Cương', 'gi'), 'đắng\ đót', 'đắng', 'gi'), 'Cốt\ Hành', 'Kim Đan', 'gi'), 'Gang\ Khí', 'Cương Khí', 'gi'), 'Núi\ Rồng', 'Long Khâu', 'gi'), 'Hưởng\ Cố', 'Hưởng Cốc', 'gi'), 'Động\ thứ', 'Thức thứ', 'gi'), 'Bước\ Thứ', 'Thức thứ', 'gi'), 'Dòng\ Núi', 'Lưu Lăng', 'gi'), 'Bạch\ Đại', 'Thái Bạch', 'gi'), 'hóa\ cốt', 'Kim Đan', 'gi'), 'Cốt\ Khí', 'Kim Đan', 'gi'), 'Sâu\ Núi', 'Thâm Sơn', 'gi'), 'Hư\ Cốc', 'U Cốc', 'gi'),
      quality_status = 'pending_audit',
      is_audio_generated = FALSE,
      audio_path = NULL,
      audio_generated_at = NULL,
      updated_at = now()
  WHERE story_id = '1a1af87a-e85e-476f-87b7-1aeac2dadb1d'::uuid
    AND is_polished = TRUE
    AND polished_text_content IS NOT NULL
    AND chapter_number BETWEEN 1 AND 80
    AND (
    polished_text_content ~* 'việc\ vượt\ qua\ võ\ công\ mà\ tôi\ theo\ đuổi\ suốt\ đời\ trong\ thế\ Võ\ Lâm' OR
    polished_text_content ~* 'Kỹ\ Thuật\ Tu\ Luyện\ Vượt\ Trội\ và\ Tiêu\ Hết\ Võ\ Thuật' OR
    polished_text_content ~* 'Công\ pháp\ Nhìn\ Thấu\ Tu\ Chân\ và\ vượt\ qua\ võ\ thuật' OR
    polished_text_content ~* 'Thứ\ mười\ bảy\ Biến\ Hóa\ Núi\ Rừng\ Bùng,\ Đùng\ Đùng!' OR
    polished_text_content ~* 'Kinh\ Văn\ Nhìn\ Thấu\ Tu\ Chân\ và\ Vượt\ Qua\ Võ\ Thuật' OR
    polished_text_content ~* 'Thuật\ Phá\ Sơn\.\ Động\ 19\.\ Vang\ Sơn,\ Đáp\ Thung\.' OR
    polished_text_content ~* 'Kỷ\ Lục\ Nhìn\ Thấy\ Tu\ Đạo\ và\ Vượt\ Qua\ Võ\ Thuật' OR
    polished_text_content ~* 'Thuật\ Đoạn\ Sơn\.\ Động\ 20\.\ Chín\ Núi\ Tám\ Biển\.' OR
    polished_text_content ~* 'Thuật\ Đoạn\ Sơn\.\ Động\ 20\.\ Chín\ Núi\ Tám\ Biển' OR
    polished_text_content ~* 'Văn\ Bước\ Qua\ Tu\ Chân\ và\ Hết\ Hồn\ Võ\ Thuật' OR
    polished_text_content ~* 'Phương\ Pháp\ Dao\ Mạch,\ Động\ 9,\ Núi\ Rồng\.' OR
    polished_text_content ~* 'Phương\ Pháp\ Dao\ Mạch,\ Động\ 9,\ Núi\ Rồng' OR
    polished_text_content ~* 'thế\ giới\ vượt\ qua\ Ngũ\ Khí\ Hướng\ Nguyên' OR
    polished_text_content ~* 'Thứ\ mười\ hai\ Chín\ Ánh\ Sáng\ Nổi\ Lên\ Núi' OR
    polished_text_content ~* 'Nhìn\ Thấu\ Tu\ Chân\ và\ vượt\ qua\ võ\ thuật' OR
    polished_text_content ~* 'Phương\ Pháp\ Dao\ Mổ\ Xuyên\ Mạch\ Gió\ Núi' OR
    polished_text_content ~* '''Ký\ Ức\ Tu\ Tiên''\ và\ ''Hết\ Sức\ Võ\ Công''' OR
    polished_text_content ~* 'hai\ mươi\ động\ tác\ Đoạn\ Sơn\ Kiếm\ Pháp' OR
    polished_text_content ~* 'hai\ mươi\ động\ tác\ Công\ pháp\ Phá\ Sơn' OR
    polished_text_content ~* 'Thế\ giới\ sử\ dụng\ Cương\ Khí\ Nén\ Cầu' OR
    polished_text_content ~* 'kết\ quả\ của\ việc\ vượt\ qua\ võ\ công' OR
    polished_text_content ~* 'Ký\ Ức\ Tu\ Tiên\ và\ Hết\ Sức\ Võ\ Thuật' OR
    polished_text_content ~* 'Ký\ Ức\ Tu\ Tiên\ và\ Hết\ Môn\ Võ\ Thuật' OR
    polished_text_content ~* 'Bước\ thứ\ tám,\ Tiếng\ Gào\ Thanh\ Sơn' OR
    polished_text_content ~* 'Ký\ Ức\ Tu\ Tiên\ và\ Hết\ Sức\ Võ\ Công' OR
    polished_text_content ~* 'Ký\ ức\ tu\ tiên\ và\ hết\ sức\ võ\ công' OR
    polished_text_content ~* 'Ký\ Ức\ Tu\ Tiên\ và\ Hết\ Hồn\ Võ\ Pháp' OR
    polished_text_content ~* 'Phương\ Pháp\ Kiếm\ Mạch\ Cắt\ Mở\ Núi' OR
    polished_text_content ~* 'Phá\ Mạch,\ Bước\ Thứ\ Tư,\ Gió\ Núi\.' OR
    polished_text_content ~* 'vươn\ lên\ đến\ thế\ giới\ tiếp\ theo' OR
    polished_text_content ~* 'Phương\ Pháp\ Dao\ Mổ\ Núi\ Nhập\ Sơn' OR
    polished_text_content ~* 'Núi\ vọng\ âm,\ Thung\ lũng\ đáp\ lại' OR
    polished_text_content ~* 'Phá\ Mạch,\ Bước\ Thứ\ Tư,\ Gió\ Núi' OR
    polished_text_content ~* 'gia\ tộc\ thiên\ sứ\ của\ các\ tu\ sĩ' OR
    polished_text_content ~* 'Lưỡi\ Dao\ Đoạn\ Mạch,\ Long\ Khâu' OR
    polished_text_content ~* 'thế\ giới\ Ngũ\ Khí\ Triều\ Nguyên' OR
    polished_text_content ~* 'thế\ giới\ Ngũ\ Khí\ Hướng\ Nguyên' OR
    polished_text_content ~* 'Mười\ Hai\ Ánh\ Sáng\ Nổi\ Lên\ Núi' OR
    polished_text_content ~* 'Núi\ vang,\ thung\ lũng\ đáp\ lại' OR
    polished_text_content ~* 'Đoạn\ Mạch\ Đao\ Pháp\.\ Gió\ Núi\.' OR
    polished_text_content ~* 'thoát\ khỏi\ mệnh\ số\ trời\ định' OR
    polished_text_content ~* 'thế\ giới\ Ngũ\ Năng\ Hợp\ Nguyên' OR
    polished_text_content ~* 'người\ thiên\ hạ\ đệ\ nhất\ nhân' OR
    polished_text_content ~* 'bước\ vào\ thế\ giới\ tiếp\ theo' OR
    polished_text_content ~* 'Lưỡi\ Dao\ Cắt\ Mạch,\ Gió\ Núi' OR
    polished_text_content ~* 'dẫn\ đến\ thế\ giới\ tiếp\ theo' OR
    polished_text_content ~* 'thoát\ khỏi\ vị\ trí\ hàng\ đầu' OR
    polished_text_content ~* 'Thứ\ mười\ tám\ Hưởng\ Cốc\ Vù!' OR
    polished_text_content ~* 'Chín\ Ánh\ Sáng\ Nổi\ Trên\ Núi' OR
    polished_text_content ~* 'Chín\ Ánh\ Sáng\ Nổi\ Lên\ Núi' OR
    polished_text_content ~* 'Mười\ Hai\ Ánh\ Sáng\ Mọc\ Núi' OR
    polished_text_content ~* 'động\ thứ\ chín,\ Phong\ Cảnh' OR
    polished_text_content ~* 'Phương\ Pháp\ Khí\ Mạch\ Rồng' OR
    polished_text_content ~* 'Hình\ Thành\ Hồn\ Cốt\ Tu\ Sĩ' OR
    polished_text_content ~* 'tu\ sĩ\ Giai\ Đoạn\ Tinh\ Khí' OR
    polished_text_content ~* 'tu\ sĩ\ luyện\ hóa\ tinh\ khí' OR
    polished_text_content ~* 'thế\ giới\ Tam\ Hoa\ Tụ\ Đỉnh' OR
    polished_text_content ~* 'thế\ giới\ Tam\ Hoa\ Tụ\ đỉnh' OR
    polished_text_content ~* 'thế\ giới\ Tam\ Hoa\ tụ\ hội' OR
    polished_text_content ~* 'Công\ Pháp\ Khí\ Mạch\ Rồng' OR
    polished_text_content ~* 'đẳng\ cấp\ nhất\ cấp\ thấp' OR
    polished_text_content ~* 'Công\ Pháp\ Dao\ Mạch\ Hủy' OR
    polished_text_content ~* 'Biến\ Hóa\ Núi\ Rừng\ Bùng' OR
    polished_text_content ~* 'Vui\ Sướng\ Cùng\ Núi\ Non' OR
    polished_text_content ~* 'tu\ sĩ\ luyện\ khôi\ hình' OR
    polished_text_content ~* 'lấy\ dụng\ cụ\ anh\ ta\ tế' OR
    polished_text_content ~* 'đạo\ sĩ\ luyện\ hình\ cốt' OR
    polished_text_content ~* 'thế\ giới\ của\ đỉnh\ cao' OR
    polished_text_content ~* 'Thức\ thứ\ sáu\.\ Sơn\ Hổ\.' OR
    polished_text_content ~* 'năng\ lượng\ tinh\ thần' OR
    polished_text_content ~* 'Phương\ Pháp\ Dao\ Mạch' OR
    polished_text_content ~* 'đỉnh\ cao\ và\ hàng\ đầu' OR
    polished_text_content ~* 'hàng\ đầu\ và\ đỉnh\ cao' OR
    polished_text_content ~* 'tinh\ khí\ 1,\ 2,\ 3\ sao' OR
    polished_text_content ~* 'Thung\ Lũng\ Vang\ Dội!' OR
    polished_text_content ~* 'Thức\ thứ\ sáu\.\ Sơn\ Hổ' OR
    polished_text_content ~* 'mạnh\ nhất\ dưới\ trời' OR
    polished_text_content ~* 'đạo\ nhân\ luyện\ hạch' OR
    polished_text_content ~* 'nhiều\ kiếp\ đầu\ thai' OR
    polished_text_content ~* 'Vang\ Sơn,\ Đáp\ Thung' OR
    polished_text_content ~* 'Thuật\ Kiếm\ Phá\ Mạch' OR
    polished_text_content ~* 'Đòn\ đâm\ của\ Gió\ Núi' OR
    polished_text_content ~* 'Tinh\ Khí\ Tinh\ luyện' OR
    polished_text_content ~* 'Thung\ Lũng\ Vang\ Dội' OR
    polished_text_content ~* 'Tiếng\ Gào\ Thanh\ Sơn' OR
    polished_text_content ~* 'Văn\ cảnh\ xung\ quanh' OR
    polished_text_content ~* 'văn\ cảnh\ xung\ quanh' OR
    polished_text_content ~* 'Thung\ lũng\ hẻo\ lánh' OR
    polished_text_content ~* 'Thung\ Lũng\ Hẻo\ Lánh' OR
    polished_text_content ~* 'Vương\ Quốc\ Ngũ\ Năng' OR
    polished_text_content ~* 'Đoạn\ Sơn\ Ma\ Đao\ Lối' OR
    polished_text_content ~* 'đẳng\ cấp\ nhất\ phẩm' OR
    polished_text_content ~* 'Công\ Pháp\ Dao\ Mạch' OR
    polished_text_content ~* 'Phá\ Mạch\ Kiếm\ Pháp' OR
    polished_text_content ~* 'Chín\ Núi,\ Tám\ Biển' OR
    polished_text_content ~* 'thế\ giới\ tiếp\ theo' OR
    polished_text_content ~* 'đạt\ được\ chất\ thần' OR
    polished_text_content ~* 'Giai\ Đoạn\ Tinh\ Khí' OR
    polished_text_content ~* 'giai\ đoạn\ Tinh\ Khí' OR
    polished_text_content ~* 'công\ pháp\ Tinh\ Khí' OR
    polished_text_content ~* 'Cắt\ Mạch,\ Núi\ Rồng' OR
    polished_text_content ~* 'Biến\ Hóa\ Núi\ Thung' OR
    polished_text_content ~* 'Khí\ Pháp\ Mạch\ Rồng' OR
    polished_text_content ~* 'Lưỡi\ Dao\ Đoạn\ Mạch' OR
    polished_text_content ~* 'Võ\ thuật\ Sơn\ Vương' OR
    polished_text_content ~* 'mỉm\ cười\ đắng\ đót' OR
    polished_text_content ~* 'ý\ thức\ không\ gian' OR
    polished_text_content ~* 'Chín\ Núi\ Tám\ Biển' OR
    polished_text_content ~* 'Bước\ Qua\ Núi\ Thật' OR
    polished_text_content ~* 'mệnh\ số\ trời\ định' OR
    polished_text_content ~* 'giai\ đoạn\ Cốt\ Khí' OR
    polished_text_content ~* 'thế\ giới\ Ngũ\ Năng' OR
    polished_text_content ~* 'Biến\ Hóa\ Núi\ Rừng' OR
    polished_text_content ~* 'Động\ Tác\ Đầu\ Tiên' OR
    polished_text_content ~* 'Động\ tác\ đầu\ tiên' OR
    polished_text_content ~* 'Công\ pháp\ Phá\ Sơn' OR
    polished_text_content ~* 'Công\ Pháp\ Phá\ Sơn' OR
    polished_text_content ~* 'Tâm\ Thiên\ Khí\ Sơn' OR
    polished_text_content ~* 'Tứ\ Thức,\ Lưu\ Lăng' OR
    polished_text_content ~* 'Tứ\ Thức,\ Dòng\ Núi' OR
    polished_text_content ~* 'Lưỡi\ Dao\ Cắt\ Mạch' OR
    polished_text_content ~* 'Thế\ Giới\ Tối\ Cao' OR
    polished_text_content ~* 'thế\ giới\ tối\ cao' OR
    polished_text_content ~* 'nụ\ cười\ đắng\ đót' OR
    polished_text_content ~* 'vượt\ qua\ võ\ công' OR
    polished_text_content ~* 'Hết\ Sức\ Võ\ Thuật' OR
    polished_text_content ~* 'Hết\ Môn\ Võ\ Thuật' OR
    polished_text_content ~* 'quái\ vật\ cực\ hạn' OR
    polished_text_content ~* 'Quái\ vật\ cực\ hạn' OR
    polished_text_content ~* 'gia\ tộc\ thiên\ sứ' OR
    polished_text_content ~* 'Tranh\ Phong\ Cảnh' OR
    polished_text_content ~* 'Bát\ Thức,\ Hư\ Cốc' OR
    polished_text_content ~* 'Dãy\ Núi\ Thoát\ Lũ' OR
    polished_text_content ~* 'Hình\ Thành\ Hạch' OR
    polished_text_content ~* 'Hạch\ Hành\ Tu\ Sĩ' OR
    polished_text_content ~* 'năng\ lượng\ kiếm' OR
    polished_text_content ~* 'năng\ lượng\ linh' OR
    polished_text_content ~* 'võ\ giả\ hàng\ đầu' OR
    polished_text_content ~* 'môn\ võ\ thân\ thể' OR
    polished_text_content ~* 'luyện\ khôi\ hình' OR
    polished_text_content ~* 'tu\ sĩ\ Khí\ Xưởng' OR
    polished_text_content ~* 'đạo\ sĩ\ Tinh\ Khí' OR
    polished_text_content ~* 'gọi\ là\ Tinh\ Khí' OR
    polished_text_content ~* 'Hết\ Sức\ Võ\ Công' OR
    polished_text_content ~* 'Hết\ Hồn\ Võ\ Pháp' OR
    polished_text_content ~* 'Thăng\ Tĩnh\ Mạch' OR
    polished_text_content ~* 'Dãy\ Núi\ Lững\ Lờ' OR
    polished_text_content ~* 'Pinnacle\ Realm' OR
    polished_text_content ~* 'Thiên\ Chiến\ Sĩ' OR
    polished_text_content ~* 'tu\ sĩ\ cấp\ thấp' OR
    polished_text_content ~* 'với\ "Gió\ Núi\."' OR
    polished_text_content ~* 'Thuật\ Đoạn\ Sơn' OR
    polished_text_content ~* 'võ\ sĩ\ hàng\ đầu' OR
    polished_text_content ~* 'chất\ thần\ linh' OR
    polished_text_content ~* 'luyện\ hình\ cốt' OR
    polished_text_content ~* 'tu\ sĩ\ Cốt\ Hành' OR
    polished_text_content ~* 'tinh\ khí\ 4\ sao' OR
    polished_text_content ~* 'chữ\ ''tinh\ khí''' OR
    polished_text_content ~* 'kiếm\ Gang\ Tiếu' OR
    polished_text_content ~* 'Kiếm\ Gang\ Tiếu' OR
    polished_text_content ~* 'Tranh\ Sơn\ Thủy' OR
    polished_text_content ~* 'đẳng\ cấp\ nhất' OR
    polished_text_content ~* 'kiếp\ đầu\ thai' OR
    polished_text_content ~* 'Võ\ Lâm\ Yanguo' OR
    polished_text_content ~* 'Thuật\ Phá\ Sơn' OR
    polished_text_content ~* 'Bước\ Qua\ Đỉnh' OR
    polished_text_content ~* 'Bước\ Núi\ Thần' OR
    polished_text_content ~* 'tu\ sĩ\ hóa\ cốt' OR
    polished_text_content ~* 'Gang\ linh\ khí' OR
    polished_text_content ~* 'Gang\ Linh\ Khí' OR
    polished_text_content ~* 'Ký\ Ức\ Tu\ Tiên' OR
    polished_text_content ~* 'Hưởng\ Cốc\ Vù!' OR
    polished_text_content ~* 'Vui\ Sướng\ Núi' OR
    polished_text_content ~* 'Núi\ Mênh\ Mông' OR
    polished_text_content ~* 'Bước\ Mạo\ Núi' OR
    polished_text_content ~* 'bước\ mạo\ núi' OR
    polished_text_content ~* 'Tinh\ Khí\ cấp' OR
    polished_text_content ~* 'của\ Tinh\ Khí' OR
    polished_text_content ~* 'Hưởng\ Cốc\ Vù' OR
    polished_text_content ~* 'Động\ Tác\ Thứ' OR
    polished_text_content ~* 'Động\ tác\ thứ' OR
    polished_text_content ~* 'Bước\ Qua\ Núi' OR
    polished_text_content ~* 'võ\ thân\ thể' OR
    polished_text_content ~* 'là\ Tinh\ Khí' OR
    polished_text_content ~* 'Núi\ vọng\ âm' OR
    polished_text_content ~* 'Thiên\ Hồ\ Sư' OR
    polished_text_content ~* 'luyện\ hạch' OR
    polished_text_content ~* 'Phong\ Cảnh' OR
    polished_text_content ~* 'khôi\ hình' OR
    polished_text_content ~* 'chất\ thần' OR
    polished_text_content ~* 'Khí\ Xưởng' OR
    polished_text_content ~* 'Tinh\ Khí\.' OR
    polished_text_content ~* 'Tinh\ Khí!' OR
    polished_text_content ~* 'Gang\ Tiếu' OR
    polished_text_content ~* 'đắng\ đót' OR
    polished_text_content ~* 'Cốt\ Hành' OR
    polished_text_content ~* 'Gang\ Khí' OR
    polished_text_content ~* 'Núi\ Rồng' OR
    polished_text_content ~* 'Hưởng\ Cố' OR
    polished_text_content ~* 'Động\ thứ' OR
    polished_text_content ~* 'Bước\ Thứ' OR
    polished_text_content ~* 'Dòng\ Núi' OR
    polished_text_content ~* 'Bạch\ Đại' OR
    polished_text_content ~* 'hóa\ cốt' OR
    polished_text_content ~* 'Cốt\ Khí' OR
    polished_text_content ~* 'Sâu\ Núi' OR
    polished_text_content ~* 'Hư\ Cốc'
    )
  RETURNING chapter_number
)
SELECT count(*) AS chapters_touched,
       coalesce(string_agg(chapter_number::text, ',' ORDER BY chapter_number), '') AS chapters
FROM updated;

COMMIT;
