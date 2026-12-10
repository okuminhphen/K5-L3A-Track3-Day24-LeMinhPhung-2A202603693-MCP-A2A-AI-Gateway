# Báo cáo Day 24 · Track 3 · Le Minh Phung · 2A202603693

Fork: https://github.com/okuminhphen/K5-L3A-Track3-Day24-LeMinhPhung-2A202603693-MCP-A2A-AI-Gateway

## 0. Dự đoán (viết và commit TRƯỚC khi chạy thí nghiệm)

Commit dự đoán: `a2f70e4` (commit `"Du doan thi nghiem"`, thực hiện trước lần chạy `fault=0` đầu tiên lúc `2026-12-10T11:31:21Z` trong `results/runs.csv`).

Với `workflow.py` (`workflow_sha = cb93b688d9bb`), một lần chạy 100 case thực hiện 343 logical request tới MCP server và `ResilientGateway` dùng `RetryPolicy(max_attempts=3)` (tối đa 2 lần retry cho mỗi lời gọi gặp lỗi transient 503).

| Điều kiện | Dự đoán `retries` | Dự đoán `fallback_cases` | Vì sao |
|---|---|---|---|
| `fault=0` | 0 | 0 | Server không tiêm lỗi 503 (`p = 0`), nên mọi lời gọi đều thành công ngay ở lần thử đầu tiên (`attempt = 1`), không có retry và không có case nào rơi vào fallback. |
| `fault=0.05` | ~18 (12–25) | 0 (tối đa 1) | Mỗi lần gọi có xác suất lỗi `p = 0.05`. Số retry kỳ vọng cho mỗi request là `p + p^2 = 0.0525`, nhân 343 request ra khoảng 18 retry. Xác suất cả 3 lần thử cùng lỗi là `p^3 = 0.000125`, nên số ca thất bại kỳ vọng chỉ `343 * 0.000125 ≈ 0.043` (hầu như chắc chắn 0 fallback). |
| `fault=0.2` | ~82 (65–100) | 2–4 | Với `p = 0.2`, số retry kỳ vọng mỗi request là `p + p^2 = 0.24`, nhân 343 request ra khoảng 82 retry. Xác suất cả 3 lần thử đều bị 503 tăng lên `p^3 = 0.008`, nhân 343 request cho kỳ vọng khoảng 2.74 lời gọi thất bại hoàn toàn, dẫn tới 2–4 case rơi vào `insufficient_evidence` fallback. |

Sau khi chạy: dự đoán nào sai, sai vì cơ chế gì?

- Mọi giá trị đo thực tế đều nằm trong khoảng dự đoán: ở `fault=0` đạt `retries=0`, `fallback_cases=0` (khớp tuyệt đối); ở `fault=0.05` đạt `retries=15` (so với kỳ vọng điểm 18, chênh -3 retry) và `fallback_cases=0`; ở `fault=0.2` đạt `retries=75` (so với kỳ vọng điểm 82, chênh -7 retry) và `fallback_cases=4` (nằm ở biên trên của khoảng 2–4).
- Có hai cơ chế giải thích phần chênh nhỏ của `retries` (15 so với 18 ở `fault=0.05`, 75 so với 82 ở `fault=0.2`):
  1. **Phương sai ngẫu nhiên của phép thử Bernoulli độc lập**: `day24 mock-server --fault-rate F` tiêm lỗi 503 ngẫu nhiên độc lập trên từng lần gọi, nên một lần chạy 100 case dao động quanh giá trị kỳ vọng.
  2. **Giảm số logical request khi case dừng sớm do fallback**: dự đoán ban đầu giả định cố định `requests = 343` cho cả 3 điều kiện. Thực tế ở `fault=0.2`, 4 case bị `GatewayError(transient)` giữa chừng (ví dụ `L3A_MOCK_081` lỗi ngay tại `get_order`) nên bỏ qua 6 lời gọi tool phía sau, làm tổng `requests` giảm từ 343 xuống 337; với 337 request thì số retry kỳ vọng giảm xuống `337 * 0.24 ≈ 80.9`.

## 1. Thí nghiệm độ bền

Số lấy từ `results/runs.csv` (cột `note`, `workflow_sha`, `requests`, `server_calls`, `retries`, `failures`, `fallback_cases`):

