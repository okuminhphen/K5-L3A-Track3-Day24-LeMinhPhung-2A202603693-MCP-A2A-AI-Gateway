# Architecture Record · Day 24 · Track 3

Tài liệu mô tả kiến trúc hệ multi-agent điều tra khiếu nại thương mại điện tử qua MCP Evidence Gateway (`src/student_agent/workflow.py`). Không ghi prompt bí mật, chuỗi suy luận nội bộ (chain-of-thought) hay khóa API.

## 1. System overview

Luồng xử lý từng case đi từ file đầu vào `inputs/<case_id>.json` qua `day24 run` (CLI), tới hàm `solve_case(case, gateway, trace)` với `coordinator` điều phối các specialist agent, truy vấn dữ liệu độc quyền qua `ResilientGateway` → MCP Evidence Gateway, kiểm chéo qua `verifier`, rồi ghi kết quả chuẩn schema vào `outputs/<case_id>.json` và sự kiện quan sát được vào `traces/trace.jsonl`.

```mermaid
flowchart TB
    IN[/"inputs/<case_id>.json"/] --> CLI["day24 run (CLI)<br/>emit case_received / case_finalized"]
    CLI --> COORD["Coordinator<br/>phân loại ý định sơ bộ, giao việc, ghép kết quả"]
    COORD -- "task_assigned" --> ORD["order-agent"]
    COORD -- "task_assigned" --> PAY["payment-agent"]
    COORD -- "task_assigned" --> SHP["shipment-agent"]
    COORD -- "task_assigned" --> REF["refund-agent"]
    COORD -- "task_assigned" --> POL["policy-agent"]

    ORD & PAY & SHP & REF & POL -- "gateway.call()" --> RG["ResilientGateway<br/>idempotency · bounded retry · timeout"]
    RG -- "MCP / Streamable HTTP" --> MCP["MCP Evidence Gateway<br/>(Bearer MCP_API_KEY)"]

    ORD & PAY & SHP & REF & POL -- "handoff + evidence_ref" --> COORD
    COORD -- "output nháp + known_entities" --> VER["Verifier<br/>kiểm 7 invariant (không gọi tool)"]
    VER -- "verification_completed" --> TRACE[/"traces/trace.jsonl"/]
    VER --> OUT[/"outputs/<case_id>.json"/]
```

Nguyên tắc cốt lõi:
- Lời khiếu nại của khách hàng chỉ dùng để định tuyến điều tra sơ bộ, không bao giờ được tin làm sự thật.
- Mọi dữ liệu nghiệp vụ đều lấy qua `ResilientGateway` (MCP); code học viên không bao giờ đọc file dữ liệu của server.
- Mọi kết luận tài chính và trách nhiệm phải bám đúng chính sách trả về từ `get_policy(topic)` và trích dẫn đúng `evidence_ref` thuộc phạm vi `case_id`.

## 2. Agent ownership

Mỗi actor có phạm vi trách nhiệm và quyền gọi MCP tool tách biệt (principle of least privilege):

