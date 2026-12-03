"""Generate the Excel input template (Instructions / Buses / Messages)."""
from __future__ import annotations

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from .protocols import CANOPEN_OBJECTS

THIN = Side(style="thin", color="BFBFBF")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
GROUP_COLORS = {"common": "1F3864", "canopen": "548235", "j1939": "C55A11",
                "frame": "2F5597", "timing": "7030A0", "misc": "595959"}

# (header, group, width, korean help)
MSG_COLUMNS = [
    ("Enable", "common", 7, "Y/N. N 이면 계산에서 제외 (기본 Y)"),
    ("Bus", "common", 10, "버스 이름. 'Buses' 시트의 Bus 와 일치해야 비트레이트가 적용됨.\n비우면 파일 이름이 버스 이름"),
    ("Protocol", "common", 10, "CAN / CANopen / J1939.\n비우면 CANopen Object 또는 PGN 입력 여부로 자동 판단"),
    ("Message Name", "common", 24, "메시지 이름 (필수 아님: CANopen 은 자동 생성)"),
    ("CAN ID (hex)", "common", 13, "CAN ID. 16진수 (0x 생략 가능, 예: 100, 0x18FEF100).\n"
     "10진수는 d:256 처럼 입력.\nCANopen/J1939 는 비워두면 Object/Node 또는 Priority/PGN/SA 로 자동 계산"),
    ("ID Format", "common", 9, "STD(11-bit) / EXT(29-bit). 비우면 ID > 0x7FF 이면 EXT, J1939 는 항상 EXT"),
    ("CANopen Object", "canopen", 13, "NMT, SYNC, EMCY, TIME, TPDO1~4, RPDO1~4, TSDO, RSDO, HEARTBEAT, LSS_*\n"
     "COB-ID = 기본 ID + Node ID (CiA 301 Pre-defined connection set)"),
    ("Node ID", "canopen", 8, "CANopen Node ID 1~127 (10진수)"),
    ("J1939 Priority", "j1939", 9, "0~7 (기본 6)"),
    ("PGN (hex)", "j1939", 10, "PGN 16진수 (예: F004, FEF1). PDU1(PF<0xF0)은 Destination Address 사용"),
    ("Source Address", "j1939", 9, "SA 16진수 (예: 00, 0x03)"),
    ("Destination Address", "j1939", 11, "PDU1 의 DA 16진수 (비우면 0xFF Global)"),
    ("Payload (bytes)", "frame", 9, "데이터 바이트 수. Classic 0~8, CAN FD 0~64.\n"
     "J1939 Classic 에서 8 초과 시 TP(BAM 또는 RTS/CTS) 프레임으로 자동 분해.\n"
     "CANopen 비우면 Object 기본값 (Heartbeat 1, SYNC 0, ...)"),
    ("CAN FD", "frame", 7, "Y = CAN FD 프레임"),
    ("BRS", "frame", 6, "CAN FD Bit Rate Switch (기본 Y). Buses 시트에 Data Bitrate 필요"),
    ("Send Type", "timing", 14, "Cyclic / Event / CyclicAndEvent.\n비우면 Period 있으면 Cyclic, 없으면 Event"),
    ("Period (ms)", "timing", 9, "주기 (ms). Cyclic 필수"),
    ("Min Interval (ms)", "timing", 10, "Event 메시지 최소 송신 간격 / Inhibit time (ms).\n"
     "Event 의 부하는 이 값을 주기로 보고 최악 조건 계산. 없으면 부하에서 제외"),
    ("Jitter (ms)", "timing", 8, "송신 Jitter (ms), 응답시간 분석에 사용 (기본 0)"),
    ("Deadline (ms)", "timing", 9, "Deadline (ms). 비우면 주기 = Deadline"),
    ("Transmitter", "misc", 12, "송신 ECU/노드 (ECU 별 부하 집계에 사용)"),
    ("Frame Bits Override", "misc", 10, "프레임 비트 수를 직접 지정 (예: 130). 비우면 자동 계산\n"
     "(Classic 11-bit/8B: 111~135 bit, 29-bit/8B: 131~160 bit)"),
    ("Comment", "misc", 30, "메모"),
]

BUS_COLUMNS = [
    ("Bus", 12, "버스 이름"),
    ("Bitrate (kbps)", 12, "Nominal (Arbitration) 비트레이트 kbit/s (예: 125, 250, 500, 1000)"),
    ("Data Bitrate (kbps)", 13, "CAN FD Data phase 비트레이트 kbit/s (예: 2000). Classic 버스는 비움"),
    ("Warn (%)", 9, "이 부하율 이상이면 WARN (기본 50)"),
    ("Limit (%)", 9, "이 부하율 이상이면 NG (기본 70)"),
    ("Description", 40, "설명"),
]