| `note` | `workflow_sha` | `requests` | `server_calls` | `retries` | `failures` | `fallback_cases` |
|---|---|---|---|---|---|---|
| `fault=0` | `cb93b688d9bb` | 343 | 343 | 0 | 0 | 0 |
| `fault=0.05` | `cb93b688d9bb` | 343 | 358 | 15 | 0 | 0 |
| `fault=0.2` | `cb93b688d9bb` | 337 | 412 | 75 | 4 | 4 |

(Ngoài ra, lần chạy cuối `note=final` sau khi khởi động lại server không lỗi ghi nhận `requests=343`, `server_calls=343`, `retries=0`, `failures=0`, `fallback_cases=0`, cùng `workflow_sha=cb93b688d9bb`.)

Giải thích bằng số (mọi so sánh đều gắn metric và điều kiện):

- **Retry che được lỗi tới mức `fault` nào?** Với `max_attempts=3`, ở điều kiện `fault=0.05`, `ResilientGateway` thực hiện `15` lần `retries` trên `343` `requests` và che phủ 100% lỗi tiêm (`failures=0`, `fallback_cases=0`, giống `fault=0`). Khi tăng lên điều kiện `fault=0.2`, xác suất 3 lần thử liên tiếp cùng gặp 503 là `0.2^3 = 0.8%` mỗi lời gọi; hệ thống thực hiện `75` `retries` nhưng vẫn còn `failures=4` và `fallback_cases=4` (tỷ lệ fallback 4% số case so với 0% ở `fault=0` và `fault=0.05`). Như vậy `max_attempts=3` che lỗi gần như hoàn toàn ở `fault=0.05` nhưng bắt đầu xuất hiện fallback ở `fault=0.2`.
- **Vì sao `server_calls` lớn hơn `requests` khi có lỗi, và lớn hơn bao nhiêu?** `requests` đếm số lời gọi logic từ các agent vào `ResilientGateway.call()`, còn `server_calls` đếm mọi nỗ lực gửi thực tế tới MCP server (gồm cả lần gọi đầu và các lần retry). Vì `cache_hits=0` và `inflight_joins=0` ở cả 3 điều kiện, ta có đúng đẳng thức `server_calls - requests = retries`: ở `fault=0`, `server_calls - requests = 343 - 343 = 0`; ở `fault=0.05`, `server_calls - requests = 358 - 343 = 15` (+4.37% số lần gọi server so với `fault=0`); ở `fault=0.2`, `server_calls - requests = 412 - 337 = 75` (+22.26% so với số `requests` cùng lần chạy và +20.12% số `server_calls` so với `343` ở `fault=0`).
- **Case nào bị fallback ở `fault=0.2`, và điều đó ảnh hưởng gì tới kết luận của case?** Bốn case bị fallback ở điều kiện `fault=0.2` là:
  - `L3A_MOCK_046` (`get_shipment` gặp 503 liên tiếp 3 lần),
  - `L3A_MOCK_064` (`get_policy` gặp 503 liên tiếp 3 lần),
  - `L3A_MOCK_073` (`get_shipment` gặp 503 liên tiếp 3 lần),
  - `L3A_MOCK_081` (`get_order` gặp 503 liên tiếp 3 lần).
  Cả 4 case đều không làm dừng 96 case còn lại, nhưng CLI hạ kết luận của chúng xuống `primary_issue="insufficient_evidence"`, `case_status="needs_investigation"`, `confidence=0.2`, `recommended_refund_brl=0.0`, `evidence_refs=[]` và `verification_completed(decision_code="FALLBACK_TOOL_TRANSIENT")`. Do thiếu evidence bắt buộc và sai nhãn nghiệp vụ thực tế (ví dụ `L3A_MOCK_064` thực chất là `duplicate_charge`, `L3A_MOCK_081` thực chất là `refund_failed`), các case này sẽ bị 0 điểm nếu nộp từ lần chạy `fault=0.2` — vì vậy bắt buộc phải chạy lại `day24 run --note "final"` với server `fault=0` trước khi đóng gói.

## 2. Naive so với resilient (`day24 simulate`)

Kết quả chạy `day24 simulate` (11 kịch bản giả lập offline, không cần mạng):