| Actor | Tool được phép gọi | Input | Trách nhiệm | Output / Handoff |
| --- | --- | --- | --- | --- |
| `coordinator` | Không gọi MCP tool | `case` (`case_id`, `referenced_order_ids`, `customer_message`), kết quả handoff từ các specialist | Trích `order_id` từ `referenced_order_ids`; phân loại ý định sơ bộ bằng luật từ khóa (`delivery`, `payment`, `refund`, `generic`); giao việc theo trạng thái đơn (`task_assigned`); tổng hợp kết luận, số tiền hoàn, bên chịu trách nhiệm và `data_conflicts` | Output nháp (`day24-l3a-output-v2`) và tập `known_entities` gửi tới `verifier` |
| `order-agent` | `get_order`, `get_order_items` | `case_id`, `order_id` | Xác minh đơn hàng có tồn tại không (`found`), đọc `order_status` (`canceled`, `unavailable`, `delivered`), lấy danh sách item (`item_id`, `seller_id`, `price`, `freight_value`, `shipping_limit_date`) khi cần | `handoff`: `ORDER_FOUND` / `ORDER_NOT_FOUND`, `ITEMS_FOUND` / `ITEMS_EMPTY` + `evidence_ref` |
| `payment-agent` | `get_payments` | `case_id`, `order_id` | Lấy danh sách thanh toán đã capture (`status == "captured"`), phát hiện trừ trùng (`duplicate_charge`: cùng `authorization_id` và cùng `payment_value`), tính tổng đã thu để so với tổng `price + freight_value` | `handoff`: `PAYMENTS_RETRIEVED` + danh sách payment + `evidence_ref` |
| `shipment-agent` | `get_shipment` | `case_id`, `order_id` | Lấy dữ liệu vận chuyển (`shipment_id`, `carrier_id`, `handed_to_carrier_at`, `estimated_delivery_date`, `delivered_at`) để xác định đơn giao trễ hay đúng hạn và phát hiện xung đột ngày giao | `handoff`: `SHIPMENT_FOUND` / `SHIPMENT_NOT_FOUND` + `evidence_ref` |
| `refund-agent` | `get_refunds` | `case_id`, `order_id` | Kiểm tra bản ghi hoàn tiền hiện có (`refund_id`, `status`: `pending` / `failed`, `amount`, `expected_by`, `payment_reference`) cho các đơn đã hủy | `handoff`: `REFUNDS_FOUND` / `NO_REFUNDS` + `evidence_ref` |
| `policy-agent` | `get_policy` | `case_id`, `topic` (`refund`, `refund_sla`, `payments`, `late_delivery`, `data_sources`) | Truy vấn chính sách nghiệp vụ và quy tắc chọn nguồn tin cậy khi có xung đột; ghi nhận sự kiện `policy_decided` | `handoff`: `POLICY_<TOPIC>_APPLIED` + `evidence_ref` |
| `verifier` | Không gọi MCP tool | Output nháp, `_TraceHelper` (`received_refs`, `consumed_refs`), `known_entities` | Kiểm tra chéo 7 invariant về số tiền, trạng thái, ownership của `evidence_ref`, phạm vi entity, confidence; hạ cấp về `insufficient_evidence` nếu vi phạm | Output cuối cùng + sự kiện `verification_completed` (`PASS` hoặc `DOWNGRADED_<REASON>`) |

Các tool `get_customer`, `get_product`, `get_seller` không được gọi cho 11 loại vấn đề hiện tại nhằm tối ưu độ chính xác evidence (tránh trích dẫn domain ngoài phạm vi cần thiết).

## 3. Giao tiếp giữa các agent

- **Message envelope & correlation**: Mọi bước giao việc và bàn giao đều gắn chặt theo `case_id`. `coordinator` truyền `(cid, order_id, gateway, trace_helper)` cho specialist; specialist trả về tuple `(domain_data, evidence_ref)` dạng dữ liệu cấu trúc trong bộ nhớ, đồng thời emit bộ sự kiện quan sát được theo đúng trình tự:
  1. `coordinator` → `task_assigned(target=<agent>, decision_code=<ACTION>)`
  2. `<agent>` → `tool_result_consumed(actor=<agent>, tool_name=<tool>, evidence_refs=[ref])`
  3. (Nếu là `policy-agent`) → `policy_decided(actor="policy-agent", decision_code=<POLICY_CODE>, evidence_refs=[ref])`
  4. `<agent>` → `handoff(actor=<agent>, target="coordinator", decision_code=<RESULT_CODE>)`
- **Điều kiện handoff và định tuyến**:
  - `order-agent` trả `ORDER_NOT_FOUND` (`found == false`) → dừng ngay, không gọi thêm tool khác, kết luận `insufficient_evidence`.
  - `order_status == "canceled"` → giao `refund-agent`; nếu `REFUNDS_FOUND` thì phân nhánh `refund_failed` / `refund_pending` + `policy-agent(refund_sla)`; nếu `NO_REFUNDS` thì giao `payment-agent` + `policy-agent(refund)` → `canceled_order_paid`.
  - `order_status == "unavailable"` → giao `order-agent` (lấy items, chấp nhận `items: []`) + `payment-agent` + `policy-agent(refund)` → `unavailable_order_paid`.
  - `order_status == "delivered"` và ý định là `payment` → giao `payment-agent`; nếu phát hiện trùng `(authorization_id, payment_value)` thì kết luận ngay `duplicate_charge` + `policy-agent(payments)`; ngược lại gọi thêm `order-agent` lấy items để so tổng capture với `price + freight_value` → `payment_mismatch` hoặc `valid_split_payment`.
  - `order_status == "delivered"` và ý định là `delivery` (hoặc mặc định) → giao `shipment-agent`; nếu `order.order_delivered_customer_date != shipment.delivered_at` thì gọi `policy-agent(data_sources)` và ghi `data_conflicts`; so ngày lịch `delivered_at.date() > estimated_delivery_date.date()`: đúng hạn → `unsupported_claim`; trễ → gọi `order-agent` lấy items, so timestamp đầy đủ (ngày + giờ) `handed_to_carrier_at > max(shipping_limit_date)` → `late_delivery_seller` hoặc `late_delivery_logistics`.
