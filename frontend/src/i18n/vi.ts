export const vi = {
  appName: 'Keiki',
  appTagline: 'Trợ lý kế toán cho hộ kinh doanh và doanh nghiệp vừa và nhỏ Việt Nam',
  tabs: {
    add: 'Thêm chứng từ',
    ledger: 'Sổ kế toán',
    review: 'Cần hỏi lại',
    report: 'Báo cáo & Xuất sổ',
  },
  actions: {
    captureReceipt: 'Chụp ảnh hóa đơn, chứng từ',
    captureReceiptSub: 'Hóa đơn bán hàng, phiếu nhập kho, phiếu thu chi, sổ viết tay',
    pasteTransfer: 'Dán ảnh chuyển khoản',
    pasteTransferSub: 'Nhấn Ctrl+V hoặc chọn ảnh biên lai ngân hàng, VietQR',
    speakVoice: 'Nói một câu để ghi sổ',
    speakVoiceSub: 'Ví dụ: "Bán 20 tô mì Quảng thu tiền mặt 700 nghìn"',
    stopRecording: 'Dừng nghe & Ghi sổ ngay',
    manualEntry: 'Ghi tay vào sổ',
    confirmRecord: 'Đúng rồi, ghi vào sổ',
    mergeDuplicate: 'Gộp vào hóa đơn gốc',
    editTransaction: 'Sửa lại thông tin',
    rejectTransaction: 'Bỏ qua chứng từ này',
    exportExcel: 'Xuất sổ Excel (.xlsx / Google Sheets)',
    exportZip: 'Tải sổ Excel + ảnh chứng từ gốc (.zip)',
    speakAloud: 'Nghe Keiki hỏi',
    largeText: 'Chữ to dễ đọc',
  },
  stampText: 'ĐÃ GHI SỔ',
  mergedBadge: 'Đủ 2 chứng từ (Hóa đơn + CK)',
  legalFooter:
    'Keiki hỗ trợ hộ kinh doanh và doanh nghiệp vừa và nhỏ ghi sổ thu chi minh bạch theo Thông tư 152/2025/TT-BTC, không thay thế kế toán trưởng hay tự động nộp tờ khai thuế.',
  taxGroupLabels: {
    phan_phoi_hang_hoa: 'Thương mại / Phân phối hàng hóa (Thuế 1,5%)',
    san_xuat_van_tai_an_uong: 'Sản xuất / Vận tải / F&B (Thuế 4,5%)',
    dich_vu_xay_dung: 'Dịch vụ / Tư vấn / Lưu trú (Thuế 7%)',
    cho_thue_tai_san: 'Cho thuê tài sản, mặt bằng (Thuế 10%)',
    kinh_doanh_khac: 'Hoạt động kinh doanh khác (Thuế 3%)',
    khong_tinh_thue: 'Chi phí sản xuất kinh doanh (Sổ S2c-HKD)',
  },
  categoryLabels: {
    ban_hang: 'Bán hàng hóa',
    dich_vu: 'Cung cấp dịch vụ',
    an_uong: 'Dịch vụ F&B / Ăn uống',
    thu_khac: 'Thu nhập khác',
    nhap_hang: 'Nhập nguyên vật liệu / Hàng hóa',
    chi_phi_van_hanh: 'Chi phí điện, nước, vận hành',
    luong: 'Chi lương / Phụ cấp nhân sự',
    thue_phi: 'Thuế, phí & lệ phí',
    chi_khac: 'Chi phí khác',
  },
  warningLabels: {
    CROSS_DUPLICATE: 'Nghi trùng chứng từ',
    SAME_SOURCE_DUPLICATE: 'Chứng từ đã ghi trước đó',
    PRICE_ANOMALY: 'Đơn giá tăng bất thường',
    TOTAL_MISMATCH: 'Lệch tổng tiền dòng hàng',
    MISSING_AMOUNT: 'Thiếu số tiền',
    MISSING_DATE: 'Thiếu ngày chứng từ',
    LOW_CONFIDENCE: 'Chữ mờ cần kiểm lại',
    TAX_CODE_MISMATCH: 'Khác mã số thuế hộ KD',
    PERIOD_LOCKED: 'Kỳ sổ đã khóa',
  } as Record<string, string>,
  toolLabels: {
    get_financial_summary: 'Xem tổng thu chi & thuế',
    search_transactions: 'Tìm kiếm bút toán trong sổ',
    list_pending_reviews: 'Xem chứng từ chờ xác nhận',
    merge_duplicate_transaction: 'Gộp chứng từ trùng',
    confirm_transaction: 'Xác nhận ghi vào sổ',
    reject_transaction: 'Bỏ qua chứng từ nghi ngờ',
    get_item_price_history: 'Tra cứu lịch sử giá nhập',
  } as Record<string, string>,
} as const;

export function formatWarningCode(code: string): string {
  return vi.warningLabels[code] || code;
}

export function formatToolName(name: string): string {
  return vi.toolLabels[name] || name;
}