```text
scenario           naive   calls | resilient calls retry dedup llm           detail
-----------------------------------------------------------------------------------
happy_path         OK          4 | OK            4     0     0 -             
transient_timeout  CRASH       2 | OK            3     1     0 -             naive: TimeoutError: MCP tool get_payments timed out
server_503_twice   CRASH       1 | OK            4     2     0 -             naive: RuntimeError: MCP tool get_order failed: 503 service unavailable
hung_call          OK          2 | OK            3     1     0 -             
full_outage        CRASH       2 | FALLBACK      4     2     0 -             transient -> insufficient_evidence
not_found          CRASH       1 | FALLBACK      1     0     0 -             not_found -> insufficient_evidence
bad_response       CRASH       2 | FALLBACK      2     0     0 -             invalid_response -> insufficient_evidence
duplicate_calls    OK          5 | OK            2     0     3 -             
llm_primary_down   CRASH       1 | OK            1     0     0 secondary     naive: LLMError: overloaded
llm_bad_json       CRASH       1 | OK            1     0     0 secondary     naive: ValueError: no JSON object in response
llm_all_down       CRASH       1 | FALLBACK      1     0     0 rule_fallback LLM down -> rule
```

Phân tích kịch bản naive gặp lỗi / gọi trùng và cơ chế sửa trong `resilience.py`:

- **Kịch bản crash (`server_503_twice`)**: Với 2 lỗi `503 service unavailable` liên tiếp ở `get_order`, chế độ `naive` dừng ngay bằng `CRASH` sau `1` `server_calls`. Chế độ `resilient` đạt `OK` với `4` `server_calls` và `2` `retry` nhờ hai cơ chế trong `src/student_agent/resilience.py`: hàm `classify()` nhận diện chuỗi `"503"` / `"unavailable"` thuộc `TRANSIENT_MARKERS` → `ErrorKind.TRANSIENT`, và `_call_with_retry()` thử lại theo `RetryPolicy(max_attempts=3)` với exponential backoff + jitter cho đến khi lần thử thứ 3 thành công.
- **Kịch bản gọi trùng (`duplicate_calls`)**: Khi 3 agent gọi `get_order` đồng thời và gọi lại tuần tự, chế độ `naive` gửi đủ `5` `server_calls` tới server. Chế độ `resilient` giảm xuống còn `2` `server_calls` (giảm `3` lời gọi thừa, `dedup=3`) nhờ `idempotency_key(case_id, tool_name, arguments)` kết hợp `self._inflight` (gộp các lời gọi song song dùng chung 1 `Future` qua `asyncio.shield`) và `self._results` (trả bản sao kết quả từ cache cho lời gọi tuần tự).

## 3. Phân tích 3 case

Mọi `evidence_ref` dưới đây lấy trực tiếp từ kết quả lần chạy `note=final` (`submission/submission.zip`).

### 3.1 Một case `insufficient_evidence`: `L3A_MOCK_007`

- **Lời khách**: `"I paid for order 17730abfa8d9d28e57620c6e99043790 and never heard back. What happened?"` (`referenced_order_ids = ["17730abfa8d9d28e57620c6e99043790"]`).
- **Luồng agent và tool**: `coordinator` giao `order-agent` (`task_assigned: LOOKUP_ORDER`). `order-agent` gọi `get_order(case_id="L3A_MOCK_007", order_id="17730abfa8d9d28e57620c6e99043790")` nhận `data = {"order_id": "17730abfa8d9d28e57620c6e99043790", "found": false}` với `evidence_ref = ev_MOCK_mr--xdOQ4_wQhMJSL1JZVPzfcdeqKjhS`, ghi `tool_result_consumed` và `handoff(ORDER_NOT_FOUND)`. Hệ thống dừng ngay, không gọi thêm payment/shipment/policy.
- **Kết luận & confidence**: `primary_issue = "insufficient_evidence"`, `case_status = "needs_investigation"`, `confidence = 0.2`, `recommended_refund_brl = 0.0`, `responsible_parties = [{"party_type": "unknown", "party_id": null}]`, `resolution_actions = ["ESCALATE_TO_MANUAL_REVIEW"]`, trích dẫn chính bằng chứng vắng mặt `ev_MOCK_mr--xdOQ4_wQhMJSL1JZVPzfcdeqKjhS`. Đây là `insufficient_evidence` (không có dữ liệu đơn để kiểm chứng) chứ không phải `unsupported_claim` (có dữ liệu phản bác lời khách).

### 3.2 Một case có `data_conflicts`: `L3A_MOCK_022`

