# 🎙️ Betterbox TTS - V2

### app base trên Vitterbox tts: https://github.com/iamdinhthuan/viterbox-tts

## Trạng thái hiện tại: story audiobook pipeline

Ngoài Gradio TTS app gốc, repo này hiện có pipeline tạo audiobook bán tự động:

```text
crawl/discover truyện
  -> PostgreSQL story DB
  -> translate/polish bằng Ollama
  -> VieNeu-TTS v3 audio
  -> story_reader web app
```

Các điểm quan trọng:

- Text pipeline hiện là DB-first/DB-only: raw, translated, polished và reader-formatted content nằm trong PostgreSQL.
- Không ghi txt files cho translate/polish trong flow production; các script file-based cũ chỉ dùng để debug/legacy.
- Audio backend production hiện là VieNeu-TTS v3, không phải Viterbox.
- Voice mặc định cho truyện tiên hiệp/hệ thống: `preset_ngoc_huyen` (`Ngọc Huyền`, VieNeu ≥3.8 storytelling preset). Legacy keys (`preset_binh_an`, …) remap sang canonical.
- Audio không tự enqueue sau polish để tránh đầy disk; chọn story/chapter rồi enqueue thủ công.

Đọc thêm:

- `scripts/story_pipeline/README.md` — hướng dẫn pipeline crawl/translate/polish/audio.
- `scripts/REGRESSOR_PILOT_COMMANDS.md` — **Regressor bulk polish**: resume / stop / soft mop (copy-paste CLI).
- `scripts/story_pipeline/COVER_COMFY.md` — **ảnh bìa ComfyUI** (API, không UI): CLI, workflow, Docker mount, GPU notes cho AI agents.
- `STORY_PIPELINE_QUALITY_CONTEXT.md` — quality translate/polish (env, placeholders, verifier).
- `story_db/README.md` — database, schema, discovery/crawl.
- `docker/env.example` — env vars cho Docker workers (gồm `READER_REALTIME_TOKEN`, generate: `bash docker/scripts/generate-reader-realtime-token.sh`).
- `.agent/PROJECT_CONTEXT.md` — context local cho AI agents, không push lên repo.

### Ảnh bìa (ComfyUI) — optional

```bash
# ComfyUI sibling: /home/yuki/Desktop/python/ComfyUI  (port 8188)
viterbox/venv/bin/python scripts/story_pipeline/generate_story_cover_comfy.py \
  --story-id <uuid> --write
```

Cover canonical: `story_data/covers/`. Reader URL: `/covers/{story_id}-{slug}.png`. Chi tiết cho agent: `scripts/story_pipeline/COVER_COMFY.md`.

## một số tính năng mới - chung: 
- 1. bổ sung tùy chọn model Omnivoice hoặc Viterbox ngoài UI. click chọn là chạy.
- 2. fix bug UI
- 3. thêm tính năng *TẠO SRT FILE* - khi generate audio thì file SRT cũng sẽ tự generate luôn
- 4. có tính năng silero VAD
- 5. thêm voice doraemon và nobita 
- 6. đã config lại tối ưu độ chính xác thay vì tốc độ

## một số tính năng mới - cho model Omnivoice
- 1. đã có tính năng pitch control
- 2. hiện model Omnivoice ĐÃ CÓ chức năng ngắt câu theo dấu câu. 
- 3. thay model cũ 'ASR whisper' thành 'ASR Chunkformer' - tốc độ nhanh hơn, chính xác hơn, chuyên cho tiếng việt
- 4. đã chuyển local cho model 'higgs-audio-v2-tokenizer '

## một số tính năng mới - cho model Viterbox
- 1. thêm điều chỉnh tốc độ trực tiếp trong model s3gen
- 2. bỏ giới hạn chỉ 6 giây audio mẫu - giờ audio mẫu lên tối đa 80 giây - tăng độ chính xác khi TTS, nhưng chờ lâu
- 3. thêm tính năng 'Voice Profile Builder'. tối đa 26 phút audio -> giống với audio prompt, nhưng chỉ làm 1 lần, không ảnh hưởng hiệu năng khi TTS như audio prompt
- 4. thêm EQ với thư viện pedalboard và pydub
- 5. lưu vị trí download
- 6. thêm tính năng pitch với thư viện pedalboard và pydub
- 7. fix code để tránh lỗi tích lũy khi gen audio dài 
- 8. fix lỗi nuốt chữ.
- 9. thêm runApp.bat - sau khi có venv và cài thư viện với venv, chỉ cần click file này là chạy app
- 10. tính năng 'Thứ tự:', cho phép file audio có thêm mục số ở đầu tên
- 11. tính năng 'advance TTS' - cho câu rất chính xác, nhưng nghe như robot 😁

