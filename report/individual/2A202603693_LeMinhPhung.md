# Báo cáo Day 24 · Track 3 · Le Minh Phung · 2A202603693

Fork: https://github.com/okuminhphen/K5-L3A-Track3-Day24-LeMinhPhung-2A202603693-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: (sẽ cập nhật mã commit sau khi commit dự đoán này)

Với `workflow.py` hiện tại, một lần chạy 100 case thực hiện khoảng 343 logical request tới MCP server và `ResilientGateway` dùng `RetryPolicy(max_attempts=3)` (tối đa 2 lần retry cho mỗi lời gọi gặp lỗi transient 503).

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | 0 | 0 | Server không tiêm lỗi 503 (`p = 0`), nên mọi lời gọi đều thành công ngay ở lần thử đầu tiên (`attempt = 1`), không có retry và không có case nào rơi vào fallback. |
| `fault=0.05` | ~18 (12–25) | 0 (tối đa 1) | Mỗi lần gọi có xác suất lỗi `p = 0.05`. Số retry kỳ vọng cho mỗi request là `p + p^2 = 0.0525`, nhân 343 request ra khoảng 18 retry. Xác suất cả 3 lần thử cùng lỗi là `p^3 = 0.000125`, nên số ca thất bại kỳ vọng chỉ `343 * 0.000125 ≈ 0.043` (hầu như chắc chắn 0 fallback). |
| `fault=0.2` | ~82 (65–100) | 2–4 | Với `p = 0.2`, số retry kỳ vọng mỗi request là `p + p^2 = 0.24`, nhân 343 request ra khoảng 82 retry. Xác suất cả 3 lần thử đều bị 503 tăng lên `p^3 = 0.008`, nhân 343 request cho kỳ vọng khoảng 2.74 lời gọi thất bại hoàn toàn, dẫn tới 2–4 case rơi vào `insufficient_evidence` fallback. |

Sau khi chạy: dự đoán nào sai, sai vì cơ chế gì?

<điền đối chiếu>

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `requests`, `server_calls`, `retries`, `failures`,
`fallback_cases`).

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |
| `fault=0.05` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |
| `fault=0.2` | <điền> | <điền> | <điền> | <điền> | <điền> | <điền> |

Giải thích bằng số (nêu metric và điều kiện cho mọi so sánh):

- Retry che được lỗi tới mức `fault` nào? <điền>
- Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu? <điền>
- Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case? <điền>

## 2. Naive so với resilient (`day24 simulate`)

<điền bảng kết quả `day24 simulate`>

Một kịch bản naive crash hoặc gọi trùng, và cơ chế nào trong `resilience.py` sửa nó: <điền>

## 3. Phân tích 3 case

Mỗi case: lời khách nói gì, agent nào gọi tool nào, `evidence_ref` nào, kết luận và confidence.

### 3.1 Một case `insufficient_evidence`

<điền case_id và phân tích>

### 3.2 Một case có `data_conflicts`

<điền case_id và phân tích>

### 3.3 Một case bạn làm sai hoặc không chắc

<điền case_id, vì sao sai hoặc không chắc, sẽ sửa thế nào>

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần, nêu một hệ quả cụ thể cho kết luận của bạn:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | <điền> |
| Lời khiếu nại sinh từ mẫu câu | <điền> |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | <điền> |
| Chấm bằng scorer so với đáp án có sẵn | <điền> |

## 5. Ghi nhận hỗ trợ

AI đã dùng (công cụ, cho phần nào), tài liệu đã đọc, người đã trao đổi:

<điền>

## 6. Bonus (nếu làm)

Không thực hiện phần bonus; tập trung hoàn thiện 100% phần bắt buộc (workflow multi-agent, verifier, thí nghiệm độ bền, kiến trúc và báo cáo).