- **Lời khách**: `"Order e6b23db78d4473c921fb9315e04b5c0f arrived 11 days late. I want compensation."`
- **Luồng agent và tool**:
  1. `order-agent` gọi `get_order` (`ev_MOCK_CUJqBldOREA_DxSoG6klNSlpTd8PPBMG`): `order_status = "delivered"`, `order_delivered_customer_date = "2017-05-17 09:30:02"`, `order_estimated_delivery_date = "2017-05-12 00:00:00"`.
  2. `shipment-agent` gọi `get_shipment` (`ev_MOCK_1EqfVlm8PkKFOEnozMpz8UNPOcyBLfMd`): `shipment_id = "shp_11877dc23be99ccb"`, `handed_to_carrier_at = "2017-05-04 11:36:47"`, `delivered_at = "2017-05-18 18:30:02"`. Phát hiện xung đột: `order.order_delivered_customer_date` (`2017-05-17`) khác `shipment.delivered_at` (`2017-05-18`).
  3. `policy-agent` gọi `get_policy(topic="data_sources")` (`ev_MOCK_veogTAuZrictUONRtZqJ8R6kNtgLrCSQ`) và `get_policy(topic="late_delivery")` (`ev_MOCK_oko3B4ItkE92X5UghHXrTKnQCPHSFYIa`): xác định carrier tracking (`shipment`) là nguồn thẩm quyền → ghi `data_conflicts = [{"field": "delivered_at", "sources": ["order", "shipment"], "selected_source": "shipment", "resolution_code": "CARRIER_TRACKING_AUTHORITATIVE"}]`. Theo ngày lịch `2017-05-18 > 2017-05-12` (trễ 6 ngày, chứ không phải 11 ngày như lời khách nói).
  4. `order-agent` gọi `get_order_items` (`ev_MOCK_w0MRtXdOCzIUXghHcdU5WSrc3mWrGEox`): có 2 item từ 2 seller khác nhau (`c1d1ebb4745cc43cb6f05e9c8a705c9a` với `freight_value = 19.21` và `cac4c8e7b1ca6252d8f20b2fc1a2e4af` với `freight_value = 13.44`), cùng `shipping_limit_date = "2017-04-26 21:01:54"`. Vì `handed_to_carrier_at` (`2017-05-04 11:36:47`) > `shipping_limit_date` (`2017-04-26 21:01:54`), lỗi thuộc seller.
- **Kết luận & confidence**: `primary_issue = "late_delivery_seller"`, `case_status = "action_required"`, `confidence = 0.95`, `recommended_refund_brl = 32.65` (`19.21 + 13.44`), `responsible_parties` liệt kê đủ cả 2 `seller_id`, `resolution_actions = ["REFUND_FREIGHT_FEE", "LOG_SELLER_SLA_BREACH"]`. `verifier` trả `PASS`.

### 3.3 Một case ban đầu làm sai và cách sửa: `L3A_MOCK_045`

- **Lời khách**: `"I never received order 710f37eedfb2fb87e94a613ba119a086. Refund me now."`
- **Lỗi ban đầu**: Ở vòng thiết kế luật đầu tiên, tập từ khóa giao hàng chỉ gồm `"late"`, `"promised"`, `"arrived"`, `"deliver"`, `"package"` mà thiếu cụm `"never received"`. Do đó 4 case dạng `"I never received order ..."` (`L3A_MOCK_045`, `L3A_MOCK_073`, `L3A_MOCK_089`, `L3A_MOCK_095`) rơi vào nhánh chưa phân loại (suýt bị định tuyến nhầm sang kiểm tra thanh toán hoặc hạ cấp sai).
- **Cách kiểm chứng qua MCP và sửa**: Khi kiểm tra evidence qua MCP cho `L3A_MOCK_045`, `order-agent` (`get_order`, `ev_MOCK_LNMNNMC6XPbXkKAu9EpJ2QKWWFgQ0PpK`) cho thấy `order_status = "delivered"` và `shipment-agent` (`get_shipment`, `ev_MOCK_pfTlF7WbIbWVSl0dkhed-wSeP2Alhf7-`) xác nhận `shipment_id = "shp_9c2be591a9b5e0ad"` đã giao thành công lúc `2018-03-16 18:56:35`, sớm hơn nhiều so với ngày hẹn `2018-04-11 00:00:00`. `policy-agent` gọi `get_policy(topic="late_delivery")` (`ev_MOCK_ZkVCg4ZjFb6PU6CmsDKLqRHdA8WB_gQc`). Tôi bổ sung `"never received"` vào `DELIVERY_KEYWORDS` và đưa nhánh mặc định của đơn `delivered` (không phải khiếu nại thanh toán) đi qua `shipment-agent`.
- **Kết luận sau sửa & confidence**: `primary_issue = "unsupported_claim"`, `case_status = "no_action"`, `confidence = 0.95`, `recommended_refund_brl = 0.0`, `responsible_parties = [{"party_type": "customer", "party_id": null}]`, `resolution_actions = ["REJECT_UNSUPPORTED_CLAIM"]`.