- **Timeout và chống vòng lặp**: Đồ thị điều phối là DAG hữu hạn, không có cạnh quay lui giữa các specialist; mỗi case gọi tối đa 5 tool theo thứ tự xác định. Mỗi lời gọi MCP bị giới hạn `call_timeout = 60.0s` và `max_attempts = 3` tại `ResilientGateway`.
- **Giới hạn trace**: Chỉ ghi `event_type`, `actor`, `target`, `decision_code`, `tool_name`, `evidence_refs`; tuyệt đối không ghi prompt, nội dung lời khách hay chain-of-thought.

## 4. Evidence lifecycle

1. **Xác thực hợp đồng MCP**: `EvidenceGateway.call()` tự động validate mọi phản hồi từ server theo `contracts/schemas/mcp-evidence-response-v1.schema.json`. Phản hồi sai schema ném `ValueError`, được phân loại thành `ErrorKind.INVALID_RESPONSE` (không retry).
2. **Idempotency & cô lập theo case**: `ResilientGateway` sinh khóa `idempotency_key(case_id, tool_name, arguments)` bằng SHA-256. Vì `case_id` nằm trong khóa và CLI gọi `gateway.forget_case(case_id)` trong khối `finally` sau mỗi case, evidence không bao giờ bị tái sử dụng chéo case.
3. **Ghi nhận tiêu thụ (`tool_result_consumed`)**: Ngay khi specialist nhận evidence hợp lệ, `_TraceHelper.consumed()` lưu `evidence_ref` vào `received_refs` và `consumed_refs`, đồng thời ghi sự kiện `tool_result_consumed` gắn `actor`, `tool_name` và `[evidence_ref]`.
4. **Ánh xạ vào output**: `coordinator` chỉ đưa các `evidence_ref` trực tiếp hỗ trợ kết luận vào `output["evidence_refs"]` (loại trùng, giới hạn ≤ 30 ref). Bằng chứng vắng mặt (`data.found == false`) vẫn có `evidence_ref` hợp lệ và được trích dẫn cho `insufficient_evidence`.
5. **Kiểm tra trước finalize**: `verifier` xác nhận 100% ref trong `output["evidence_refs"]` thuộc `received_refs` và `consumed_refs` của chính case đang xử lý.

## 5. Failure policy

| Failure | Retry? | Fallback | Trace event / code |
| --- | --- | --- | --- |
| MCP timeout / 5xx / 429 (`503 service unavailable, try again`) | Có: tối đa 3 lần (`max_attempts=3`), exponential backoff (`base_delay=0.5s`, `max_delay=8.0s`) + jitter ±25%, `call_timeout=60s` (`resilience.py`) | Hết lần retry thì `GatewayError(transient)` nổi lên CLI; CLI ghi output `insufficient_evidence` / `needs_investigation`, `confidence=0.2`, hoàn `0 BRL`, không bịa ref (`fallback.py`) | `verification_completed`, `FALLBACK_TOOL_TRANSIENT` |
| Entity `found=false` trong evidence hợp lệ | Không (đây là dữ liệu hợp lệ chứng minh sự vắng mặt) | `order-agent` handoff `ORDER_NOT_FOUND`; kết luận `insufficient_evidence`, `confidence=0.2`, trích dẫn chính `evidence_ref` đó | `handoff` (`ORDER_NOT_FOUND`), `verification_completed` (`PASS`) |
| Lỗi `not_found` / `invalid_request` (ví dụ `outside the scope of case`) | Không: cache âm theo idempotency key (`PERMANENT_KINDS`) | `GatewayError` → CLI ghi fallback `insufficient_evidence` | `verification_completed`, `FALLBACK_TOOL_NOT_FOUND` hoặc `FALLBACK_TOOL_INVALID_REQUEST` |
| Response sai evidence contract | Không (`ErrorKind.INVALID_RESPONSE`) | Không dùng dữ liệu lỗi; fallback `insufficient_evidence` | `verification_completed`, `FALLBACK_TOOL_INVALID_RESPONSE` |
| LLM lỗi / timeout / JSON hỏng | Failover qua provider kế tiếp, circuit breaker (`llm_gateway.py`) | Rule fallback bắt buộc (`_classify_intent` thuần luật; hệ hiện tại chạy `LLM_PROVIDER=` rules-only xác định) | Không trace prompt/output LLM |
| Source conflict (`order.order_delivered_customer_date` ≠ `shipment.delivered_at`) | Không phải lỗi mạng | Gọi `policy-agent` với `get_policy(topic="data_sources")`; chọn `shipment` là nguồn thẩm quyền (`selected_source="shipment"`); ghi bản ghi xung đột vào `output["data_conflicts"]` | `policy_decided` (`RESOLVE_DELIVERY_DATE_CONFLICT`) |
| Invalid specialist result / vi phạm invariant ở `verifier` | Không tự ý sửa số liệu cho đẹp | `verifier` hạ cấp kết luận về `primary_issue="insufficient_evidence"`, `case_status="needs_investigation"`, `confidence=0.2`, `recommended_refund_brl=0.0`, `resolution_actions=["ESCALATE_TO_MANUAL_REVIEW"]`, chỉ giữ lại ref hợp lệ | `verification_completed`, `DOWNGRADED_<VIOLATION_CODE>` |

