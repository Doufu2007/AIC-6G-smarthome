"""Build the editable 12-slide SenseHome Huawei ICT Track 2 pitch deck.

Supports both:
  1. Standalone clean deck (default, committed in repo without third-party logos):
     python -X utf8 -B docs/build_pitch_deck.py
  2. Official Huawei ICT Track 2 template wrapper (local submission build):
     python -X utf8 -B docs/build_pitch_deck.py --template "<official.pptx>" --output "<submission.pptx>"

Requires python-pptx: python -m pip install python-pptx
"""
from __future__ import annotations

import argparse
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / 'docs' / '华为ICT路演PPT初稿.pptx'
TOTAL_SLIDES = 12
W, H = 13.333, 7.5
NAVY = '102A43'
INK = '243B53'
MUTED = '52687E'
TEAL = '0F766E'
PALE_TEAL = 'E6F5F3'
COBALT = '1D4ED8'
PALE_BLUE = 'EFF6FF'
AMBER = 'B45309'
PALE_AMBER = 'FEF3C7'
LIGHT = 'F4F7FA'
LINE = 'D9E2EC'
WHITE = 'FFFFFF'
RED = 'B91C1C'
FONT = 'Microsoft YaHei'


def color(value: str) -> RGBColor:
    return RGBColor.from_string(value)


def rect(slide, x, y, w, h, fill, *, line_color=None, rounded=False, radius_shape=None):
    kind = radius_shape or (MSO_SHAPE.ROUNDED_RECTANGLE if rounded else MSO_SHAPE.RECTANGLE)
    shape = slide.shapes.add_shape(kind, Inches(x), Inches(y), Inches(w), Inches(h))
    shape.fill.solid()
    shape.fill.fore_color.rgb = color(fill)
    shape.line.color.rgb = color(line_color or fill)
    if rounded:
        try:
            shape.adjustments[0] = 0.08
        except (IndexError, ValueError):
            pass
    return shape


def line(slide, x1, y1, x2, y2, stroke=LINE, width=1.2):
    shape = slide.shapes.add_connector(
        MSO_CONNECTOR.STRAIGHT,
        Inches(x1), Inches(y1), Inches(x2), Inches(y2),
    )
    shape.line.color.rgb = color(stroke)
    shape.line.width = Pt(width)
    return shape


def text(slide, x, y, w, h, value, *, size=16, fill=INK, bold=False,
         align=PP_ALIGN.LEFT, valign=MSO_ANCHOR.TOP, margin=0.02,
         font=FONT, italic=False):
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    frame = box.text_frame
    frame.clear()
    frame.word_wrap = True
    frame.margin_left = Inches(margin)
    frame.margin_right = Inches(margin)
    frame.margin_top = Inches(margin)
    frame.margin_bottom = Inches(margin)
    frame.vertical_anchor = valign
    paragraph = frame.paragraphs[0]
    paragraph.alignment = align
    paragraph.space_after = Pt(0)
    run = paragraph.add_run()
    run.text = value
    run.font.name = font
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.italic = italic
    run.font.color.rgb = color(fill)
    return box


def bullet_list(slide, x, y, w, items, *, size=14, gap=0.52, color_value=INK, bullet_color=TEAL):
    for index, item in enumerate(items):
        yy = y + index * gap
        rect(slide, x, yy + 0.11, 0.09, 0.09, bullet_color, rounded=True)
        text(slide, x + 0.22, yy, w - 0.22, gap - 0.03, item, size=size, fill=color_value)


def label(slide, x, y, w, value, fill=PALE_TEAL, ink=TEAL):
    rect(slide, x, y, w, 0.30, fill, rounded=True)
    text(slide, x + 0.06, y + 0.01, w - 0.12, 0.26, value, size=10, fill=ink, bold=True,
         align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)


def _delete_all_slides(prs: Presentation) -> None:
    sld_id_lst = prs.slides._sldIdLst
    for sld_id in list(sld_id_lst):
        rel_id = sld_id.rId
        prs.part.drop_rel(rel_id)
        sld_id_lst.remove(sld_id)


def _pick_layout(prs: Presentation, preferred_names: tuple[str, ...], fallback_idx: int = 0):
    for name in preferred_names:
        for layout in prs.slide_layouts:
            if layout.name == name:
                return layout
    idx = min(fallback_idx, len(prs.slide_layouts) - 1)
    return prs.slide_layouts[idx]