## 4. Giới hạn

Bài là **mô phỏng**. Với mỗi phần mô phỏng, bảng dưới nêu một hệ quả cụ thể cho kết luận:

| Phần mô phỏng | Hệ quả cho kết luận |
|---|---|
| Dữ liệu theo cấu trúc Olist, có tình huống được tiêm thêm | Các quy tắc phát hiện `duplicate_charge`, `payment_mismatch`, `refund_failed` và xung đột nguồn được khớp trên kịch bản sạch do khóa học tiêm vào dữ liệu Olist 2016–2018; trong vận hành thật, một đơn hàng có thể đồng thời vừa giao trễ vừa hoàn tiền một phần hoặc có nhiều bản ghi refund/chargeback phức tạp hơn khiến luật rẽ nhánh hiện tại không đủ bao phủ. |
| Lời khiếu nại sinh từ mẫu câu | Bộ phân loại ý định sơ bộ bằng từ khóa tiếng Anh (`DELIVERY_KEYWORDS`, `PAYMENT_KEYWORDS`) đạt độ chính xác cao trên 100 mẫu câu tổng hợp, nhưng sẽ dễ định tuyến sai trước tin nhắn thực tế đa ngôn ngữ, sai chính tả, mỉa mai hoặc khiếu nại nhiều vấn đề cùng lúc nếu không có tầng phân loại ngôn ngữ tự nhiên (LLM có rule fallback). |
| Gateway chạy local, lỗi tiêm ngẫu nhiên theo `--fault-rate` | Lỗi 503 tiêm theo xác suất độc lập (i.i.d.) trên `127.0.0.1` không phản ánh lỗi tương quan theo cụm (correlated outage / cascading failure) hay độ trễ đuôi dài mạng thật; do đó kết luận "`max_attempts=3` che 100% lỗi ở `fault=0.05`" không suy rộng được sang sự cố sập dịch vụ kéo dài nhiều giây ngoài thực tế. |
| Chấm bằng scorer so với đáp án có sẵn | Điểm scorer tự động đo sự khớp theo schema, mã nghiệp vụ và công thức hoàn tiền xác định, chứ chưa đánh giá chất lượng giao tiếp với khách hàng, chi phí vận hành kiểm duyệt thủ công cho các case `needs_investigation`, hay tác động pháp lý/trải nghiệm khi từ chối khiếu nại `unsupported_claim` (ví dụ khách khai chưa nhận được hàng dù hãng vận chuyển báo đã giao). |

## 5. Ghi nhận hỗ trợ

- **AI đã dùng**: Sử dụng trợ lý AI lập trình (Antigravity) để hỗ trợ đọc cấu trúc repo, kiểm tra dữ liệu qua MCP server, thiết kế và rà soát cấu trúc multi-agent/verifier trong `src/student_agent/workflow.py`, đối chiếu công thức xác suất cho thí nghiệm độ bền, và chuẩn hóa trình bày `ARCHITECTURE.md` cùng báo cáo cá nhân. Toàn bộ code đã được kiểm thử qua `pytest -q`, `ruff check`, `day24 simulate`, 3 điều kiện thí nghiệm thực tế và `day24 verify --mssv 2A202603693`.
- **Tài liệu đã đọc**: `README.md`, `docs/GUIDE.md`, `docs/mock-server.md`, `docs/resilience.md`, `RUBRIC.md`, `RULES.md`, `SUBMISSION.md`, `CHECKPOINTS.md`, `contracts/schemas/l3a-output-v2.schema.json`, `contracts/schemas/trace-event-v1.schema.json`, `contracts/scoring/scoring-policy-v2.json`.
- **Người đã trao đổi**: Không trao đổi code hay số đo với học viên khác (làm bài cá nhân độc lập).

## 6. Bonus (nếu làm)

Không thực hiện phần bonus; tập trung hoàn thiện đầy đủ và chính xác 100% các yêu cầu bắt buộc của bài lab.