Kiểm thử offline: `day24 simulate` và `pytest -q` (chi tiết tại `docs/resilience.md`).

## 6. Verification invariants

Trước khi trả kết quả về CLI để validate JSON Schema và ghi file, `verifier` (`_verify_output` trong `workflow.py`) kiểm tra bắt buộc 7 bất biến:

1. **Money totals**: `abs(round(recommended_refund_brl, 2) - round(sum(line.amount_brl), 2)) <= 0.01`.
2. **Status / refund / action consistency**:
   - `case_status == "no_action"` ⇒ `recommended_refund_brl == 0`.
   - `case_status == "action_required"` ⇒ `resolution_actions` không rỗng.
   - `resolution_actions` và `evidence_refs` được khử trùng lặp.
3. **Insufficient evidence discipline**: `primary_issue == "insufficient_evidence"` ⇒ `recommended_refund_brl == 0` và `confidence <= 0.5`.
4. **Confidence bounds**: `0.0 <= confidence <= 1.0`.
5. **Evidence ownership**: `output["evidence_refs"]` không rỗng và mọi ref đều nằm trong `th.received_refs` (thực sự nhận từ MCP gateway trong chính case này).
6. **Evidence-to-trace linkage**: mọi ref trong `output["evidence_refs"]` đều đã được ghi qua sự kiện `tool_result_consumed` (`th.consumed_refs`).
7. **Entity scope**: mọi ID trong `affected_entities` (`order_ids`, `item_ids`, `seller_ids`, `payment_references`, `shipment_ids`) đều khớp với tập `known_entities` thu thập từ evidence của chính case này (không chấp nhận entity đoán hoặc entity từ case khác).

Sau khi `solve_case` trả về, CLI tiếp tục kiểm tra schema đầy đủ bằng `Contracts.validate_output` (`l3a-output-v2.schema.json`) và kiểm khớp `case_id`.

## 7. Reproducibility

- **Môi trường & Python**: Python 3.12.2, cài đặt editable trong `.venv` riêng (`pip install -e ".[dev]"`), các ràng buộc phiên bản nằm trong `pyproject.toml` (`httpx2>=2,<3`, `jsonschema[format]>=4.25,<5`, `mcp>=2,<3`, `python-dotenv>=1.1,<2`, `pytest>=8.4,<9`, `ruff>=0.12,<1`).
- **Cấu hình model & suy luận**: `LLM_PROVIDER=` (trống — chạy thuần luật xác định, không gọi LLM ngoài, không phụ thuộc nhiệt độ hay tính ngẫu nhiên của LLM).
- **Concurrency & retry**: `day24 run` xử lý tuần tự 100 case (`concurrency = 1` ở mức case), mỗi lời gọi MCP tuân theo `RetryPolicy(max_attempts=3, base_delay=0.5, max_delay=8.0, jitter=0.25, call_timeout=60.0)`. Backoff jitter dùng `random.Random()` chuẩn của `ResilientGateway`; lỗi tiêm trong thí nghiệm dùng `--fault-rate` của `day24 mock-server`.
- **Tài nguyên**: Chạy hoàn toàn trên CPU (~5–10 giây cho 100 case ở `fault=0`, ~1–1.5 phút ở `fault=0.2` do backoff retry), không cần GPU.
- **Lệnh tái lập đầy đủ**:
  ```powershell
  .\.venv\Scripts\pytest.exe -q
  .\.venv\Scripts\day24.exe simulate
  .\.venv\Scripts\day24.exe mock-server            # terminal 1 (không --fault-rate cho bản nộp cuối)
  .\.venv\Scripts\day24.exe run --note "final"     # terminal 2
  .\.venv\Scripts\day24.exe validate
  .\.venv\Scripts\day24.exe package
  .\.venv\Scripts\day24.exe verify --mssv 2A202603693
  ```
- **Bảo mật**: `MCP_API_KEY` đặt trong `.env` (bị chặn bởi `.gitignore`, không commit vào repo và không ghi trong tài liệu/trace).