BUS_EXAMPLES = [
    ["CAN1", 250, None, 50, 70, "CANopen + J1939 혼합 버스 예시"],
    ["CAN2", 500, 2000, 50, 70, "CAN FD 버스 예시"],
    ["DEMO", 500, None, 50, 70, "인포그래픽 예제 (130 bit 고정 → 4.16 %)"],
]

# Enable,Bus,Protocol,Name,ID,Fmt,COobj,Node,Prio,PGN,SA,DA,Payload,FD,BRS,SendType,Period,MinInt,Jitter,Deadline,Tx,Bits,Comment
MSG_EXAMPLES = [
    ["Y", "CAN1", "CANopen", "NMT_Command", None, None, "NMT", None, None, None, None, None, None, None, None, "Event", None, 1000, None, None, "Master", None, "NMT 명령 (최소 1 s 간격 가정)"],
    ["Y", "CAN1", "CANopen", "SYNC", None, None, "SYNC", None, None, None, None, None, None, None, None, "Cyclic", 10, None, None, None, "Master", None, "SYNC 10 ms (0x1006)"],
    ["Y", "CAN1", "CANopen", "Motor_TPDO1", None, None, "TPDO1", 5, None, None, None, None, 8, None, None, "Cyclic", 10, None, 0.5, None, "Drive5", None, "동기 TPDO"],
    ["Y", "CAN1", "CANopen", "Motor_TPDO2", None, None, "TPDO2", 5, None, None, None, None, 6, None, None, "Cyclic", 50, None, None, None, "Drive5", None, ""],
    ["Y", "CAN1", "CANopen", "Motor_RPDO1", None, None, "RPDO1", 5, None, None, None, None, 8, None, None, "Cyclic", 10, None, None, None, "Master", None, "Master → Drive5"],
    ["Y", "CAN1", "CANopen", "Motor_EMCY", None, None, "EMCY", 5, None, None, None, None, None, None, None, "Event", None, 100, None, None, "Drive5", None, "Inhibit time 100 ms"],
    ["Y", "CAN1", "CANopen", "Motor_HB", None, None, "HEARTBEAT", 5, None, None, None, None, None, None, None, "Cyclic", 100, None, None, None, "Drive5", None, "0x1017"],
    ["Y", "CAN1", "CANopen", "Master_HB", None, None, "HEARTBEAT", 1, None, None, None, None, None, None, None, "Cyclic", 100, None, None, None, "Master", None, ""],
    ["Y", "CAN1", "CANopen", "Motor_SDO_Req", None, None, "RSDO", 5, None, None, None, None, None, None, None, "Event", None, None, None, None, "Master", None, "간격 없음 → 부하 제외, Blocking 만 고려"],
    ["Y", "CAN1", "J1939", "EEC1", None, None, None, None, 3, "F004", "00", None, 8, None, None, "Cyclic", 10, None, None, None, "Engine", None, "Electronic Engine Controller 1"],
    ["Y", "CAN1", "J1939", "ETC1", None, None, None, None, 3, "F002", "03", None, 8, None, None, "Cyclic", 10, None, None, None, "Trans", None, ""],
    ["Y", "CAN1", "J1939", "TSC1_Eng", None, None, None, None, 3, "0000", "03", "00", 8, None, None, "Cyclic", 10, None, None, None, "Trans", None, "PDU1 (DA=0x00)"],
    ["Y", "CAN1", "J1939", "CCVS1", None, None, None, None, 6, "FEF1", "00", None, 8, None, None, "Cyclic", 100, None, None, None, "Engine", None, ""],
    ["Y", "CAN1", "J1939", "ET1", "0x18FEEE00", None, None, None, None, None, None, None, 8, None, None, "Cyclic", 1000, None, None, None, "Engine", None, "ID 직접 입력도 가능"],
    ["Y", "CAN1", "J1939", "DM1", None, None, None, None, 6, "FECA", "00", None, 20, None, None, "Cyclic", 1000, None, None, None, "Engine", None, "20 B → TP.BAM 1 + DT 3 프레임"],
    ["Y", "CAN1", "J1939", "Request", None, None, None, None, 6, "EA00", "03", "00", 3, None, None, "Event", None, 100, None, None, "Trans", None, ""],
    ["Y", "CAN2", "CAN", "FD_Status", "0x123", "STD", None, None, None, None, None, None, 64, "Y", "Y", "Cyclic", 10, None, None, None, "ECU_A", None, "CAN FD 64 B + BRS"],
    ["Y", "CAN2", "CAN", "FD_Diag", "18DAF110", "EXT", None, None, None, None, None, None, 32, "Y", "Y", "CyclicAndEvent", 100, 20, None, None, "ECU_B", None, ""],
    ["Y", "CAN2", "CAN", "Classic_Msg", "0x456", "STD", None, None, None, None, None, None, 8, None, None, "Cyclic", 50, None, None, None, "ECU_A", None, ""],
    ["Y", "DEMO", "CAN", "Message1", "0x100", "STD", None, None, None, None, None, None, 8, None, None, "Cyclic", 10, None, None, None, "", 130, "인포그래픽: 2.60 %"],
    ["Y", "DEMO", "CAN", "Message2", "0x200", "STD", None, None, None, None, None, None, 8, None, None, "Cyclic", 20, None, None, None, "", 130, "인포그래픽: 1.30 %"],
    ["Y", "DEMO", "CAN", "Message3", "0x300", "STD", None, None, None, None, None, None, 8, None, None, "Cyclic", 100, None, None, None, "", 130, "인포그래픽: 0.26 %"],
]

