# CAN Bus Load & Message Timing Analyzer

Excel / CSV / DBC(CANdb++) 파일을 **여러 개 한 번에** 입력해서 CAN·CAN FD 버스 부하율과
메시지별 최악 응답시간(WCRT)을 계산하고 Excel 리포트로 만들어 주는 툴입니다.
CAN(raw), **CANopen**, **SAE J1939** 메시지가 한 버스에 섞여 있어도 계산합니다.

- Python 3.8+ / 필요한 패키지: `openpyxl` (`pip install -r requirements.txt`)
- 외부 DBC 라이브러리 없이 동작 (자체 DBC 파서)

## 빠른 시작

```bash
# 1) 입력 템플릿 생성 (이미 templates/CAN_BusLoad_Template.xlsx 로 포함되어 있음)
python can_busload.py template -o MyBus.xlsx

# 2) 분석 - 파일 여러 개, 폴더, 와일드카드 모두 가능
python can_busload.py analyze MyBus.xlsx powertrain.dbc@CAN1 canopen_nodes.dbc@CAN1 -o report.xlsx

# 예제 실행 (CANopen DBC + J1939 DBC + CSV 를 한 버스 CAN1 으로 합산)
python can_busload.py analyze examples/j1939_powertrain.dbc@CAN1 examples/canopen_io.dbc@CAN1 \
       examples/extra_nodes.csv -o examples/example_report.xlsx
```

Windows 에서는 `can_busload.bat` 위에 Excel/DBC 파일들을 **드래그 & 드롭**하면 첫 번째 파일 옆에
`busload_report_<날짜시간>.xlsx` 가 생성됩니다.

콘솔 출력 예:

```
Bus    kbit/s   msgs  load min  load max  misses    maxWCRT  status
CAN1      250     23    38.00%    46.18%       0   14.900ms  OK
      by protocol: CANopen 21.22%, J1939 24.96%
```

## 입력

| 형식 | 내용 |
|---|---|
| `.xlsx/.xlsm` | `Messages` 시트 (메시지 표) + 선택적으로 `Buses` 시트 (버스별 비트레이트). 템플릿 참고 |
| `.csv` | `Messages` 시트와 같은 열 구성 (`,` `;` 탭 자동 인식) |
| `.xls` | pandas + xlrd 가 설치된 경우만 |
| `.dbc` | `BO_` 메시지 + 속성 `GenMsgCycleTime`, `GenMsgSendType`, `GenMsgDelayTime`, `VFrameFormat`(J1939PG / *_FD), `CANFD_BRS`, 네트워크 속성 `Baudrate`, `ProtocolType`(J1939 / CANopen) |

**버스 지정**
- Excel/CSV: `Bus` 열. 비어 있으면 파일 이름(확장자 제외)이 버스 이름.
- DBC: 파일 이름이 버스 이름. `file.dbc@CAN1` 처럼 `@버스명` 을 붙이면 해당 버스로 지정.
- 같은 버스 이름의 메시지는 파일이 달라도 하나의 버스로 합산됩니다. `--bus CAN1` 은 모든 입력을 한 버스로 합칩니다.

**비트레이트 우선순위**: `--bitrate` 옵션 > Excel `Buses` 시트 / DBC `Baudrate` 속성 > 기본값 500 kbit/s.
`--bitrate 250k`(전체), `--bitrate CAN2=1M`(특정 버스), CAN FD 는 `--data-bitrate CAN2=2M`.

### Messages 열 (템플릿 헤더에 마우스를 올리면 설명이 나옵니다)

| 열 | 설명 |
|---|---|
| Enable | Y/N (N 이면 제외) |
| Bus / Protocol / Message Name | Protocol: `CAN`, `CANopen`, `J1939` (비우면 자동 판단) |
| CAN ID (hex) | 16진수 (`100`, `0x100`, `18FEF100`). 10진수는 `d:256` 또는 `--id-decimal` |
| ID Format | `STD` / `EXT` (비우면 ID 크기로 판단, J1939 는 EXT) |
| CANopen Object, Node ID | `TPDO1`+Node 5 → COB-ID 0x185 자동 계산. NMT, SYNC, EMCY, TIME, TPDO1-4, RPDO1-4, TSDO, RSDO, HEARTBEAT, LSS |
| J1939 Priority, PGN (hex), Source Address, Destination Address | ID 자동 생성 (PDU1 은 DA 사용, 비우면 0xFF) |
| Payload (bytes) | Classic 0-8, FD 0-64 (유효 길이로 올림). CANopen 은 비우면 Object 기본값 |
| CAN FD, BRS | CAN FD 프레임 / Bit-rate switch |
| Send Type | `Cyclic`, `Event`, `CyclicAndEvent` |
| Period (ms), Min Interval (ms) | Event 는 Min Interval(Inhibit time)을 주기로 보고 최악 부하 계산. 없으면 부하에서 제외(블로킹만 반영) |
| Jitter (ms), Deadline (ms) | 응답시간 분석용 (Deadline 기본 = 주기) |
| Transmitter | 송신 ECU (ECU 별 부하 집계) |
| Frame Bits Override | 프레임 비트 수 직접 지정 (예: 인포그래픽처럼 130) |