def new_slide(prs: Presentation, title: str, section: str | None = None, number: int | None = None,
              *, use_template: bool = False):
    if use_template:
        layout = _pick_layout(prs, ('2_自定义版式', '自定义版式', 'Blank'), 0)
        slide = prs.slides.add_slide(layout)
        # Translucent-style clean card backdrop so text stays high contrast over template motifs.
        rect(slide, 0.45, 0.22, 12.43, 7.04, WHITE, line_color=LINE, rounded=True)
    else:
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        slide.background.fill.solid()
        slide.background.fill.fore_color.rgb = color(WHITE)

    if section:
        text(slide, 0.72, 0.36, 6.5, 0.24, section.upper(), size=10, fill=TEAL, bold=True)
    text(slide, 0.72, 0.66, 11.85, 0.56, title, size=25, fill=NAVY, bold=True)
    line(slide, 0.72, 1.32, 12.60, 1.32, LINE, 0.9)
    if number is not None:
        text(slide, 11.80, 7.00, 0.80, 0.22, f'{number:02d} / {TOTAL_SLIDES:02d}', size=9, fill=MUTED,
             align=PP_ALIGN.RIGHT)
    return slide


def build(template_path: Path | None = None, output_path: Path = DEFAULT_OUTPUT,
          team_meta: str = '学校 + 队名 + SenseHome 智算家护协同体') -> Path:
    use_template = template_path is not None
    if use_template:
        prs = Presentation(str(template_path))
        _delete_all_slides(prs)
    else:
        prs = Presentation()
        prs.slide_width = Inches(W)
        prs.slide_height = Inches(H)

    prs.core_properties.title = 'SenseHome 智算家护协同体 - 华为 ICT 大赛创新赛赛题 2 路演'
    prs.core_properties.subject = '云端认知编排 + 边缘物理防火墙的可信执行多智能体系统'
    prs.core_properties.author = 'SenseHome 项目组'

    # 1. Cover
    if use_template:
        s = prs.slides.add_slide(_pick_layout(prs, ('1_探索', '探索'), 0))
        rect(s, 0.60, 0.55, 12.12, 6.38, WHITE, line_color=LINE, rounded=True)
    else:
        s = prs.slides.add_slide(prs.slide_layouts[6])
        s.background.fill.solid()
        s.background.fill.fore_color.rgb = color(WHITE)
        rect(s, 0, 0, 0.16, H, TEAL)

    text(s, 0.92, 0.86, 8.2, 0.34, '第十一届华为 ICT 大赛创新赛 · 赛题 2（AgentArts）', size=14, fill=TEAL, bold=True)
    text(s, 0.92, 1.48, 6.8, 1.25, 'SenseHome\n智算家护协同体', size=36, fill=NAVY, bold=True)
    text(s, 0.94, 2.98, 6.5, 0.72, '面向物理世界的可信执行多智能体系统\n云端认知编排 × 边缘安全护栏', size=19, fill=INK)
    text(s, 0.94, 4.02, 6.5, 0.45, team_meta, size=13, fill=MUTED)
    label(s, 0.94, 4.78, 1.72, '青绿：本地已验证', PALE_TEAL, TEAL)
    label(s, 2.82, 4.78, 1.85, '琥珀：云端待实录', PALE_AMBER, AMBER)
    text(s, 0.94, 5.45, 6.4, 0.80,
         '核心定位：云端 AgentArts 仅负责意图理解、知识检索与只读提案；\nSenseHome 边缘护栏守护物理世界最后一公里，经人工显式确认与独立读回后执行。',
         size=12, fill=MUTED)

    nodes = [
        (7.92, 1.32, 4.25, 0.92, '华为云 AgentArts + MaaS\n中央路由 + 3 子智能体 + RAG', PALE_AMBER, AMBER),
        (7.92, 2.82, 4.25, 0.92, '只读 MCP 边界 (POST /mcp)\n6 Read/Propose · 0 Execute', PALE_BLUE, COBALT),
        (7.92, 4.32, 4.25, 0.92, 'SenseHome v11 边缘物理防火墙\n护栏校验 · 显式确认 · SQLite 幂等读回', PALE_TEAL, TEAL),
    ]
    for x, y, w, h, value, bg, fg in nodes:
        rect(s, x, y, w, h, bg, line_color=fg, rounded=True)
        text(s, x + 0.16, y + 0.12, w - 0.32, h - 0.22, value, size=14, fill=fg, bold=True,
             align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)
    line(s, 10.04, 2.26, 10.04, 2.78, LINE, 2.0)
    line(s, 10.04, 3.76, 10.04, 4.28, LINE, 2.0)
    text(s, 7.92, 5.56, 4.25, 0.55, '公开演示默认运行隔离软件模拟器\nHome Assistant 实物严格保留家庭内网', size=11, fill=MUTED,
         align=PP_ALIGN.CENTER)

    # 2. Pain Points & Dual Scenarios
    s = new_slide(prs, '从语音控制到可信家护：四大真实行业痛点', '01 · 场景与痛点', 2, use_template=use_template)
    rect(s, 0.76, 1.56, 5.45, 1.50, LIGHT, line_color=LINE, rounded=True)
    text(s, 0.98, 1.72, 5.05, 1.18,
         '典型复合指令（CASE-01）：\n“我要出门了，把书房和阳台还亮着的灯关了，客厅别动。顺便看看入户门关了没有。”',
         size=15, fill=NAVY, bold=True)
    pains = [
        ('幻觉误控', '传统大模型直连设备易忽略否定词与“室友在客厅”保留约束。'),
        ('状态瞬变', '指令提出到确认期间状态已变，盲目派发会导致反向误操作。'),
        ('隐私焦虑', '家庭环境指令上云风险高，卧室/书房安装摄像头难以接受。'),
        ('照护断层', '独居老人 SOS 告警易因漏看超时，缺少确定性升级与 SOP 辅助。'),
    ]
    for i, (head, desc) in enumerate(pains):
        y = 3.28 + i * 0.80
        label(s, 0.78, y + 0.06, 1.25, head, PALE_AMBER, AMBER)
        text(s, 2.18, y + 0.02, 4.05, 0.68, desc, size=13, fill=INK)

    text(s, 6.55, 1.56, 5.85, 0.36, '一句话拆解四类混合语义（本地 CASE-01 实测）', size=15, fill=NAVY, bold=True)
    rows = [
        ('书房阅读灯', '拟执行', '当前亮灯 → 建议关灯（待确认）', TEAL),
        ('客厅顶灯 / 空调', '规则保留', '遵守“客厅别动 / RULE-002”严禁动作', AMBER),
        ('阳台灯', '自动跳过', '已关闭不派发，但纳入漂移监控', COBALT),
        ('入户门磁', '只读观测', '实时读取开闭与采样时间，永久禁控', INK),
    ]
    for i, (name, state, action, accent) in enumerate(rows):
        y = 2.08 + i * 0.96
        rect(s, 6.55, y, 5.85, 0.78, LIGHT, line_color=LINE, rounded=True)
        rect(s, 6.55, y, 0.10, 0.78, accent)
        text(s, 6.80, y + 0.16, 1.65, 0.44, name, size=14, fill=NAVY, bold=True)
        text(s, 8.48, y + 0.16, 1.20, 0.44, state, size=13, fill=accent, bold=True)
        text(s, 9.72, y + 0.14, 2.55, 0.50, action, size=12, fill=INK)
    text(s, 6.55, 6.12, 5.85, 0.52, '结论：自然语言认知、家庭规则检索、实时状态核验与物理执行必须分层解耦。',
         size=13, fill=TEAL, bold=True)

    # 3. Cloud-Edge Decoupled Architecture
    s = new_slide(prs, '“云端认知编排 + 边缘物理防火墙”双层解耦架构', '02 · 系统架构', 3, use_template=use_template)
    steps = [
        ('1', 'Web 控制台', '指令输入与\n隐私分级拦截', LIGHT, INK),
        ('2', 'AgentArts', '主控路由 + 3 子Agent\nRAG 检索 + MaaS', PALE_AMBER, AMBER),
        ('3', 'MCP 只读层', 'POST /mcp 最小权限\n6 工具 · 0 执行权', PALE_BLUE, COBALT),
        ('4', '边缘安全护栏', '否定/排除/方向校验\n跳过项状态依赖绑定', PALE_TEAL, TEAL),
        ('5', '确认与读回', '30s 显式授权\nSQLite 幂等与独立读回', PALE_TEAL, TEAL),
    ]
    x = 0.74
    widths = [2.14, 2.34, 2.24, 2.34, 2.26]
    gap = 0.14
    for idx, (num, head, sub, bg, fg) in enumerate(steps):
        w = widths[idx]
        rect(s, x, 1.88, w, 1.72, bg, line_color=fg, rounded=True)
        label(s, x + 0.14, 2.02, 0.42, num, WHITE, fg)
        text(s, x + 0.14, 2.48, w - 0.28, 0.36, head, size=15, fill=NAVY, bold=True)
        text(s, x + 0.14, 2.88, w - 0.28, 0.62, sub, size=11.5, fill=INK)
        if idx < 4:
            line(s, x + w + 0.02, 2.74, x + w + gap - 0.02, 2.74, MUTED, 1.6)
        x += w + gap

    rect(s, 0.74, 4.02, 5.76, 1.98, PALE_AMBER, line_color=AMBER, rounded=True)
    text(s, 0.96, 4.18, 5.32, 0.34, '华为云认知层（设计资产已齐备，真实云端实例待实录）', size=14, fill=AMBER, bold=True)
    bullet_list(s, 0.96, 4.60, 5.32, [
        '采用“纯只读工具 + 直返结构化候选”范式，避免多跳透传随机 Token 丢失。',
        '分级模型：路由用低延迟轻量模型，复合约束与照护研判用强推理 MaaS 模型。',
        'Session ID 透传至边缘卡片与回执，便于与 APM/AOM 链路追踪关联。',
    ], size=12, gap=0.44, bullet_color=AMBER)

    rect(s, 6.76, 4.02, 5.80, 1.98, PALE_TEAL, line_color=TEAL, rounded=True)
    text(s, 6.98, 4.18, 5.36, 0.34, 'SenseHome v11 边缘可信层（本地已实现并通过 257 项单测）', size=14, fill=TEAL, bold=True)
    bullet_list(s, 6.98, 4.60, 5.36, [
        '本地隐私旁路：含“不要上传/离线”指令零上云，SQLite 保留原句与 no_upload 审计。',
        '边缘硬护栏：确定性拦截否定违例、保留房间越权、只读设备控制与离家反向开灯。',
        '隔离部署：公网 ECS/Caddy 仅运行软件模拟器；家庭真实 HA 严格保留内网。',
    ], size=12, gap=0.44, bullet_color=TEAL)

    # 4. Dynamic Auditable Checklist
    s = new_slide(prs, '创新一：可溯源“动态行动检查单”（Auditable Checklist）', '03 · 交互与协议创新', 4, use_template=use_template)
    cols = [
        (0.76, '拟执行动作', '书房阅读灯', 'light.turn_off\n当前开启 · 确认后派发', TEAL, PALE_TEAL),
        (3.78, '规则 / 口语保留', '客厅顶灯 & 空调', '命中 [RULE-002]\n室友在客厅 / 客厅别动', AMBER, PALE_AMBER),
        (6.80, '自动跳过（带监控）', '阳台灯', '当前已关闭无需动作\n纳入确认前漂移依赖', COBALT, PALE_BLUE),
        (9.82, '只读实时观测', '入户门磁 / 温度', '命中 [RULE-003]\n边缘直采带采样时间戳', INK, LIGHT),
    ]
    for x, tag_text, name, desc, fg, bg in cols:
        rect(s, x, 1.72, 2.74, 2.48, bg, line_color=fg, rounded=True)
        label(s, x + 0.16, 1.90, 1.60, tag_text, WHITE, fg)
        text(s, x + 0.16, 2.44, 2.42, 0.42, name, size=16, fill=NAVY, bold=True)
        text(s, x + 0.16, 2.94, 2.42, 1.06, desc, size=12.5, fill=INK)

    rect(s, 0.76, 4.54, 11.80, 1.74, LIGHT, line_color=LINE, rounded=True)
    text(s, 0.98, 4.70, 11.35, 0.32, '同一句话随实时状态动态演化（彻底区别于静态 Scene 预设）', size=15, fill=NAVY, bold=True)
    bullet_list(s, 0.98, 5.10, 11.35, [
        '场景 A（书房灯亮、阳台灯灭、门磁打开）：生成 1 条待确认关灯动作 + 跳过阳台 + 保留客厅 + 门磁打开提醒。',
        '场景 B（仅客厅亮、其余全灭、门磁已关）：自动降级为 0 动作 read_only_report 只读报告，无需多余确认。',
        '全链路可观测面板同屏展示：隐私分级 → 意图路由 → 知识库规则编号 → 只读工具查询 → 边缘护栏耗时拆解。',
    ], size=12.5, gap=0.38, bullet_color=TEAL)

    # 5. Edge Guardrails & Read-Only MCP Firewall
    s = new_slide(prs, '创新二：边缘安全护栏与零执行标准 MCP 物理防火墙', '04 · 安全架构创新', 5, use_template=use_template)
    phases = [
        ('1. 意图与排除护栏', '拦截否定句式、保留房间\n只读请求禁带动作、离家禁开灯'),
        ('2. 全范围依赖绑定', '跳过灯也绑定 dependency_states\n确认前任一设备状态变更即作废'),
        ('3. 显式授权与幂等', '30s 有效期 + SHA-256 摘要\nSQLite 请求 ID 防重发命中原回执'),
        ('4. 独立读回与恢复', '执行后独立 GET 核验状态\n未知结果隔离查证，绝不盲目重试'),
    ]
    for i, (head, sub) in enumerate(phases):
        x = 0.76 + i * 3.00
        rect(s, x, 1.66, 2.80, 1.48, PALE_TEAL, line_color=TEAL, rounded=True)
        text(s, x + 0.16, 1.84, 2.48, 0.36, head, size=14.5, fill=TEAL, bold=True)
        text(s, x + 0.16, 2.26, 2.48, 0.76, sub, size=11.5, fill=INK)
        if i < 3:
            line(s, x + 2.84, 2.40, x + 2.96, 2.40, TEAL, 1.8)

    rect(s, 0.76, 3.48, 7.20, 2.85, PALE_BLUE, line_color=COBALT, rounded=True)
    text(s, 0.98, 3.64, 6.80, 0.34, '零依赖标准 MCP Server（mcp_server.py · Streamable HTTP POST /mcp + stdio）', size=14, fill=COBALT, bold=True)
    mcp_tools = [
        'sensehome_list_devices（ReadOnly）— 按房间/类别分页查询授权设备目录',
        'sensehome_get_device_state（ReadOnly）— 批量实时采样设备状态与时间戳',
        'sensehome_get_household_rules（ReadOnly）— 检索 RULE-001~006 与 SOP-001~003',
        'sensehome_get_care_incidents（ReadOnly）— 读取 SOS 时间线与只读研判上下文',
        'sensehome_get_sensing_status（ReadOnly）— 读取脱敏 CSI / 世界模型摘要（IQ 不出本地）',
        'sensehome_validate_proposal（ProposeOnly）— 仅校验并生成待确认卡，永不执行设备',
    ]
    bullet_list(s, 0.98, 4.06, 6.80, mcp_tools, size=11.5, gap=0.36, bullet_color=COBALT)

    rect(s, 8.20, 3.48, 4.36, 2.85, PALE_TEAL, line_color=TEAL, rounded=True)
    text(s, 8.42, 3.64, 3.92, 0.34, '物理世界防火墙硬不变量', size=14.5, fill=TEAL, bold=True)
    bullet_list(s, 8.42, 4.10, 3.92, [
        'MCP 工具清单中 0 个 confirm / execute / ack 执行工具。',
        '双密钥隔离：操作员密钥访问 /mcp 返回 403；工具密钥调用 /confirm 返回 403。',
        'GET /mcp 返回 405，通知返回 202，符合 MCP 2025-03-26 规范。',
        '已由 verify_gateway.py 自动化探针验证。',
    ], size=12, gap=0.52, bullet_color=TEAL)

    # 6. Cross-Scenario Innovation: Care SOS + Non-Intrusive CSI Sensing
    s = new_slide(prs, '创新三：银发居家照护 SOS 协同与无感 CSI 隐私感知', '05 · 跨场景与隐私创新', 6, use_template=use_template)
    rect(s, 0.76, 1.66, 5.75, 4.72, PALE_TEAL, line_color=TEAL, rounded=True)
    label(s, 0.98, 1.86, 2.15, '场景二 · 居家照护应急协同', WHITE, TEAL)
    text(s, 0.98, 2.30, 5.30, 0.38, '本地确定性状态机兜底 + 云端 SOP 辅助研判', size=15.5, fill=NAVY, bold=True)
    bullet_list(s, 0.98, 2.82, 5.30, [
        '事件写入、去重与 30 秒超时升级由本地 SQLite CareStore 确定性执行（服务重启仍持续生效，不依赖公网）。',
        '照护协同 Agent 仅通过只读接口联查 SOS 时间线、求助房间灯光与入户门磁状态，引用 SOP-001~003 生成家属分级处置清单。',
        '家属确认（acked）即原子中止升级；严守安全边界声明：研判仅作辅助，不替代 120 急救与医疗诊断。',
        '状态标注：当前为独立模拟求助收件箱（source=simulated），架构预留企业硬件接入位。',
    ], size=12.5, gap=0.80, bullet_color=TEAL)

    rect(s, 6.80, 1.66, 5.76, 4.72, LIGHT, line_color=LINE, rounded=True)
    label(s, 7.02, 1.86, 2.35, '隐私感知 · 无摄像头 CSI 试验', WHITE, COBALT)
    text(s, 7.02, 2.30, 5.32, 0.38, 'Wi-Fi CSI + 动作条件世界模型 + 受约束 RSI', size=15.5, fill=NAVY, bold=True)
    bullet_list(s, 7.02, 2.82, 5.32, [
        '非侵入式感知：避免在卧室/书房安装摄像头；原始 CSI IQ 严守本地边缘，仅输出脱敏状态摘要（运动/静止/缺测）。',
        '动作条件世界模型（WM）：面向视觉被遮挡的智能窗帘，结合动作与 CSI 预测窗帘开合到位状态。',
        '受约束递归自我改进（RSI）：离线回归验证 → 灰度启用 → 异常回滚；只调感知参数，永不改安全授权策略。',
        '诚实边界：当前网页展示合成样本与本地 ESP-CSI CSV 回放接口；硬件双板实采列为下一阶段。',
    ], size=12.5, gap=0.80, bullet_color=COBALT)

    # 7. Huawei Cloud AgentArts Multi-Agent, KB, MaaS & Linux Secure Deploy
    s = new_slide(prs, '华为云 AgentArts 多智能体编排与安全上云方案', '06 · 华为云深度融合', 7, use_template=use_template)
    rect(s, 0.76, 1.66, 5.72, 4.55, PALE_TEAL, line_color=TEAL, rounded=True)
    text(s, 0.98, 1.84, 5.28, 0.36, '仓库已就绪的华为云全套资产', size=16, fill=TEAL, bold=True)
    bullet_list(s, 0.98, 2.32, 5.28, [
        '多智能体提示词：Central Router + 离家控制 / 全屋巡检 / 照护协同 3 子 Agent 与严格 JSON Schema。',
        '3 份结构化 RAG 知识库：kb_household_rules（RULE-001~006）、kb_care_sop（SOP-001~003）、kb_device_manual。',
        'AgentArts Runtime 客户端：支持 SSE/Markdown 容错与自动路径探测，透传 Session ID。',
        'Ubuntu 24.04 + systemd 沙箱 + Caddy 部署包，配 verify_gateway / verify_agentarts 双探针。',
        '10 步真实联调操作指南与一键 setup_gateway.sh（最小安全组、四密钥隔离、临时隧道方案）。',
    ], size=12.2, gap=0.72, bullet_color=TEAL)

    rect(s, 6.80, 1.66, 5.76, 4.55, PALE_AMBER, line_color=AMBER, rounded=True)
    text(s, 7.02, 1.84, 5.32, 0.36, '华为云控制台实录验收项（待云端凭据挂接）', size=16, fill=AMBER, bold=True)
    bullet_list(s, 7.02, 2.32, 5.32, [
        '在 AgentArts 控制台导入 3 份知识库并截图保存 Top-K 分段命中测试结果。',
        '注册远程 Streamable HTTP MCP（https://域名/mcp），配置 MaaS 分级推理模型 API Key。',
        '按“M0 三节点连通探针 → M1/M2 多智能体发布”顺序部署至运行时实例并开启 APM/AOM 数据上报。',
        '运行 capture_evidence.py --base-url 采集真实 Session ID、云端时延、知识命中与护栏拦截实录。',
    ], size=12.2, gap=0.80, bullet_color=AMBER)
    text(s, 0.76, 6.38, 11.80, 0.32, '注：MaaS 模型 API Key 与 AgentArts Runtime API Key 分属两条鉴权链，均通过主机环境文件注入，绝不入库。',
         size=11, fill=MUTED)

    # 8. Local Engineering Verification & Real Code Ablation
    s = new_slide(prs, '工程实证：全量测试与真实代码路径消融对照', '07 · 验证与消融数据', 8, use_template=use_template)
    metrics = [
        ('258 / 258', 'v11 核心单元测试\n(+13 项探针/评测单测)', TEAL),
        ('50 / 50', '冻结用例本地通过', TEAL),
        ('+30 例', '真实代码消融净增量\n(v11.0 20→v11.1 50)', COBALT),
        ('0 次 / 0 台', '真实云端 / 真机调用\n（待下步实录）', AMBER),
    ]
    for i, (value, caption, fg) in enumerate(metrics):
        x = 0.76 + i * 3.00
        rect(s, x, 1.64, 2.80, 1.48, LIGHT, line_color=LINE, rounded=True)
        text(s, x + 0.12, 1.80, 2.56, 0.54, value, size=24, fill=fg, bold=True, align=PP_ALIGN.CENTER)
        text(s, x + 0.12, 2.40, 2.56, 0.58, caption, size=12, fill=INK, align=PP_ALIGN.CENTER)

    rect(s, 0.76, 3.38, 11.80, 2.82, WHITE, line_color=LINE, rounded=True)
    text(s, 0.98, 3.52, 11.36, 0.34, '仓库真实可执行代码路径消融明细（agentarts_assets/run_ablation.py 可一键复现）', size=14, fill=NAVY, bold=True)
    ablation_rows = [
        ('复合离家 & 家庭约定（10例）', 'v11.0 严格规则：0 / 10', 'v11.1 检查单护栏：10 / 10', '支持亮灯动态筛选、排除保留、门磁只读与规则编号'),
        ('只读巡检 & 模糊澄清（12例）', 'v11.0 严格规则：4 / 12', 'v11.1 检查单护栏：12 / 12', '补齐传感器多设备巡检与场景化房间追问'),
        ('隐私旁路 & 跳过项漂移（7例）', 'v11.0 严格规则：1 / 7', 'v11.1 检查单护栏：7 / 7', '支持 no_upload 原句成卡审计 + 跳过灯状态漂移拦截'),
        ('照护 SOS & 场景安全（21例）', 'v11.0 严格规则：15 / 21', 'v11.1 检查单护栏：21 / 21', '保留全部否定拦截，新增照护 SOP 研判与定时灯光'),
    ]
    for i, (dim, old_s, new_s, desc) in enumerate(ablation_rows):
        y = 3.98 + i * 0.52
        line(s, 0.98, y + 0.44, 12.34, y + 0.44, LINE, 0.7)
        text(s, 0.98, y + 0.06, 2.95, 0.34, dim, size=12, fill=NAVY, bold=True)
        text(s, 4.00, y + 0.06, 2.25, 0.34, old_s, size=12, fill=MUTED)
        text(s, 6.32, y + 0.06, 2.38, 0.34, new_s, size=12, fill=TEAL, bold=True)
        text(s, 8.76, y + 0.06, 3.60, 0.34, desc, size=11.5, fill=INK)
    text(s, 0.76, 6.36, 11.80, 0.34, '诚实声明：以上为本地软件模拟器真实代码消融数据，不含云端模型准确率或实体设备成功率。',
         size=11, fill=MUTED)

    # 9. Cloud Evidence Capture Checklist (Slot for Real Screenshots)
    s = new_slide(prs, '云端实录与端到端取证位（真实截图替换区）', '08 · 华为云实录位', 9, use_template=use_template)
    text(s, 0.76, 1.56, 11.80, 0.36,
         '本页严格预留给真实华为云控制台与公网网关运行截图；配套 capture_evidence.py --base-url 可一键导出脱敏证据包。',
         size=13.5, fill=AMBER, bold=True)
    slots = [
        ('证据位 1 · AgentArts 多智能体 Trace', '展示中央路由 → 离家/巡检/照护子 Agent 节点调用轨迹与真实耗时'),
        ('证据位 2 · 知识库召回与 MaaS 模型', '展示 RULE-001~003 / SOP-001 命中片段、真实模型标识与版本号'),
        ('证据位 3 · 端到端 ID 关联与确认读回', '展示 Session ID ↔ Proposal ID ↔ Request ID 与执行前后状态读回'),
        ('证据位 4 · 安全护栏拒绝与漂移演练', '展示确认前状态漂移拦截（400 state_drift_blocked）与幂等重复防派发'),
    ]
    for i, (head, sub) in enumerate(slots):
        row, col = divmod(i, 2)
        x, y = 0.76 + col * 6.02, 2.12 + row * 1.98
        rect(s, x, y, 5.78, 1.72, WHITE, line_color=AMBER, rounded=True)
        label(s, x + 4.46, y + 0.16, 1.12, '待补真图', PALE_AMBER, AMBER)
        text(s, x + 0.22, y + 0.18, 4.15, 0.36, head, size=15, fill=NAVY, bold=True)
        text(s, x + 0.22, y + 0.68, 5.34, 0.84, sub, size=12.5, fill=INK)
    text(s, 0.76, 6.26, 11.80, 0.34, '严守学术与赛事规范：不以本地合成轨迹冒充云端 Trace，不以架构示意图冒充调用截图。',
         size=11.5, fill=RED, bold=True)

    # 10. Application Value & Commercialization (40% Weight)
    s = new_slide(prs, '应用价值、推广路径与商业落地模式', '09 · 应用与商业价值（40%）', 10, use_template=use_template)
    cards = [
        ('合租与多口之家', '解决“室友在场别误关”“离家忘关灯/门未关”高频痛点；按房间与家庭约定 YAML/JSON 零代码复用。', TEAL, PALE_TEAL),
        ('社区银发居家康养', '本地离线确定性 SOS 升级兜底 + 零摄像头隐私感知 + 云端 SOP 家属研判，适配居家养老驿站。', COBALT, PALE_BLUE),
        ('AIoT 安全中间件', '零第三方 Python 依赖、标准 MCP 协议即插即用，可作为物业/智能家居厂商接入大模型的“安全执行闸机”。', AMBER, PALE_AMBER),
    ]
    for i, (head, desc, fg, bg) in enumerate(cards):
        x = 0.76 + i * 4.02
        rect(s, x, 1.66, 3.76, 2.38, bg, line_color=fg, rounded=True)
        text(s, x + 0.20, 1.86, 3.36, 0.38, head, size=16.5, fill=fg, bold=True)
        text(s, x + 0.20, 2.36, 3.36, 1.50, desc, size=12.8, fill=INK)

    rect(s, 0.76, 4.34, 11.80, 2.02, LIGHT, line_color=LINE, rounded=True)
    text(s, 0.98, 4.50, 11.36, 0.34, '低成本可复制的商业与社会价值', size=15, fill=NAVY, bold=True)
    bullet_list(s, 0.98, 4.92, 11.36, [
        '极低部署门槛：边缘运行时纯 Python 3.10 标准库 + SQLite，树莓派/旧电脑/2核2G 云主机即可稳定托管。',
        '分级成本控制：日常隐私/定时任务本地零成本处理；云端通过 MaaS 轻重模型分级调用显著降低单次推理 Token 消耗。',
        '清晰变现与扩展路径：B2C 轻量家庭安全网关订阅 + B2B2C 面向社区养老/长租公寓的可审计 AI 管家底座（未来对接华为云 IoTDA 实物）。',
    ], size=12.5, gap=0.45, bullet_color=TEAL)

    # 11. Originality & Open-Source Provenance Boundary
    s = new_slide(prs, '原创性声明与复用边界（合规透明）', '10 · 原创与合规声明', 11, use_template=use_template)
    tiers = [
        ('既有开源底座（保留完整许可证）', 'src/openvela_smart_home/ 保留原始 Apache-2.0 LICENSE、NOTICE 与 THIRD_PARTY.md；仅作底层设备端参考组件，未将未集成规划宣称为已打通。', MUTED, LIGHT),
        ('前期基础执行引擎（v11 底座）', '复用已验证的 SQLite 提案账本、幂等执行器、独立读回、Home Assistant 适配与离线 CSI/WM/RSI 实验框架。', COBALT, PALE_BLUE),
        ('本次赛题 2 核心原创增量', '全新构建：动态检查单协议与边缘分层护栏（checklist.py）、标准只读/提案 MCP 服务（mcp_server.py）、可视化多 Agent 控制台、3 套知识库与 Prompt 资产、Ubuntu/Caddy 安全部署包与 50 例真实消融验证。', TEAL, PALE_TEAL),
    ]
    for i, (head, desc, fg, bg) in enumerate(tiers):
        y = 1.66 + i * 1.48
        rect(s, 0.76, y, 11.80, 1.28, bg, line_color=fg, rounded=True)
        text(s, 1.00, y + 0.16, 11.30, 0.34, head, size=15.5, fill=fg, bold=True)
        text(s, 1.00, y + 0.56, 11.30, 0.62, desc, size=12.8, fill=INK)
    text(s, 0.76, 6.24, 11.80, 0.40, '所有组件来源、改动记录与验证边界均在仓库 docs/来源与版本清单.md 中公开留痕，确保知识产权清晰、表述真实。',
         size=12, fill=NAVY, bold=True)

    # 12. Roadmap & Closing
    if use_template:
        s = prs.slides.add_slide(_pick_layout(prs, ('2_自定义版式', '自定义版式', '结束页'), 0))
        rect(s, 0.45, 0.22, 12.43, 7.04, WHITE, line_color=LINE, rounded=True)
        text(s, 0.72, 0.36, 6.5, 0.24, '11 · 演进路线与致谢', size=10, fill=TEAL, bold=True)
        text(s, 0.72, 0.66, 11.85, 0.56, '演进路线：从可信软件闭环迈向云边实物协同', size=25, fill=NAVY, bold=True)
        line(s, 0.72, 1.32, 12.60, 1.32, LINE, 0.9)
        text(s, 11.80, 7.00, 0.80, 0.22, f'{TOTAL_SLIDES:02d} / {TOTAL_SLIDES:02d}', size=9, fill=MUTED, align=PP_ALIGN.RIGHT)
    else:
        s = new_slide(prs, '演进路线：从可信软件闭环迈向云边实物协同', '11 · 演进路线与致谢', 12, use_template=False)

    milestones = [
        ('阶段一（已完成）', '可信边缘底座与本地闭环', '271 项自动化单测 + 50 例消融 100% 通过；标准 MCP 服务、可视化控制台与 Linux 安全部署包就绪。', TEAL, PALE_TEAL),
        ('阶段二（当前推进）', '华为云 AgentArts 真云端实录', '导入知识库与多智能体工作流，挂接 MaaS 与公网 HTTPS MCP，完成 APM/AOM 链路追踪取证与初赛录屏。', AMBER, PALE_AMBER),
        ('阶段三（决赛拓展）', 'IoTDA 实物与 ESP-CSI 实采', '新增华为云 IoTDA MQTT 适配器对接低压灯具/门磁/SOS 硬件，补齐双板 ESP32-C6 CSI 真实遮挡采集。', COBALT, PALE_BLUE),
    ]
    for i, (stage, head, desc, fg, bg) in enumerate(milestones):
        y = 1.66 + i * 1.24
        rect(s, 0.76, y, 11.80, 1.04, bg, line_color=fg, rounded=True)
        label(s, 0.96, y + 0.36, 1.75, stage, WHITE, fg)
        text(s, 2.92, y + 0.14, 3.20, 0.36, head, size=15.5, fill=NAVY, bold=True)
        text(s, 2.92, y + 0.52, 9.35, 0.44, desc, size=12.5, fill=INK)

    rect(s, 0.76, 5.58, 11.80, 1.12, NAVY, rounded=True)
    text(s, 1.00, 5.74, 11.32, 0.42, '感谢各位评委专家聆听与指导！', size=21, fill=WHITE, bold=True, align=PP_ALIGN.CENTER)
    text(s, 1.00, 6.22, 11.32, 0.34, 'SenseHome 智算家护协同体 · 让家庭 AI 从“会聊天”走向“可核验、可回溯、零越权”',
         size=12.5, fill='CBD5E1', align=PP_ALIGN.CENTER)

    # Strict geometry bounds validation before saving.
    for slide_no, slide in enumerate(prs.slides, 1):
        for shape in slide.shapes:
            if (shape.left < 0 or shape.top < 0
                    or shape.left + shape.width > prs.slide_width + Inches(0.02)
                    or shape.top + shape.height > prs.slide_height + Inches(0.02)):
                raise ValueError(f'slide {slide_no}: shape outside slide bounds')

    output_path.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(output_path))
    print(f'Wrote {output_path} ({len(prs.slides)} editable slides)')
    return output_path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Build editable 12-slide SenseHome Huawei ICT pitch deck')
    parser.add_argument('--template', type=Path, help='Optional official Huawei ICT .pptx template path')
    parser.add_argument('--output', type=Path, default=DEFAULT_OUTPUT, help='Output .pptx path')
    parser.add_argument('--team-meta', default='学校 + 队名 + SenseHome 智算家护协同体', help='Cover team metadata line')
    args = parser.parse_args(argv)
    build(template_path=args.template, output_path=args.output, team_meta=args.team_meta)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