INSTRUCTIONS = [
    ("CAN Bus Load 입력 템플릿", "title"),
    ("", None),
    ("1. 'Buses' 시트에 버스별 비트레이트를 입력합니다 (kbit/s). CAN FD 버스는 Data Bitrate 도 입력.", None),
    ("2. 'Messages' 시트에 메시지를 한 줄에 하나씩 입력합니다. 예제 행은 삭제하거나 Enable=N 으로 두세요.", None),
    ("   - 첫 칸이 '#' 으로 시작하는 행은 주석으로 무시됩니다.", None),
    ("   - 헤더 셀에 마우스를 올리면 각 열의 설명이 표시됩니다.", None),
    ("3. 프로토콜별 필수 입력", "head"),
    ("   CAN     : CAN ID (+ ID Format)", None),
    ("   CANopen : CAN ID  또는  CANopen Object + Node ID  (COB-ID 자동 계산, Payload 기본값 자동)", None),
    ("   J1939   : CAN ID  또는  J1939 Priority + PGN + Source Address (+ Destination Address)", None),
    ("             Classic CAN 에서 8 byte 초과 PG 는 TP.CM/TP.DT 프레임으로 자동 분해해서 부하 계산", None),
    ("4. 실행", "head"),
    ("   python can_busload.py analyze 이 파일.xlsx  다른.dbc  ...  -o report.xlsx", None),
    ("   여러 파일(Excel / CSV / DBC)을 한 번에 넣을 수 있고, 같은 Bus 이름은 하나의 버스로 합산됩니다.", None),
    ("   DBC 파일의 버스 이름은 파일 이름(확장자 제외). 'file.dbc@CAN1' 처럼 지정 가능.", None),
    ("", None),
    ("계산식", "head"),
    ("   Bus Load (%) = Σ FrameBits_i / (BitRate × Period_i) × 100", None),
    ("   Classic CAN FrameBits = g + 8n + 13 + ⌊(g + 8n − 1)/4⌋   (g = 34 : 11-bit, 54 : 29-bit, ⌊⌋ = 최악 Bit stuffing)", None),
    ("      → 11-bit/8 byte : 111 (stuffing 없음) ~ 135 bit (최악),  29-bit/8 byte : 131 ~ 160 bit", None),
    ("   CAN FD : Arbitration/꼬리 구간은 Nominal, ESI~CRC 구간은 Data bitrate 로 시간 계산", None),
    ("   리포트의 Load min = Stuffing 없음, Load max = 최악 Stuffing (응답시간 분석에 사용)", None),
    ("   Event 메시지는 Min Interval 을 주기로 간주 (최악 조건). Min Interval 이 없으면 부하에서 제외", None),
    ("", None),
    ("응답시간 (WCRT) 분석 - Davis et al. 2007 (Revised CAN schedulability analysis)", "head"),
    ("   R = J + w + C ,  w = B + Σ_{상위 우선순위 k} ⌈(w + J_k + τ_bit)/T_k⌉ · C_k ,  B = 하위 우선순위 최대 프레임 시간", None),
    ("   우선순위 = 중재(Arbitration) 순서. 11-bit 와 29-bit 혼합 시 Base ID 11 bit 비교 후 동일하면 Standard 우선", None),
    ("   R ≤ Deadline 이면 OK, 초과하면 MISS. 버스 부하가 낮아도 우선순위가 낮은 메시지는 MISS 가 날 수 있습니다.", None),
]


