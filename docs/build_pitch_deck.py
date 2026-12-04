"""Build the editable SenseHome Huawei ICT pitch-deck draft.

Requires python-pptx: python -m pip install python-pptx
Run from the repository root: python docs/build_pitch_deck.py
"""

from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / 'docs' / '华为ICT路演PPT初稿.pptx'
W, H = 13.333, 7.5
NAVY = '102A43'
INK = '243B53'
MUTED = '627D98'
TEAL = '168C83'
PALE_TEAL = 'E6F4F1'
AMBER = 'C47A12'
PALE_AMBER = 'FFF4DE'
LIGHT = 'F4F7FA'
LINE = 'D9E2EC'
WHITE = 'FFFFFF'
RED = 'A33A3A'
FONT = 'Microsoft YaHei'


def color(value):
    return RGBColor.from_string(value)


def rect(slide, x, y, w, h, fill, *, line=None, rounded=False, radius_shape=None):
    kind = radius_shape or (MSO_SHAPE.ROUNDED_RECTANGLE if rounded else MSO_SHAPE.RECTANGLE)
    shape = slide.shapes.add_shape(kind, Inches(x), Inches(y), Inches(w), Inches(h))
    shape.fill.solid()
    shape.fill.fore_color.rgb = color(fill)
    shape.line.color.rgb = color(line or fill)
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


