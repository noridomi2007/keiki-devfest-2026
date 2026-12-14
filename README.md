# Keiki App — Sổ Kế Toán Tự Nhiên Bằng AI Agent (TT 152/2025/TT-BTC)

Kho mã nguồn sản phẩm hoàn chỉnh của **Keiki**:
- `agent/`: Trợ lý AI đa phương thức dùng **Google Gemini API (`google-genai`)** với cơ chế **xoay vòng tối đa 10 API Key (`GEMINI_API_KEY`..`GEMINI_API_KEY_10`) & tự lùi chuỗi model dự phòng (`gemini-3.5-flash-lite` -> `gemini-3.6-flash` -> `gemini-3.8-flash` -> `gemini-3.1-flash-lite`)** + bộ công cụ kiểm toán Python (phát hiện trùng chéo Hóa đơn giấy ↔ Ảnh chuyển khoản VietQR `CROSS_DUPLICATE`, phát hiện đơn giá tăng bất thường `PRICE_ANOMALY`, giải mã giọng nói phương ngữ Miền Trung kèm số lượng/`ĐVT`, phân loại đủ **5 nhóm thuế Thông tư 152/2025/TT-BTC** từ 1,5% đến 10% và sinh câu hỏi chủ động `clarification_question`).
- `backend/`: Dịch vụ FastAPI hợp nhất lưu trữ **SQLite WAL** (`backend/data/keiki.db`) ở máy cá nhân/VPS và **Google Cloud Firestore theo từng bản ghi (Entity-level Collections)** trên Cloud Run (an toàn khi chạy đa instance), Google Cloud Storage, Google Cloud Text-to-Speech (`vi-VN-Neural2-A`), gửi OTP qua Zalo ZNS / Webhook, giới hạn AI Quota theo từng hộ kinh doanh mỗi tháng, nhật ký kiểm toán `audit_log`, xóa mềm & khôi phục (`Thùng rác`), chốt khóa kỳ `PERIOD_LOCKED`, phát sự kiện SSE thời gian thực (`/api/household/events`) đồng bộ Web ↔ Telegram, trợ lý AI Agent đa lượt (`POST /api/agent/chat`), **Sao lưu & Khôi phục dữ liệu JSON**, **Telegram Bot**, và xuất sổ Excel `.xlsx` **5 sheets** chuẩn TT 152/2025/TT-BTC (`S2a-HKD_DoanhThu`, `S2c-HKD_DoanhThuChiPhi`, `S2d-HKD_VatLieuHangHoa`, `S2e-HKD_ChiTietTien`, `HoSoVayVon_NganHang`) + gói `.zip` chứng từ gốc.
- `frontend/`: Ứng dụng React 18 + TypeScript + Tailwind CSS PWA thiết kế theo chủ đề **"Cuốn Sổ Kẻ Ô Ly & Bút Mực Tím"** tối ưu cho tiểu thương (có nút **Chữ to**, **Chế độ Tối**, lọc sổ theo tháng, cột **Đơn vị tính (`ĐVT`)**, đồng bộ Realtime SSE, **Thùng rác & Khôi phục**, sửa trực tiếp từng dòng mặt hàng và nút **Nghe Keiki hỏi / Dừng đọc**).

---

## 1. Cách chạy nhanh trên máy (1 cổng duy nhất `http://localhost:8080`)

Frontend đã được build sẵn vào thư mục `static/` để FastAPI phục vụ trực tiếp cả giao diện web lẫn API:

```powershell
cd keiki-devfest-2026
copy backend\.env.example backend\.env   # điền GEMINI_API_KEY (hỗ trợ tới GEMINI_API_KEY_10 & TELEGRAM_BOT_TOKEN)
$env:PYTHONPATH="."
.\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 0.0.0.0 --port 8080
```
Sau đó mở trình duyệt tại: **http://localhost:8080**

*(Nếu muốn chạy riêng Vite dev server để sửa giao diện trực tiếp: chạy `npm run dev` trong `frontend/` tại cổng `http://localhost:5173`).*

---

## 2. Triển khai Production lên Google Cloud Run (Hỗ trợ đa instance)

Nhờ cơ chế lưu trữ **Entity-level Firestore Collections** (mỗi chứng từ, giao dịch, người dùng, phiên bị thu hồi JTI và định mức AI lưu theo từng document độc lập), Keiki chạy an toàn với `--max-instances 10` mà không bị ghi đè xung đột:

```bash
# Chế độ tiết kiệm / Beta test (tự scale về 0 khi không có người dùng — nằm trong Free Tier):
gcloud run deploy keiki \
  --source . \
  --region asia-southeast1 \
  --allow-unauthenticated \
  --memory 1Gi --cpu 1 --timeout 300 \
  --min-instances 0 --max-instances 1 \
  --set-env-vars APP_ENV=production,GCP_PROJECT=<PROJECT_ID>,GCS_BUCKET=<BUCKET_NAME>,GEMINI_MODEL=gemini-3.5-flash-lite,GOOGLE_CLIENT_ID=<YOUR_CLIENT_ID>,ALLOWED_ORIGINS=<YOUR_HTTPS_ORIGIN>,USE_CLOUD_TTS=true,ENFORCE_AI_QUOTA=true,TELEGRAM_ENABLE_POLLING=false,TELEGRAM_BOT_USERNAME=keiki_assistant_bot \
  --set-secrets GEMINI_API_KEY=gemini-api-key:latest,SESSION_SECRET=session-secret:latest,ADMIN_TOKEN=admin-token:latest,GOOGLE_TTS_API_KEY=google-tts-api-key:latest,ZALO_ZNS_ACCESS_TOKEN=zalo-zns-token:latest,TELEGRAM_BOT_TOKEN=telegram-bot-token:latest,TELEGRAM_WEBHOOK_SECRET=telegram-webhook-secret:latest

# Khi mở rộng lưu lượng lớn (không cold-start, đa instance): đổi thành --min-instances 1 --max-instances 10 --no-cpu-throttling
```

---

## 3. Tích hợp Telegram Bot (`@keiki_assistant_bot`) & Đồng bộ Realtime

Chủ hộ kinh doanh có thể mở **Hồ sơ Hộ kinh doanh -> Kết nối Telegram** để lấy mã liên kết hoặc bấm deep-link gửi vào bot (hỗ trợ chụp ảnh hóa đơn/VietQR, gửi tin nhắn thoại, `/ghi`, `/baocao`, `/canhoi`, `/thue`). Mọi giao dịch tạo/sửa/duyệt trên Telegram được đẩy ngay qua SSE (`/api/household/events`) lên giao diện Web đang mở:
- **Trên máy local:** Khi có `TELEGRAM_BOT_TOKEN`, backend tự bật chế độ Long-Polling (`TELEGRAM_ENABLE_POLLING=true` mặc định khi không chạy trên Cloud Run `K_SERVICE`).
- **Trên Cloud Run / Production:** Đăng ký webhook `POST /api/telegram/webhook` kèm secret `TELEGRAM_WEBHOOK_SECRET` (gửi qua header `X-Telegram-Bot-Api-Secret-Token`).