첫 칸이 `#` 으로 시작하는 행은 주석입니다.

## 계산 방법

**버스 부하**

```
Bus Load (%) = Σ FrameBits_i / (BitRate × Period_i) × 100
```

Classic CAN 프레임 비트 (Davis et al. 2007):
`FrameBits = g + 8n + 13 + ⌊(g + 8n − 1)/4⌋`, g = 34(11-bit) / 54(29-bit), 마지막 항 = 최악 Bit stuffing,
13 = CRC delimiter·ACK·EOF·IFS(3).

| 프레임 | Stuffing 없음 (Load min) | 최악 Stuffing (Load max) |
|---|---|---|
| 11-bit, 8 byte | 111 bit | 135 bit |
| 29-bit, 8 byte | 131 bit | 160 bit |

인포그래픽의 "≈130 bit" 는 이 사이 값입니다. 템플릿의 `DEMO` 버스(130 bit 고정)는 인포그래픽과 같은 **4.16 %** 가 나옵니다.

CAN FD: Arbitration 구간(SOF~BRS)과 꼬리(CRC delimiter~IFS)는 Nominal 비트레이트, ESI~CRC 구간은 Data 비트레이트(BRS 시)로
시간을 계산하고, Stuff count + CRC17/21 + 고정 stuff bit 를 포함합니다.

**J1939 Transport Protocol**: Classic CAN 에서 8 byte 를 넘는 PG 는 실제 버스에 나가는 프레임으로 분해합니다.
DA=0xFF → `TP.CM_BAM + N×TP.DT`, 특정 DA → `RTS + CTS + N×DT + EndOfMsgAck` (N = ⌈bytes/7⌉, 우선순위 7).
BAM 의 DT 간격(50 ms) 대비 주기가 짧으면 경고합니다. `--no-tp` 로 끌 수 있습니다.

**응답시간 (WCRT)** — Davis, Burns, Bril, Lukkien 2007 *"CAN schedulability analysis: Refuted, revisited and revised"*

```
B_m    = 하위 우선순위 프레임의 최대 전송시간 (non-preemptive blocking)
w_m(q) = B_m + q·C_m + Σ_{k∈hp(m)} ⌈(w_m(q) + J_k + τ_bit) / T_k⌉ · C_k
R_m    = max_q ( J_m + w_m(q) − q·T_m + C_m ),  q = 0 .. Q_m−1 (busy period 내 인스턴스)
```

- 우선순위 = 중재 순서. 11-bit(CANopen)와 29-bit(J1939) 혼합 시 Base ID 11 bit 를 먼저 비교하고, 같으면 Standard 프레임이 이깁니다.
- `R ≤ Deadline` → OK, 초과 → MISS, 상위 우선순위 부하 ≥ 100 % → UNBOUNDED.
- 인포그래픽의 Key takeaway 처럼 **부하율이 낮아도 낮은 우선순위 메시지는 Deadline 을 놓칠 수 있으므로** `Timing` 시트를 같이 보세요.

## 리포트 (xlsx)

| 시트 | 내용 |
|---|---|
| Summary | 버스별 비트레이트, 메시지 수, Load min/max, 판정(OK/WARN/NG), 프로토콜별 부하, 차트 |
| Messages | 메시지별 ID·프로토콜 해석(COB-ID 의미, PGN/SA/DA)·비트 수·전송시간·부하 |
| Timing | 우선순위 순 C, T, J, D, Blocking, WCRT, Slack, R/D, 판정 |
| Top Load | 부하 기여도 상위 20 (누적 %) — 부하가 30 % → 85 % 로 오를 때 먼저 볼 메시지 |
| By ECU | 송신 ECU 별 부하 |
| Issues | ID 충돌, 중복 정의, 주기 없는 Event, 파싱 오류 등 |

판정: Load max ≥ Limit(기본 70 %) 또는 Deadline miss → `NG`, ≥ Warn(기본 50 %) → `WARN`.
`Buses` 시트의 Warn/Limit 열 또는 `--warn`, `--limit` 으로 변경. `--fail-on-ng` 는 NG 시 종료코드 1 (CI 용), `--json` 은 결과 JSON 출력.

**중복/충돌 처리**: 같은 버스에서 같은 ID 가 여러 파일에 동일하게(길이·주기) 정의되어 있으면 한 번만 계산하고 경고,
정의가 다르면 ID 충돌 오류로 표시하고 둘 다 계산합니다 (`--keep-duplicates` 로 모두 계산).

## 한계 / 가정

- Error frame·재전송, 컨트롤러 내부 큐잉(FIFO, TX buffer 우선순위 역전)은 모델링하지 않습니다.
- Load max 는 최악 Bit stuffing 기준이라 실측(CANoe/CANalyzer) 보다 약간 높게 나오는 것이 정상입니다.
- 주기 없는 Event 메시지(SDO 등)는 부하에서 빠지므로 Min Interval 을 넣어 최악 조건을 확인하세요.

## 테스트

```bash
python -m pytest tests     # 또는 python -m unittest discover tests
```