# 🔧 tải model viterbox TTS và đưa vào folder 'viterbox/modelViterboxLocal' 
(tránh chép đè file conds.pt - đây là file config để voice mẫu hiện tại chạy chính xác)
https://huggingface.co/dolly-vn/viterbox/tree/main


# 🔧 tải model higgs-audio-v2-tokenizer và đưa vào folder 'OmniVoice\model_higgs_audio_v2_tokenizer_local' 
(model này nằm trong pipeline của Omnivoice, bắt buộc phải có)
https://huggingface.co/eustlb/higgs-audio-v2-tokenizer/tree/main


# 🔧 tải model ASR Chunkformer và đưa vào folder 'OmniVoice/model_ASR_chunkformer_local' 
(model này dùng để detect text cho âm thanh đầu vào - nếu không có text. lý do cần text cho audio mẫu là vì khi TTS bằng omniVoice sẽ chính xác hơn)
(model này nằm trong pipeline của Omnivoice, bắt buộc phải có)
https://huggingface.co/khanhld/chunkformer-ctc-large-vie/tree/main


# 🔧 tải model Omnivoice (bản fine-tune tiếng việt) và đưa vào folder 'OmniVoice/modelOmniLocal' 
https://huggingface.co/splendor1811/omnivoice-vietnamese/tree/main


# 🔧 hoặc (Optional), tải model Omnivoice (bản gốc) và đưa vào folder 'OmniVoice/modelOmniLocal' 
https://huggingface.co/k2-fsa/OmniVoice/tree/main


## một vài lưu ý về reference sound: 
- 1. file text nên để đuôi .txt, file âm thanh nên để đuôi .wav. và cả 2 file cần trùng tên nhau
- 2. file text và âm thanh của 'reference_sound' (nằm trong folder 'wavs') cần giống tên nhau, để model Omnivoice lấy mẫu tốt nhất. vì file text sẽ được đưa vào model Omnivoice để nó học giọng mẫu
- 3. với model Omnivoice, file text và âm thanh nên từ 3 - 10 giây là đủ
- 4. với model viterbox TTS, file text có thể tối đa 80 giây, nhưng khi inference sẽ chậm và tốn VRAM

## một vài lưu ý về text cho audio. 
- text dài bao nhiêu cũng được, miễn là, khoảng cách text giữa các dấu câu ( text dài,đọc liên hồi, không ngắt nghỉ) đừng dài quá 30 giây là được

## 📁 Cấu trúc dự án

```
viterbox-TTS=GPU/
├── app.py                  # Gradio Web UI
├── inference.py            # CLI inference script
└── general/                # Core library
    ├── general/requirements.txt    # Dependencies (Windows/Linux)
    ├── general/requirements-mac.txt# Dependencies (macOS)
    ├── config_path.txt     # lưu đường dẫn folder download audio
    └── EQ_emotion_config/  # chứa các file config âm thanh bằng EQ
├── pyproject.toml          # Package config
├── README.md
├── wavs/                   # Thư mục chứa giọng mẫu
│   └── *.wav
├── OmniVoice/              # folder với model OmniVoice + file inference
│   ├── modelOmniLocal/     # Thư mục chứa model local OmniVoice
│   ├── omnivoice/          # Model components OmniVoice
│   └── omnivoice_inference/# Folder chứa phần suy luận của OmniVoice
│       └── ttsOmni.py      # File suy luận cho Omnivoice
└── viterbox/               # Core library
    ├── modelViterboxLocal/ # Thư mục chứa model local Viterbox(base trên Chatterbox)
    ├── output-profile/     # Thư mục chứa file kết quả của Voice Profile
    ├── pretrained/         # Thư mục chứa audio + text cho Voice Profile
    ├── __init__.py
    ├── tts.py              # Main Viterbox class
    └── models/             # Model components
        ├── t3/             # T3 Text-to-Token model
        ├── s3gen/          # S3Gen vocoder
        ├── s3tokenizer/    # Speech tokenizer
        ├── voice_encoder/  # Speaker encoder
        └── tokenizers/     # Text tokenizer
```

---

## 📦 Cài đặt - cách cài đặt venv và thư viện ở bản V2 thì y như cũ

### Yêu cầu hệ thống

- **Python**: 3.10+
- **CUDA**: 11.8+ (khuyến nghị)
- **RAM**: 8GB+
- **VRAM**: 6GB+ (GPU) - 8GB nếu xài Omnivoice 
(10GB+ nếu xài từ 20 phút chức năng 'Voice Profile Builder' của Viterbox)

### Cài đặt từ source

```bash
# Clone repo
git clone https://github.com/nowtranminh1-TTS/BetterBox-TTS.git

# vào thư mục viterbox
cd viterbox

# Tạo virtual environment (khuyến nghị) - tạo trong thư mục viterbox
python -m venv venv

# bật venv lên - bắt buộc để cài được lib
source venv/bin/activate  # Linux/Mac
# hoặc: venv\Scripts\activate  # Windows

# back ra ngoài 
cd ..

# vào thư mục general - để cài các lib có trong file 'requirements.txt'
cd general

# Cài đặt dependencies
pip install -r requirements.txt

# sau khi đã cài venv + download model về local. sau này chỉ cần click file 'runApp.bat' - file tự động bật venv và chạy
```