def write_template(path: str) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Instructions"
    for r, (text, kind) in enumerate(INSTRUCTIONS, 1):
        c = ws.cell(r, 1, text)
        if kind == "title":
            c.font = Font(bold=True, size=16, color="1F3864")
        elif kind == "head":
            c.font = Font(bold=True, color="1F3864")
    ws.column_dimensions["A"].width = 130
    r0 = len(INSTRUCTIONS) + 2
    ws.cell(r0, 1, "Messages 열 설명").font = Font(bold=True, color="1F3864")
    for i, (h, g, _, help_) in enumerate(MSG_COLUMNS, r0 + 1):
        ws.cell(i, 1, f"   [{h}]  " + help_.replace("\n", " "))

    # ---- Buses -------------------------------------------------------------
    wsb = wb.create_sheet("Buses")
    for c, (h, w, help_) in enumerate(BUS_COLUMNS, 1):
        cell = wsb.cell(1, c, h)
        _hdr(cell, GROUP_COLORS["common"], help_)
        wsb.column_dimensions[get_column_letter(c)].width = w
    for r, row in enumerate(BUS_EXAMPLES, 2):
        for c, v in enumerate(row, 1):
            wsb.cell(r, c, v).border = BORDER
    wsb.freeze_panes = "A2"

    # ---- Messages ----------------------------------------------------------
    wsm = wb.create_sheet("Messages")
    for c, (h, g, w, help_) in enumerate(MSG_COLUMNS, 1):
        _hdr(wsm.cell(1, c, h), GROUP_COLORS[g], help_)
        wsm.column_dimensions[get_column_letter(c)].width = w
    wsm.row_dimensions[1].height = 32
    nrows = 500
    text_cols = {"CAN ID (hex)", "PGN (hex)", "Source Address", "Destination Address"}
    for c, (h, *_r) in enumerate(MSG_COLUMNS, 1):
        if h in text_cols:
            for r in range(2, nrows + 2):
                wsm.cell(r, c).number_format = "@"
    for r, row in enumerate(MSG_EXAMPLES, 2):
        for c, v in enumerate(row, 1):
            cell = wsm.cell(r, c, v)
            cell.border = BORDER
    wsm.freeze_panes = "E2"
    wsm.auto_filter.ref = f"A1:{get_column_letter(len(MSG_COLUMNS))}{nrows + 1}"

    col = {h: get_column_letter(i) for i, (h, *_r) in enumerate(MSG_COLUMNS, 1)}
    last = nrows + 1

    def dv(header, formula, prompt=None):
        d = DataValidation(type="list", formula1=formula, allow_blank=True,
                           showErrorMessage=True, errorStyle="warning")
        if prompt:
            d.promptTitle, d.prompt, d.showInputMessage = header, prompt, True
        d.add(f"{col[header]}2:{col[header]}{last}")
        wsm.add_data_validation(d)

    dv("Enable", '"Y,N"')
    dv("Bus", "Buses!$A$2:$A$100")
    dv("Protocol", '"CAN,CANopen,J1939"')
    dv("ID Format", '"STD,EXT"')
    dv("CANopen Object", '"' + ",".join(CANOPEN_OBJECTS) + '"')
    dv("CAN FD", '"Y,N"')
    dv("BRS", '"Y,N"')
    dv("Send Type", '"Cyclic,Event,CyclicAndEvent"')
    dvn = DataValidation(type="whole", operator="between", formula1="0", formula2="7", allow_blank=True)
    dvn.add(f"{col['J1939 Priority']}2:{col['J1939 Priority']}{last}")
    wsm.add_data_validation(dvn)
    dvnode = DataValidation(type="whole", operator="between", formula1="1", formula2="127", allow_blank=True)
    dvnode.add(f"{col['Node ID']}2:{col['Node ID']}{last}")
    wsm.add_data_validation(dvnode)
    dvp = DataValidation(type="whole", operator="between", formula1="0", formula2="1785", allow_blank=True)
    dvp.add(f"{col['Payload (bytes)']}2:{col['Payload (bytes)']}{last}")
    wsm.add_data_validation(dvp)

    wb.active = wb.sheetnames.index("Messages")
    wb.save(path)


def _hdr(cell, color, help_):
    cell.fill = PatternFill("solid", fgColor=color)
    cell.font = Font(bold=True, color="FFFFFF")
    cell.border = BORDER
    cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    cm = Comment(help_, "can_busload")
    cm.width, cm.height = 320, 140
    cell.comment = cm