def text(slide, x, y, w, h, value, *, size=18, fill=INK, bold=False,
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


def bullet_list(slide, x, y, w, items, *, size=17, gap=0.54, color_value=INK, bullet_color=TEAL):
    for index, item in enumerate(items):
        yy = y + index * gap
        rect(slide, x, yy + 0.12, 0.09, 0.09, bullet_color, rounded=True)
        text(slide, x + 0.23, yy, w - 0.23, gap - 0.04, item, size=size, fill=color_value)


def new_slide(prs, title, section=None, number=None):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = color(WHITE)
    if section:
        text(slide, 0.68, 0.30, 6.0, 0.24, section.upper(), size=10, fill=TEAL, bold=True)
    text(slide, 0.68, 0.65, 11.95, 0.58, title, size=27, fill=NAVY, bold=True)
    line(slide, 0.68, 1.35, 12.65, 1.35, LINE, 0.8)
    if number is not None:
        text(slide, 12.0, 7.10, 0.65, 0.20, f'{number:02d} / 09', size=9, fill=MUTED,
             align=PP_ALIGN.RIGHT)
    return slide


def label(slide, x, y, w, value, fill=PALE_TEAL, ink=TEAL):
    rect(slide, x, y, w, 0.32, fill, rounded=True)
    text(slide, x + 0.07, y + 0.015, w - 0.14, 0.25, value, size=10, fill=ink, bold=True,
         align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)


def build():
    prs = Presentation()
    prs.slide_width = Inches(W)
    prs.slide_height = Inches(H)
    prs.core_properties.title = 'SenseHome 智算家护协同体 - 华为 ICT 路演初稿'
    prs.core_properties.subject = '本地验证与待云端实录内容区分的可编辑路演初稿'
    prs.core_properties.author = 'SenseHome 项目组'

    # 1. Cover
    s = prs.slides.add_slide(prs.slide_layouts[6])
    s.background.fill.solid(); s.background.fill.fore_color.rgb = color(WHITE)
    rect(s, 0, 0, 0.16, H, TEAL)
    text(s, 0.88, 0.82, 8.7, 0.35, '华为 ICT 大赛创新赛 · 赛题 2', size=15, fill=TEAL, bold=True)
    text(s, 0.88, 1.58, 7.9, 1.25, 'SenseHome\n智算家护协同体', size=36, fill=NAVY, bold=True)
    text(s, 0.90, 3.18, 6.7, 0.73, '面向家居 AI 的可核验提案与安全执行', size=21, fill=INK)
    text(s, 0.90, 4.07, 6.8, 0.70,
         '本地软件模拟闭环已验证；AgentArts / MaaS 云端实录待补。',
         size=15, fill=MUTED)
    label(s, 0.90, 5.20, 1.55, '本地已验证')
    label(s, 2.60, 5.20, 1.62, '云端待实录', PALE_AMBER, AMBER)
    # Editable architecture motif.
    nodes = [(8.05, 1.48, 3.75, 0.86, 'AgentArts 工作流', PALE_AMBER, AMBER),
             (8.05, 3.02, 3.75, 0.86, 'SenseHome 边缘护栏', PALE_TEAL, TEAL),
             (8.05, 4.56, 3.75, 0.86, '操作员确认 / 模拟器', LIGHT, INK)]
    for x, y, w, h, value, bg, fg in nodes:
        rect(s, x, y, w, h, bg, rounded=True)
        text(s, x + 0.18, y + 0.13, w - 0.36, h - 0.20, value, size=18, fill=fg, bold=True,
             align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)
    line(s, 9.92, 2.37, 9.92, 2.91, LINE, 2)
    line(s, 9.92, 3.91, 9.92, 4.45, LINE, 2)
    text(s, 8.27, 6.23, 4.0, 0.36, '公开演示默认只使用软件模拟设备', size=12, fill=MUTED,
         align=PP_ALIGN.CENTER)

    # 2. Scenario
    s = new_slide(prs, '复合家庭指令需要状态核验', '场景与问题', 2)
    rect(s, 0.78, 1.74, 5.15, 1.45, LIGHT, rounded=True)
    text(s, 1.02, 1.94, 4.70, 1.05,
         '“我要出门了，把书房和阳台还亮着的灯关了，客厅别动。顺便看看入户门关了没有。”',
         size=18, fill=NAVY, bold=True)
    text(s, 0.83, 3.55, 4.9, 0.39, '一句话中同时包含动作、排除项和只读请求', size=16, fill=MUTED)
    rows = [
        ('书房灯', '拟执行', '关灯', TEAL),
        ('客厅灯', '明确保留', '不操作', AMBER),
        ('阳台灯', '读取后筛选', '已关闭则跳过', TEAL),
        ('入户门磁', '只读检查', '报告开 / 关状态', INK),
    ]
    for i, (name, state, action, accent) in enumerate(rows):
        y = 1.82 + i * 1.0
        line(s, 6.55, y + 0.78, 12.35, y + 0.78, LINE, 0.8)
        rect(s, 6.62, y + 0.19, 0.10, 0.34, accent, rounded=True)
        text(s, 6.88, y + 0.11, 1.82, 0.42, name, size=17, fill=NAVY, bold=True)
        text(s, 8.93, y + 0.11, 1.70, 0.42, state, size=15, fill=accent, bold=True)
        text(s, 10.76, y + 0.11, 1.52, 0.42, action, size=14, fill=INK)
    text(s, 0.84, 6.40, 10.9, 0.35, '来源：本地冻结用例 CASE-01；当前演示使用软件模拟器，不是真实家庭状态。',
         size=11, fill=MUTED)

    # 3. Architecture
    s = new_slide(prs, '云端理解与边缘执行分层', '系统架构', 3)
    steps = [
        ('1', '网页请求', '隐私分级'),
        ('2', 'AgentArts', '候选与检索'),
        ('3', '边缘校验', '目录 / 状态 / 能力'),
        ('4', '人工确认', '核对后授权'),
        ('5', '执行读回', '回执持久化'),
    ]
    x0, widths, gap, y = 0.76, [2.10, 2.26, 2.47, 2.05, 2.22], 0.30, 2.35
    x = x0
    centers = []
    for idx, (num, head, sub) in enumerate(steps):
        w = widths[idx]
        bg = PALE_AMBER if idx == 1 else (PALE_TEAL if idx in (2, 3, 4) else LIGHT)
        fg = AMBER if idx == 1 else (TEAL if idx in (2, 3, 4) else INK)
        rect(s, x, y, w, 1.48, bg, rounded=True)
        label(s, x + 0.17, y + 0.17, 0.42, num, bg, fg)
        text(s, x + 0.18, y + 0.63, w - 0.36, 0.36, head, size=17, fill=NAVY, bold=True)
        text(s, x + 0.18, y + 1.04, w - 0.36, 0.25, sub, size=12, fill=MUTED)
        centers.append(x + w / 2)
        x += w + gap
    for i in range(4):
        line(s, centers[i] + widths[i] / 2 + 0.04, y + 0.74,
             centers[i + 1] - widths[i + 1] / 2 - 0.06, y + 0.74, LINE, 1.8)
    rect(s, 0.83, 4.45, 5.55, 1.12, PALE_AMBER, rounded=True)
    text(s, 1.08, 4.68, 5.02, 0.58, '云端：AgentArts / MaaS\n真实工作流和 Trace 待验收', size=15, fill=AMBER, bold=True)
    rect(s, 6.75, 4.45, 5.60, 1.12, PALE_TEAL, rounded=True)
    text(s, 7.02, 4.68, 5.08, 0.58, '边缘：SenseHome v11\n确定性护栏、人工确认与读回', size=15, fill=TEAL, bold=True)
    text(s, 0.87, 6.25, 11.6, 0.35, '当前公开云端部署目标为软件模拟器；真实 HA 保持本机，不向公网暴露。', size=12, fill=MUTED)

    # 4. Checklist
    s = new_slide(prs, '每一项动作都能解释', '动态检查单', 4)
    cols = [(0.84, '拟执行', '书房阅读灯', '关闭当前亮灯', TEAL, PALE_TEAL),
            (3.91, '规则保留', '客厅灯', '尊重“客厅别动”', AMBER, PALE_AMBER),
            (6.98, '自动跳过', '阳台灯', '已关闭，无需动作', TEAL, PALE_TEAL),
            (10.05, '只读观测', '入户门磁', '读取状态并报告', INK, LIGHT)]
    for x, tag, name, desc, fg, bg in cols:
        rect(s, x, 2.12, 2.45, 2.55, bg, rounded=True)
        label(s, x + 0.18, 2.34, 1.22, tag, bg, fg)
        text(s, x + 0.18, 3.03, 2.10, 0.45, name, size=17, fill=NAVY, bold=True)
        text(s, x + 0.18, 3.65, 2.10, 0.76, desc, size=14, fill=INK)
    text(s, 0.88, 5.35, 11.6, 0.54,
         '所有条目先经状态与范围核验，再进入确认卡；云端工具不能直接执行设备动作。', size=16, fill=INK)
    text(s, 0.89, 6.35, 11.2, 0.30, '案例来自本地 CASE-01；实际设备目录和状态需在平台接入后重新确认。', size=11, fill=MUTED)

    # 5. Safety
    s = new_slide(prs, '确认前复核，执行后查证', '边缘安全机制', 5)
    phases = [
        ('核对候选', '对象 / 能力 / 否定与排除'),
        ('状态绑定', '确认前检测漂移和有效期'),
        ('人工授权', '操作员明确确认精确提案'),
        ('执行读回', '幂等请求与持久回执'),
    ]
    for i, (head, sub) in enumerate(phases):
        x = 0.85 + i * 3.08
        rect(s, x, 2.13, 2.62, 1.35, PALE_TEAL if i < 3 else LIGHT, rounded=True)
        text(s, x + 0.18, 2.36, 2.26, 0.35, head, size=17, fill=TEAL if i < 3 else NAVY, bold=True)
        text(s, x + 0.18, 2.83, 2.28, 0.52, sub, size=12, fill=MUTED)
        if i < 3:
            line(s, x + 2.69, 2.80, x + 3.00, 2.80, LINE, 1.8)
    text(s, 0.89, 4.11, 5.50, 0.36, '云端工具边界', size=16, fill=NAVY, bold=True)
    bullet_list(s, 0.91, 4.64, 5.45, [
        'MCP 提供 6 个只读 / 候选校验工具。',
        '不提供 confirm、execute 等执行工具。',
    ], size=14, gap=0.55)
    text(s, 6.83, 4.11, 5.35, 0.36, '本地护栏证据', size=16, fill=NAVY, bold=True)
    bullet_list(s, 6.85, 4.64, 5.45, [
        'v11 单元测试：257 项通过。',
        '执行后独立读取状态；未知结果保留待查。',
    ], size=14, gap=0.55)
    text(s, 0.89, 6.34, 11.4, 0.28, '这些是代码与本地测试证据，不代表真实云端或实体设备运行结果。', size=11, fill=MUTED)

    # 6. AgentArts / MaaS status
    s = new_slide(prs, '平台编排方案与当前进度', 'AgentArts 与 MaaS', 6)
    line(s, 6.66, 1.79, 6.66, 6.20, LINE, 1.0)
    text(s, 0.88, 1.82, 5.4, 0.42, '仓库已有', size=19, fill=TEAL, bold=True)
    bullet_list(s, 0.93, 2.42, 5.44, [
        'AgentArts HTTP Runtime 客户端与 Session ID 关联。',
        'Router 和三个专业 Agent 提示词。',
        '家庭约定、照护 SOP、设备手册三份知识语料。',
        'MCP 工具实现、结构化候选接收与边缘校验。',
    ], size=14, gap=0.68, bullet_color=TEAL)
    text(s, 7.00, 1.82, 5.2, 0.42, '云端待验收', size=19, fill=AMBER, bold=True)
    bullet_list(s, 7.03, 2.42, 5.34, [
        '控制台创建并发布真实工作流。',
        'MaaS 模型授权、知识库召回与工具注册。',
        'Runtime URL / API Key 配置和实际响应解析。',
        '保存真实 Trace、部署版本、费用与时延。',
    ], size=14, gap=0.68, bullet_color=AMBER)
    rect(s, 0.91, 5.95, 11.4, 0.57, PALE_AMBER, rounded=True)
    text(s, 1.13, 6.08, 10.94, 0.29,
         'MaaS CLI Key 与 AgentArts Runtime Key 是两条不同调用链，不能互相替代。', size=13, fill=AMBER, bold=True)

    # 7. Local evaluation
    s = new_slide(prs, '软件回归通过，云端结果尚未计入', '本地验证', 7)
    metrics = [('257 / 257', 'v11 单元测试', TEAL), ('50 / 50', '冻结本地用例', TEAL), ('0 次', 'AgentArts / MaaS 调用', AMBER), ('0 台', '真实设备连接', AMBER)]
    for i, (value, caption, fg) in enumerate(metrics):
        x = 0.88 + i * 3.05
        text(s, x, 2.18, 2.66, 0.70, value, size=29, fill=fg, bold=True, align=PP_ALIGN.CENTER)
        text(s, x, 3.02, 2.66, 0.40, caption, size=14, fill=INK, align=PP_ALIGN.CENTER)
        line(s, x + 0.22, 3.68, x + 2.44, 3.68, LINE, 0.9)
    rect(s, 0.93, 4.45, 11.47, 1.10, LIGHT, rounded=True)
    text(s, 1.18, 4.70, 10.95, 0.64,
         '50/50 来自本地 DemoApp 软件模拟器；不包含真实静态场景或无护栏模型对照，也不表示云端准确率或设备成功率。',
         size=15, fill=INK)
    text(s, 0.98, 6.22, 11.1, 0.32, '本地处理时延受机器和运行状态影响，不等于云端端到端时延。', size=11, fill=MUTED)

    # 8. Cloud evidence placeholder
    s = new_slide(prs, 'AgentArts 运行记录与边缘回执', '云端实录 · 待补证', 8)
    text(s, 0.88, 1.72, 11.7, 0.42,
         '本页是取证清单，不是已发生运行的截图。完成真实工作流后，用实际控制台记录替换。',
         size=15, fill=AMBER, bold=True)
    slots = [
        ('工作流 Trace', '路由 → 检索 → MCP / HTTP 调用'),
        ('模型与知识库', '模型标识 / 版本 / 命中片段'),
        ('提案与确认', 'Session / proposal / request 关联'),
        ('执行与读回', '确认前状态 / 回执 / 确认后状态'),
    ]
    for i, (head, sub) in enumerate(slots):
        row, col = divmod(i, 2)
        x, y = 0.91 + col * 5.89, 2.45 + row * 1.72
        rect(s, x, y, 5.42, 1.28, WHITE, line=LINE, rounded=True)
        text(s, x + 0.22, y + 0.20, 4.96, 0.34, head, size=16, fill=NAVY, bold=True)
        text(s, x + 0.22, y + 0.68, 4.96, 0.37, sub, size=12, fill=MUTED)
        label(s, x + 4.16, y + 0.18, 1.03, '待补证', PALE_AMBER, AMBER)
    text(s, 0.96, 6.28, 11.5, 0.31,
         '不以本地 UI 合成轨迹代替云端 Trace；不以流程示意图冒充调用截图。', size=11, fill=RED)

    # 9. Next steps
    s = new_slide(prs, '下一阶段聚焦真实平台闭环', '下一步', 9)
    tasks = [
        ('01', '保住赛事资格', '核对报名账号的有效材料上传记录；按通知，在 2026-12-09 17:00 前确认已纳入资格导出。', AMBER),
        ('02', '打通真实云端', '确认代金券适用范围后部署 HTTPS 网关；接入 AgentArts / MaaS 并留存真实 Trace。', TEAL),
        ('03', '完成证据与材料', '本机 HA 虚拟实体单独验收；录制已验证场景，更新最终 PPTX 与提交材料。', TEAL),
    ]
    for i, (num, head, body, fg) in enumerate(tasks):
        y = 1.88 + i * 1.42
        label(s, 0.94, y + 0.03, 0.55, num, PALE_TEAL if fg == TEAL else PALE_AMBER, fg)
        text(s, 1.73, y, 2.62, 0.40, head, size=17, fill=NAVY, bold=True)
        text(s, 4.40, y, 7.80, 0.77, body, size=14, fill=INK)
        if i < 2:
            line(s, 1.19, y + 0.48, 1.19, y + 1.34, LINE, 1.2)
    rect(s, 0.92, 6.30, 11.44, 0.48, PALE_AMBER, rounded=True)
    text(s, 1.12, 6.39, 11.0, 0.27,
         '350 积分不是 350 元；先确认可兑换的产品和券规则，再决定主机与 MaaS 支出。', size=12, fill=AMBER, bold=True)

    # Validate geometry before saving.
    for slide_no, slide in enumerate(prs.slides, 1):
        for shape in slide.shapes:
            if shape.left < 0 or shape.top < 0 or shape.left + shape.width > prs.slide_width or shape.top + shape.height > prs.slide_height:
                raise ValueError(f'slide {slide_no}: shape outside slide bounds')
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    prs.save(OUTPUT)
    print(f'Wrote {OUTPUT.relative_to(ROOT)} ({len(prs.slides)} editable slides)')


if __name__ == '__main__':
    build()