### Cài đặt với pip

```bash
pip install -e .
```

---

## 🚀 Sử dụng

### 1. Giao diện Web (Gradio) - nhớ bật venv trước khi chạy

```bash
python app.py
```

Mở trình duyệt tại `http://localhost:7860` hoặc `http://127.0.0.1:7860`

hoặc sau khi có venv, thì chạy file 'runApp.bat' - file tự động bật venv và chạy

---

## 👉👉👉 Thông số dành cho model Omnivoice
- xem trên: https://huggingface.co/k2-fsa/OmniVoice
- cấu hình khi chạy Omnivoice: 7GB VRAM - nếu thiếu sẽ tự load một phần lên RAM, nhưng sẽ chậm

## 👉👉👉 Thông số dành cho model viterbox tts

## 🎛️ Tham số

| Tham số | Mô tả | Giá trị | Mặc định |
|---------|-------|---------|----------|
| `text` | Văn bản cần đọc | string | (bắt buộc) |
| `language` | Mã ngôn ngữ | `"vi"`, `"en"` | `"vi"` |
| `audio_prompt` | Audio mẫu cho voice cloning | path/tensor | `None` |
| `exaggeration` | Mức độ biểu cảm | 0.0 - 2.0 | 0.5 |
| `cfg_weight` | Độ bám sát giọng mẫu | 0.0 - 1.0 | 0.5 |
| `temperature` | Độ ngẫu nhiên/sáng tạo | 0.1 - 1.0 | 0.8 |
| `top_p` | Top-p sampling | 0.0 - 1.0 | 0.9 |
| `repetition_penalty` | Phạt lặp từ | 1.0 - 2.0 | 1.2 |
| `sentence_pause_ms` | Thời gian ngắt giữa câu | 0 - 2000 | 500 |
| `crossfade_ms` | Thời gian crossfade | 0 - 100 | 50 |

### Giải thích tham số

- **exaggeration**: Tăng để giọng biểu cảm hơn, giảm để giọng trầm tĩnh hơn
- **cfg_weight**: Tăng để giọng giống mẫu hơn, giảm để tự nhiên hơn
- **temperature**: Tăng để giọng đa dạng hơn, giảm để ổn định hơn
- **sentence_pause_ms**: Thời gian nghỉ giữa các câu (hữu ích cho văn bản dài)
- **Pitch Shift (semitones)**: cao độ (tone) của giọng đầu ra

---


## 🧠 Lưu ý khi tạo Voice Profile

Áp dụng cho dữ liệu trong folder `viterbox/pretrained/`:

1. **Chỉ dùng 1 giọng duy nhất**  
   Trộn nhiều giọng sẽ làm output không ổn định.
2. **Nên có file text đi kèm từng audio**  
   Đặt cùng tên, ví dụ: `clip1.mp3` + `clip1.txt`.  
   App dùng text để chọn window 80s đa dạng âm vị hơn.
3. **Độ dài audio tối đa 26 phút - nên để 25 phút thôi**  
   `speaker_emb` và `x-vector` được tính từ toàn bộ audio (không cắt 80s).  
   Acoustic context (Perceiver Average) tổng hợp từ tối đa 20 cửa sổ x 80s (~26 phút).
4. trong folder 'viterbox/pretrained' đã để sẵn audio và text (tạo bởi AI) để chạy chức năng này

- Audio prompt khi chạy app nên cùng giọng với audio đã dùng để build profile.  
- Kết quả build là file `conds.pt` trong `viterbox/output-profile/`.  
- Dùng nút `Copy -> modelViterboxLocal` để app dùng ngay (cần restart app), file sẽ được copy vào `viterbox/modelViterboxLocal/`.

---

## ⚠️ Lưu ý

- **Audio mẫu**: Nên sử dụng audio sạch, không nhiễu, 3-10 giây
- **VRAM**: Model cần ~6GB VRAM, nếu không đủ có thể dùng CPU (chậm hơn)
- **Văn bản**: Hỗ trợ tốt nhất với văn bản có dấu đầy đủ

---

## 📄 License

**CC BY-NC 4.0** (Creative Commons Attribution-NonCommercial 4.0)

- ✅ Được sử dụng cho mục đích **phi thương mại**
- ✅ Được chia sẻ, sửa đổi với ghi nguồn
- ❌ **KHÔNG** được sử dụng cho mục đích thương mại
- ❌ **KHÔNG** được sử dụng cho mục đích xấu xa
- file audio là người thật đọc, mình lấy từ tiktok.

---

[⬆ Về đầu trang](#️-betterbox-tts)
