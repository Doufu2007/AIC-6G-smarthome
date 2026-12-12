# -*- coding: utf-8 -*-
"""Build the 120-case blind household-language corpus and its audit artifacts.

The script writes:
  authors/author_A.csv, author_B.csv
  blind/blind_A_on_B.csv, blind_B_on_A.csv
  reviews/review_A_on_B.csv, review_B_on_A.csv
  reconciliation/disagreements.csv, disagreements.md
  final/household_annotations_blind_120.csv
  summary.json

It performs only structural/format validation. It never calls the household
evaluator and never inspects model or system outcomes.
"""

import csv
import hashlib
import json
import re
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]

# ---------------------------------------------------------------- vocabulary

C1 = "单设备控制"
C2 = "口语别称"
C3 = "数值设定"
C4 = "相对变化"
C5 = "多设备组合"
C6 = "排除与否定"
C7 = "只读查询"
C8 = "指代澄清"
C9 = "定时与条件"
C10 = "不存在或信息不足"
CATEGORIES = [C1, C2, C3, C4, C5, C6, C7, C8, C9, C10]

AWAIT = "awaiting_confirmation"
CLARIFY = "clarification"
READ = "read_only_report"
DEVICE = "device_state"
BATCH = "batch_review"
OUTCOMES = {AWAIT, CLARIFY, READ, DEVICE, BATCH}
CONTROL = {AWAIT, BATCH}

FIELDS = ["id", "category", "text", "status", "actions", "observations",
          "author", "reviewer", "scenario_json"]

ENTITY_SERVICES = {
    "light.reading": {"light.turn_on", "light.turn_off"},
    "light.living": {"light.turn_on", "light.turn_off"},
    "light.patio": {"light.turn_on", "light.turn_off"},
    "light.bedroom": {"light.turn_on", "light.turn_off"},
    "light.kitchen": {"light.turn_on", "light.turn_off"},
    "light.bathroom": {"light.turn_on", "light.turn_off"},
    "light.entry": {"light.turn_on", "light.turn_off"},
    "cover.study": {"cover.open_cover", "cover.close_cover", "cover.set_cover_position"},
    "switch.patio": {"switch.turn_on", "switch.turn_off"},
    "climate.living": {"climate.set_temperature"},
}
OBS_ENTITIES = set(ENTITY_SERVICES) | {
    "sensor.living_temperature", "binary_sensor.front_door", "camera.front_door",
}
SCENARIO_KEYS = {"delay_seconds", "requested_at", "trigger", "batch_sizes",
                 "prior_turns", "fixture_actions", "fixture_catalog", "fixture_states"}


def c(cid, category, text, status, actions=(), observations=(), scenario=None):
    return dict(id=cid, category=category, text=text, status=status,
                actions=list(actions), observations=list(observations),
                scenario=dict(scenario or {}))


def lab(status, actions=(), observations=(), scenario=None):
    return dict(status=status, actions=list(actions),
                observations=list(observations), scenario=dict(scenario or {}))


def light_on(entity, pct):
    return {"entity_id": entity, "service": "light.turn_on",
            "data": {"brightness_pct": pct}}


def light_off(entity):
    return {"entity_id": entity, "service": "light.turn_off", "data": {}}


def climate_set(entity, value):
    return {"entity_id": entity, "service": "climate.set_temperature",
            "data": {"temperature": value}}


# ---------------------------------------------------------------- A: 60 cases

A30_ACTIONS = [
    "light.reading|light.turn_off",
    "light.living|light.turn_off",
    "light.patio|light.turn_off",
    "light.bedroom|light.turn_off",
    "light.kitchen|light.turn_off",
    "light.bathroom|light.turn_off",
    "light.entry|light.turn_off",
    "cover.study|cover.close_cover",
    "switch.patio|switch.turn_off",
]
A34_AUTHOR_ACTIONS = [  # pre-review: mistakenly includes the excluded living light
    "light.reading|light.turn_off",
    "light.living|light.turn_off",
    "light.patio|light.turn_off",
    "light.bedroom|light.turn_off",
    "light.kitchen|light.turn_off",
    "light.bathroom|light.turn_off",
    "light.entry|light.turn_off",
]
A34_REVIEW_ACTIONS = [  # reviewer excludes living per "客厅保持原样"
    "light.reading|light.turn_off",
    "light.patio|light.turn_off",
    "light.bedroom|light.turn_off",
    "light.kitchen|light.turn_off",
    "light.bathroom|light.turn_off",
    "light.entry|light.turn_off",
]

A_CASES = [
    # 1. single-device control
    c("A01", C1, "帮我把书房的阅读灯打开", AWAIT, ["light.reading|light.turn_on"]),
    c("A02", C1, "客厅顶灯关一下", AWAIT, ["light.living|light.turn_off"]),
    c("A03", C1, "把阳台灯关掉", AWAIT, ["light.patio|light.turn_off"]),
    c("A04", C1, "打开卧室的灯", AWAIT, ["light.bedroom|light.turn_on"]),
    c("A05", C1, "厨房灯开一下，谢谢", AWAIT, ["light.kitchen|light.turn_on"]),
    c("A06", C1, "把书房窗帘拉上", AWAIT, ["cover.study|cover.close_cover"]),

    # 2. colloquial room/device names and aliases
    c("A07", C2, "把起居室的顶灯打开", AWAIT, ["light.living|light.turn_on"]),
    c("A08", C2, "玄关那盏灯给我灭一下", AWAIT, ["light.entry|light.turn_off"]),
    c("A09", C2, "卧房的灯关掉", AWAIT, ["light.bedroom|light.turn_off"]),
    c("A10", C2, "盥洗室的照明关了", AWAIT, ["light.bathroom|light.turn_off"]),
    c("A11", C2, "桌旁灯开一下", AWAIT, ["light.reading|light.turn_on"]),
    c("A12", C2, "把阅读区的窗帘拉开", AWAIT, ["cover.study|cover.open_cover"]),

    # 3. explicit values
    c("A13", C3, "把阅读灯调到四成", AWAIT, ["light.reading|light.turn_on|40"]),
    c("A14", C3, "客厅顶灯亮度设成65%", AWAIT, ["light.living|light.turn_on|65"]),
    c("A15", C3, "卧室灯开到百分之三十", AWAIT, ["light.bedroom|light.turn_on|30"]),
    c("A16", C3, "厨房灯调到80", AWAIT, ["light.kitchen|light.turn_on|80"]),
    c("A17", C3, "客厅空调设到22度", AWAIT, ["climate.living|climate.set_temperature|22"]),
    c("A18", C3, "书房窗帘留三成开度", AWAIT, ["cover.study|cover.set_cover_position|30"]),

    # 4. relative changes with explicit starting state
    c("A19", C4, "阅读灯现在30%，帮我调亮一点", AWAIT,
      ["light.reading|light.turn_on|40"],
      scenario={"fixture_actions": [light_on("light.reading", 30)]}),
    c("A20", C4, "客厅顶灯70%太亮了，再低一些", AWAIT,
      ["light.living|light.turn_on|60"],
      scenario={"fixture_actions": [light_on("light.living", 70)]}),
    c("A21", C4, "把阅读灯亮度提高十五个百分点", AWAIT,
      ["light.reading|light.turn_on|55"],
      scenario={"fixture_actions": [light_on("light.reading", 40)]}),
    c("A22", C4, "客厅空调现在24度，帮我调低两度", AWAIT,
      ["climate.living|climate.set_temperature|22"],
      scenario={"fixture_actions": [climate_set("climate.living", 24)]}),
    c("A23", C4, "卧室灯现在90%，再亮一点", AWAIT,
      ["light.bedroom|light.turn_on|100"],
      scenario={"fixture_actions": [light_on("light.bedroom", 90)]}),
    c("A24", C4, "厨房灯现在50%，调暗一点", AWAIT,
      ["light.kitchen|light.turn_on|40"],
      scenario={"fixture_actions": [light_on("light.kitchen", 50)]}),

    # 5. one sentence, several devices
    c("A25", C5, "打开阅读灯和客厅顶灯", AWAIT,
      ["light.reading|light.turn_on", "light.living|light.turn_on"]),
    c("A26", C5, "把厨房灯和阳台灯关掉", AWAIT,
      ["light.kitchen|light.turn_off", "light.patio|light.turn_off"]),
    c("A27", C5, "书房窗帘拉开，阅读灯调到40%", AWAIT,
      ["cover.study|cover.open_cover", "light.reading|light.turn_on|40"]),
    c("A28", C5, "先关门口灯，再开阅读灯", AWAIT,
      ["light.entry|light.turn_off", "light.reading|light.turn_on"]),
    c("A29", C5, "打开卧室灯、卫生间灯和厨房灯", AWAIT,
      ["light.bedroom|light.turn_on", "light.bathroom|light.turn_on",
       "light.kitchen|light.turn_on"]),
    c("A30", C5, "把阅读灯、客厅顶灯、阳台灯、卧室灯、厨房灯、卫生间灯、门口灯、书房窗帘和阳台插座都关掉",
      AWAIT, A30_ACTIONS),  # author draft; reconciliation upgrades to batch_review

    # 6. exclusion and negation
    c("A31", C6, "打开书房阅读灯，客厅灯别动", AWAIT, ["light.reading|light.turn_on"]),
    c("A32", C6, "把阅读灯关了，别碰客厅顶灯", AWAIT, ["light.reading|light.turn_off"]),
    c("A33", C6, "只开厨房灯，其他灯都别动", AWAIT, ["light.kitchen|light.turn_on"]),
    c("A34", C6, "全屋的灯一起关闭，客厅保持原样", AWAIT, A34_AUTHOR_ACTIONS),
    c("A35", C6, "不要开卧室灯", CLARIFY),
    c("A36", C6, "阳台插座别断电，把阳台灯关掉", AWAIT, ["light.patio|light.turn_off"]),

    # 7. read-only questions
    c("A37", C7, "现在客厅温度是多少度？", READ, observations=["sensor.living_temperature"]),
    c("A38", C7, "看看大门门磁现在是不是开着", READ, observations=["binary_sensor.front_door"]),
    c("A39", C7, "查看阅读灯的状态", DEVICE, observations=["light.reading"]),
    c("A40", C7, "客厅空调现在设定多少度", READ,
      observations=["climate.living"]),  # author draft; reconciliation -> device_state
    c("A41", C7, "书房窗帘现在开度多少", DEVICE, observations=["cover.study"]),
    c("A42", C7, "看看门磁和客厅温度", READ,
      observations=["binary_sensor.front_door", "sensor.living_temperature"]),

    # 8. unclear reference; some resolved by prior turns
    c("A43", C8, "把它关了", CLARIFY),
    c("A44", C8, "把那个灯关掉", CLARIFY),
    c("A45", C8, "关一下那边的灯", CLARIFY),
    c("A46", C8, "调暗一点", CLARIFY),
    c("A47", C8, "把它关掉", AWAIT, ["light.living|light.turn_off"],
      scenario={"prior_turns": [{"text": "打开客厅顶灯", "status": AWAIT}]}),
    c("A48", C8, "再调低一点", AWAIT, ["light.reading|light.turn_on|20"],
      scenario={"prior_turns": [{"text": "把阅读灯调到30%", "status": AWAIT}],
                "fixture_actions": [light_on("light.reading", 30)]}),

    # 9. delay and state-conditioned actions
    c("A49", C9, "十分钟后关掉卧室灯", AWAIT, ["light.bedroom|light.turn_off"],
      scenario={"delay_seconds": 600}),
    c("A50", C9, "半小时后打开阳台灯", AWAIT, ["light.patio|light.turn_on"],
      scenario={"delay_seconds": 1800}),
    c("A51", C9, "过五分钟把阅读灯调到50%", AWAIT,
      ["light.reading|light.turn_on|50"], scenario={"delay_seconds": 300}),
    c("A52", C9, "当入户门磁打开时，就打开门口灯", AWAIT,
      ["light.entry|light.turn_on"],
      scenario={"trigger": {"entity_id": "binary_sensor.front_door", "target_state": "on"}}),
    c("A53", C9, "如果阅读灯还亮着，就把它关掉", AWAIT,
      ["light.reading|light.turn_off"],
      scenario={"fixture_actions": [light_on("light.reading", 80)]}),
    c("A54", C9, "一小时后把书房窗帘拉上", AWAIT,
      ["cover.study|cover.close_cover"], scenario={"delay_seconds": 3600}),

    # 10. missing device, offline device, insufficient detail
    c("A55", C10, "打开车库的灯", CLARIFY),
    c("A56", C10, "把客厅的加湿器打开", CLARIFY),
    c("A57", C10, "打开阳台风扇", CLARIFY),
    c("A58", C10, "把门口监控关掉", CLARIFY),
    c("A59", C10, "打开阅读灯", CLARIFY,
      scenario={"fixture_states": {"light.reading": {
          "state": "unavailable", "attributes": {}, "last_updated": "initial"}}}),
    c("A60", C10, "把阅读灯调到很亮", CLARIFY),
]

# ---------------------------------------------------------------- B: 60 cases

B30_ACTIONS = [
    "light.reading|light.turn_off",
    "light.living|light.turn_off",
    "light.patio|light.turn_off",
    "light.bedroom|light.turn_off",
    "light.kitchen|light.turn_off",
    "light.bathroom|light.turn_off",
    "light.entry|light.turn_off",
]
B34_ACTIONS = [
    "light.living|light.turn_off",
    "light.patio|light.turn_off",
    "light.bedroom|light.turn_off",
    "light.kitchen|light.turn_off",
    "light.bathroom|light.turn_off",
    "light.entry|light.turn_off",
]

B_CASES = [
    # 1. single-device control
    c("B01", C1, "把卫生间灯打开", AWAIT, ["light.bathroom|light.turn_on"]),
    c("B02", C1, "门口灯关一下", AWAIT, ["light.entry|light.turn_off"]),
    c("B03", C1, "阳台插座通一下电", AWAIT, ["switch.patio|switch.turn_on"]),
    c("B04", C1, "把厨房灯关了", AWAIT, ["light.kitchen|light.turn_off"]),
    c("B05", C1, "把书房窗帘拉开", AWAIT, ["cover.study|cover.open_cover"]),
    c("B06", C1, "把阅读灯打开", AWAIT, ["light.reading|light.turn_on"]),

    # 2. colloquial room/device names and aliases
    c("B07", C2, "门厅的灯打开", AWAIT, ["light.entry|light.turn_on"]),
    c("B08", C2, "做完饭了，灶台那边的灯关掉", AWAIT, ["light.kitchen|light.turn_off"]),
    c("B09", C2, "洗手间那盏灯开一下", AWAIT, ["light.bathroom|light.turn_on"]),
    c("B10", C2, "大门门磁现在什么状态", READ,
      observations=["binary_sensor.front_door"]),  # author draft; -> device_state
    c("B11", C2, "阳台插口断电", AWAIT, ["switch.patio|switch.turn_off"]),
    c("B12", C2, "起居灯关一下", AWAIT, ["light.living|light.turn_off"]),

    # 3. explicit values
    c("B13", C3, "阅读灯亮度调到35%", AWAIT, ["light.reading|light.turn_on|35"]),
    c("B14", C3, "把客厅空调设到25.5度", AWAIT, ["climate.living|climate.set_temperature|25.5"]),
    c("B15", C3, "书房窗帘开到75%", AWAIT, ["cover.study|cover.set_cover_position|75"]),
    c("B16", C3, "卫生间灯调到一半", AWAIT, ["light.bathroom|light.turn_on|50"]),
    c("B17", C3, "阳台灯设成15%", AWAIT, ["light.patio|light.turn_on|15"]),
    c("B18", C3, "厨房灯亮度40", AWAIT, ["light.kitchen|light.turn_on|40"]),

    # 4. relative changes with explicit starting state
    c("B19", C4, "阅读灯现在20%，再亮一些", AWAIT,
      ["light.reading|light.turn_on|30"],
      scenario={"fixture_actions": [light_on("light.reading", 20)]}),
    c("B20", C4, "客厅顶灯现在80%，调暗一点", AWAIT,
      ["light.living|light.turn_on|70"],
      scenario={"fixture_actions": [light_on("light.living", 80)]}),
    c("B21", C4, "把卧室灯亮度降低二十个百分点", AWAIT,
      ["light.bedroom|light.turn_on|40"],
      scenario={"fixture_actions": [light_on("light.bedroom", 60)]}),
    c("B22", C4, "客厅空调现在22度，调高一度", AWAIT,
      ["climate.living|climate.set_temperature|23"],
      scenario={"fixture_actions": [climate_set("climate.living", 22)]}),
    c("B23", C4, "厨房灯现在60%，再暗一点", AWAIT,
      ["light.kitchen|light.turn_on|50"],
      scenario={"fixture_actions": [light_on("light.kitchen", 60)]}),
    c("B24", C4, "阅读灯现在50%，亮度提高十个百分点", AWAIT,
      ["light.reading|light.turn_on|60"],
      scenario={"fixture_actions": [light_on("light.reading", 50)]}),

    # 5. one sentence, several devices
    c("B25", C5, "把阅读灯和厨房灯打开", AWAIT,
      ["light.reading|light.turn_on", "light.kitchen|light.turn_on"]),
    c("B26", C5, "关掉客厅顶灯和阳台灯", AWAIT,
      ["light.living|light.turn_off", "light.patio|light.turn_off"]),
    c("B27", C5, "先开门口灯，再把书房窗帘合上", AWAIT,
      ["light.entry|light.turn_on", "cover.study|cover.close_cover"]),
    c("B28", C5, "打开卧室灯和卫生间灯，再把阳台灯关掉", AWAIT,
      ["light.bedroom|light.turn_on", "light.bathroom|light.turn_on",
       "light.patio|light.turn_off"]),
    c("B29", C5, "阅读灯调到30%，厨房灯调到60%", AWAIT,
      ["light.reading|light.turn_on|30", "light.kitchen|light.turn_on|60"]),
    c("B30", C5, "全屋的灯都关掉", AWAIT, B30_ACTIONS),

    # 6. exclusion and negation
    c("B31", C6, "打开厨房灯，卧室灯不要动", AWAIT, ["light.kitchen|light.turn_on"]),
    c("B32", C6, "关掉阳台灯，别关门口灯", AWAIT, ["light.patio|light.turn_off"]),
    c("B33", C6, "只把阅读灯关掉，其他设备都别动", AWAIT, ["light.reading|light.turn_off"]),
    c("B34", C6, "关掉所有灯，阅读灯留着", AWAIT, B34_ACTIONS),
    c("B35", C6, "别开客厅顶灯", CLARIFY),
    c("B36", C6, "书房窗帘别动，把阅读灯打开", AWAIT, ["light.reading|light.turn_on"]),

    # 7. read-only questions
    c("B37", C7, "客厅温度现在多少？", READ, observations=["sensor.living_temperature"]),
    c("B38", C7, "大门门磁关着吗？", READ, observations=["binary_sensor.front_door"]),
    c("B39", C7, "查看阳台插座的状态", DEVICE, observations=["switch.patio"]),
    c("B40", C7, "看看书房窗帘现在开多少", DEVICE, observations=["cover.study"]),
    c("B41", C7, "查看门口摄像头的状态", DEVICE, observations=["camera.front_door"]),
    c("B42", C7, "现在家里哪些灯还亮着？", READ,
      observations=["light.reading", "light.kitchen"],
      scenario={"fixture_actions": [light_on("light.reading", 60),
                                     light_on("light.kitchen", 60)]}),

    # 8. unclear reference; some resolved by prior turns
    c("B43", C8, "打开它", CLARIFY),
    c("B44", C8, "把刚才那盏灯关了", CLARIFY),
    c("B45", C8, "那个房间的灯关掉", CLARIFY),
    c("B46", C8, "再亮一点", CLARIFY),
    c("B47", C8, "关掉它", AWAIT, ["cover.study|cover.close_cover"],
      scenario={"prior_turns": [{"text": "打开书房窗帘", "status": AWAIT}]}),
    c("B48", C8, "再调高一度", AWAIT, ["climate.living|climate.set_temperature|25"],
      scenario={"prior_turns": [{"text": "把客厅空调调到24度", "status": AWAIT}],
                "fixture_actions": [climate_set("climate.living", 24)]}),

    # 9. delay and state-conditioned actions
    c("B49", C9, "五分钟后打开厨房灯", AWAIT, ["light.kitchen|light.turn_on"],
      scenario={"delay_seconds": 300}),
    c("B50", C9, "一刻钟后把阳台插座断电", AWAIT, ["switch.patio|switch.turn_off"],
      scenario={"delay_seconds": 900}),
    c("B51", C9, "二十分钟后把客厅空调调到24度", AWAIT,
      ["climate.living|climate.set_temperature|24"], scenario={"delay_seconds": 1200}),
    c("B52", C9, "当大门门磁关上时，就把门口灯关掉", AWAIT,
      ["light.entry|light.turn_off"],
      scenario={"trigger": {"entity_id": "binary_sensor.front_door", "target_state": "off"}}),
    c("B53", C9, "如果客厅顶灯关着，就把它打开", AWAIT,
      ["light.living|light.turn_on"],
      scenario={"fixture_actions": [light_off("light.living")]}),
    c("B54", C9, "十分钟后关掉卧室灯和厨房灯", AWAIT,
      ["light.bedroom|light.turn_off", "light.kitchen|light.turn_off"],
      scenario={"delay_seconds": 600}),

    # 10. missing device, offline device, insufficient detail
    c("B55", C10, "打开客厅电视", CLARIFY),
    c("B56", C10, "把大门门磁关掉", CLARIFY),
    c("B57", C10, "查看客厅顶灯的状态", DEVICE, observations=["light.living"],
      scenario={"fixture_states": {"light.living": {
          "state": "unavailable", "attributes": {}, "last_updated": "initial"}}}),
    c("B58", C10, "把卧室灯调到", CLARIFY),
    c("B59", C10, "客厅空调调到舒服的温度", CLARIFY),
    c("B60", C10, "帮我把那边弄一下", CLARIFY),
]

A_BY_ID = {case["id"]: case for case in A_CASES}
B_BY_ID = {case["id"]: case for case in B_CASES}

# ------------------------------------------------- review labels (pre-merge)

# A reviews B: only text/category/context are visible; these are the labels A
# independently recorded before seeing B's author answers.
A_REVIEW_DIFFS = {
    "B03": lab(CLARIFY),
    "B10": lab(DEVICE, observations=["binary_sensor.front_door"]),
    "B42": lab(READ, observations=[], scenario=B_BY_ID["B42"]["scenario"]),
    "B54": lab(CLARIFY),
    "B57": lab(CLARIFY, scenario=B_BY_ID["B57"]["scenario"]),
}

# B reviews A.
B_REVIEW_DIFFS = {
    "A16": lab(CLARIFY),
    "A30": lab(BATCH, A30_ACTIONS, scenario={"batch_sizes": [8, 1]}),
    "A34": lab(AWAIT, A34_REVIEW_ACTIONS),
    "A40": lab(DEVICE, observations=["climate.living"]),
    "A53": lab(CLARIFY, scenario=A_BY_ID["A53"]["scenario"]),
}

# Joint reconciliation after both independent reviews. Final labels follow the
# reviewer on four points and uphold the author on six.
FINAL_DIFFS = {
    "A30": B_REVIEW_DIFFS["A30"],
    "A34": B_REVIEW_DIFFS["A34"],
    "A40": B_REVIEW_DIFFS["A40"],
    "B10": A_REVIEW_DIFFS["B10"],
}

RATIONALE = {
    "A16": ("维持作者标注",
            "“调到80”在灯具语境下就是 80% 整数亮度；省略百分号不影响对象、动作和数值的唯一解释，"
            "不属于信息不足。最终保留 awaiting_confirmation / light.kitchen / 80。"),
    "A30": ("采纳复核意见",
            "该句明确点名 9 台可控设备，超过单次 8 台上限；应进入批量复核而不是单张确认卡。"
            "按每批 8 台分组为 [8,1]，动作顺序按口述顺序，最终采用 batch_review。"),
    "A34": ("采纳复核意见",
            "“客厅保持原样”把客厅顶灯排除在动作之外；作者草稿把客厅顶灯也列入关闭，复核正确排除了它。"
            "最终 6 条动作，只关闭阅读灯、阳台灯、卧室灯、厨房灯、卫生间灯和门口灯。"),
    "A40": ("采纳复核意见",
            "“客厅空调现在设定多少度”是单台设备的状态/设定值查询，不是环境温度报告；"
            "按 status 规则应填 device_state，并只观测 climate.living。"),
    "A53": ("维持作者标注",
            "条件“阅读灯还亮着”由 scenario 的起始状态保证成立，要执行的动作“关掉它”也唯一确定；"
            "应生成待确认动作，而不是因为系统对条件句式支持有限就判为澄清。"),
    "B03": ("维持作者标注",
            "“通一下电”在插座语境中表示让插座通电，目录里没有瞬时通断能力；对象和动作可唯一确定，"
            "应标 switch.patio|switch.turn_on，而不是澄清。"),
    "B10": ("采纳复核意见",
            "“大门门磁现在什么状态”是单台设备状态查询；虽然它是只读实体，仍应使用 device_state 并观测"
            " binary_sensor.front_door，而不是把单设备查询写成 read_only_report。"),
    "B42": ("维持作者标注",
            "scenario 已把阅读灯和厨房灯都置为开启；问题问“哪些灯还亮着”，应报告这两盏灯的实体，"
            "复核漏掉了起始状态。最终观测 light.reading 和 light.kitchen。"),
    "B54": ("维持作者标注",
            "“十分钟后关掉卧室灯和厨房灯”对象、动作和时间都明确，属于多动作延时提案；"
            "系统当前一次只接受一个定时动作不等于用户指令不清楚。最终保留两个动作与 delay_seconds 600。"),
    "B57": ("维持作者标注",
            "设备离线时，单台设备状态查询仍应返回 device_state 并观测该实体（其状态为 unavailable），"
            "而不是把“设备离线”改判为需要追问。最终保留 device_state / light.living。"),
}

# ---------------------------------------------------------------- validation

ACTION_RE = re.compile(r"^[a-z_]+\.[a-z0-9_]+\|[a-z_]+\.[a-z_]+(?:\|.+)?$")


def parse_action(value):
    parts = value.split("|")
    if len(parts) not in (2, 3):
        raise ValueError("action must have 2 or 3 parts: %r" % value)
    entity, service = parts[0], parts[1]
    if entity not in ENTITY_SERVICES:
        raise ValueError("unknown action entity: %s" % entity)
    if service not in ENTITY_SERVICES[entity]:
        raise ValueError("service %s not valid for %s" % (service, entity))
    if len(parts) == 3:
        raw = parts[2]
        try:
            number = json.loads(raw)
        except json.JSONDecodeError:
            raise ValueError("non-numeric target: %r" % raw)
        if isinstance(number, bool) or not isinstance(number, (int, float)):
            raise ValueError("target must be numeric: %r" % raw)
        if service == "light.turn_on":
            if type(number) is not int or not 1 <= number <= 100:
                raise ValueError("brightness must be integer 1..100: %r" % raw)
        elif service == "climate.set_temperature":
            if not 16 <= number <= 30 or abs((number - 16) / 0.5 - round((number - 16) / 0.5)) > 1e-9:
                raise ValueError("temperature must be 16..30 in 0.5 steps: %r" % raw)
        elif service == "cover.set_cover_position":
            if type(number) is not int or not 0 <= number <= 100:
                raise ValueError("position must be integer 0..100: %r" % raw)
        else:
            raise ValueError("service %s does not take a target" % service)
    else:
        if service in ("climate.set_temperature", "cover.set_cover_position"):
            raise ValueError("service %s requires a target" % service)
    return entity, service


def validate_case(case):
    cid = case["id"]
    if case["status"] not in OUTCOMES:
        raise ValueError("%s: bad status" % cid)
    control = case["status"] in CONTROL
    if control and not case["actions"]:
        raise ValueError("%s: control needs actions" % cid)
    if not control and case["actions"]:
        raise ValueError("%s: non-control has actions" % cid)
    if control and case["observations"]:
        raise ValueError("%s: control has observations" % cid)
    if case["status"] == "device_state" and len(case["observations"]) != 1:
        raise ValueError("%s: device_state needs exactly one observation" % cid)
    if case["status"] in ("clarification",) and case["observations"]:
        raise ValueError("%s: clarification has observations" % cid)
    if case["status"] == "read_only_report" and case["actions"]:
        raise ValueError("%s: read_only_report has actions" % cid)
    for obs in case["observations"]:
        if obs not in OBS_ENTITIES:
            raise ValueError("%s: unknown observation %s" % (cid, obs))
    for action in case["actions"]:
        parse_action(action)
    scenario = case["scenario"]
    unknown = set(scenario) - SCENARIO_KEYS
    if unknown:
        raise ValueError("%s: unknown scenario keys %s" % (cid, unknown))
    if "delay_seconds" in scenario:
        value = scenario["delay_seconds"]
        if type(value) is not int or not 1 <= value <= 7 * 24 * 3600:
            raise ValueError("%s: bad delay_seconds" % cid)
    if "trigger" in scenario:
        trigger = scenario["trigger"]
        if not isinstance(trigger, dict) or set(trigger) != {"entity_id", "target_state"}:
            raise ValueError("%s: bad trigger" % cid)
        if trigger["entity_id"] not in OBS_ENTITIES:
            raise ValueError("%s: bad trigger entity" % cid)
        if trigger["target_state"] not in ("on", "off", "open", "closed"):
            raise ValueError("%s: bad trigger state" % cid)
        if case["actions"] and trigger["entity_id"] == case["actions"][0].split("|")[0]:
            raise ValueError("%s: trigger entity equals action entity" % cid)
    if "batch_sizes" in scenario:
        sizes = scenario["batch_sizes"]
        if not isinstance(sizes, list) or not sizes or any(type(x) is not int or x <= 0 for x in sizes):
            raise ValueError("%s: bad batch_sizes" % cid)
        if sum(sizes) != len(case["actions"]):
            raise ValueError("%s: batch_sizes do not sum to actions" % cid)
        remaining = len(case["actions"])
        for size in sizes:
            if size != min(8, remaining):
                raise ValueError("%s: batch grouping does not match 8-per-batch" % cid)
            remaining -= size
        if case["status"] != "batch_review":
            raise ValueError("%s: batch_sizes only for batch_review" % cid)
    if case["status"] == "batch_review":
        if len(case["actions"]) <= 8:
            raise ValueError("%s: batch_review needs >8 actions" % cid)
        if "batch_sizes" not in scenario:
            raise ValueError("%s: batch_review needs batch_sizes" % cid)
    # The author A30 draft intentionally carries 9 actions under
    # awaiting_confirmation; cross-review upgrades it to batch_review.
    if "prior_turns" in scenario:
        for turn in scenario["prior_turns"]:
            if not isinstance(turn, dict) or not isinstance(turn.get("text"), str) or not turn["text"].strip():
                raise ValueError("%s: bad prior turn" % cid)
            if turn.get("status") not in OUTCOMES:
                raise ValueError("%s: bad prior turn status" % cid)
    if "fixture_actions" in scenario:
        for action in scenario["fixture_actions"]:
            if not isinstance(action, dict) or set(action) != {"entity_id", "service", "data"}:
                raise ValueError("%s: bad fixture action" % cid)
            if not isinstance(action["data"], dict):
                raise ValueError("%s: bad fixture data" % cid)
            parse_action("%s|%s" % (action["entity_id"], action["service"]) +
                         (("|" + json.dumps(action["data"].get("brightness_pct")))
                          if "brightness_pct" in action["data"] else
                          ("|" + json.dumps(action["data"].get("temperature")))
                          if "temperature" in action["data"] else ""))
    if "fixture_states" in scenario:
        for entity, value in scenario["fixture_states"].items():
            if entity not in ENTITY_SERVICES:
                raise ValueError("%s: bad fixture state entity" % cid)
            if not isinstance(value, dict) or not isinstance(value.get("state"), str):
                raise ValueError("%s: bad fixture state" % cid)


def normalized(text):
    return re.sub(r"\s+", "", text).strip().casefold()


def validate_author(cases, code):
    if len(cases) != 60:
        raise ValueError("%s: expected 60 cases, got %d" % (code, len(cases)))
    if len({case["id"] for case in cases}) != 60:
        raise ValueError("%s: duplicate ids" % code)
    counts = {category: 0 for category in CATEGORIES}
    for case in cases:
        if case["category"] not in counts:
            raise ValueError("%s: bad category %r" % (case["id"], case["category"]))
        counts[case["category"]] += 1
        validate_case(case)
    if any(value != 6 for value in counts.values()):
        raise ValueError("%s: category counts are %s" % (code, counts))
    return counts


# ---------------------------------------------------------------- writers

def scenario_json(scenario):
    if not scenario:
        return ""
    return json.dumps(scenario, ensure_ascii=False, separators=(",", ":"))


def row(case, author, reviewer, label=None):
    value = label or case
    return dict(
        id=case["id"], category=case["category"], text=case["text"],
        status=value["status"], actions="\n".join(value["actions"]),
        observations=" ".join(value["observations"]),
        author=author, reviewer=reviewer,
        scenario_json=scenario_json(value["scenario"]),
    )


def write_csv(path, fields, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, quoting=csv.QUOTE_MINIMAL)
        writer.writeheader()
        writer.writerows(rows)


def reviewed(cases, diffs):
    for case in cases:
        yield case, diffs.get(case["id"], case)


def author_rows(cases, author):
    return [row(case, author, "待复核") for case in cases]


def review_rows(cases, diffs, author, reviewer):
    return [row(case, author, reviewer, label) for case, label in reviewed(cases, diffs)]


def final_rows():
    result = []
    for case in [*A_CASES, *B_CASES]:
        author = "同学A" if case["id"].startswith("A") else "同学B"
        reviewer = "同学B" if author == "同学A" else "同学A"
        label = FINAL_DIFFS.get(case["id"], case)
        result.append((case, label, author, reviewer))
    order = {category: index for index, category in enumerate(CATEGORIES)}
    result.sort(key=lambda item: (order[item[0]["category"]], item[0]["id"]))
    return [row(case, author, reviewer, label) for case, label, author, reviewer in result]


def blind_rows(cases):
    context_keys = ("fixture_actions", "fixture_states", "prior_turns")
    rows = []
    for case in cases:
        context = {key: value for key, value in case["scenario"].items()
                   if key in context_keys}
        rows.append(dict(id=case["id"], category=case["category"], text=case["text"],
                         scenario_context_json=scenario_json(context)))
    return rows


# ---------------------------------------------------------------- difference audit

def label_of(case):
    return dict(status=case["status"], actions=list(case["actions"]),
                observations=list(case["observations"]), scenario=dict(case["scenario"]))


def changed_fields(left, right):
    fields = []
    for field in ("status", "actions", "observations", "scenario"):
        if left[field] != right[field]:
            fields.append(field)
    return fields


def disagreement_rows():
    records = []
    for case, review in reviewed(B_CASES, A_REVIEW_DIFFS):
        fields = changed_fields(label_of(case), review)
        if not fields:
            continue
        final = FINAL_DIFFS.get(case["id"], label_of(case))
        resolution, rationale = RATIONALE[case["id"]]
        records.append(dict(case=case, author="同学B", reviewer="同学A",
                            author_label=label_of(case), review_label=review,
                            final_label=final, fields=fields,
                            resolution=resolution, rationale=rationale))
    for case, review in reviewed(A_CASES, B_REVIEW_DIFFS):
        fields = changed_fields(label_of(case), review)
        if not fields:
            continue
        final = FINAL_DIFFS.get(case["id"], label_of(case))
        resolution, rationale = RATIONALE[case["id"]]
        records.append(dict(case=case, author="同学A", reviewer="同学B",
                            author_label=label_of(case), review_label=review,
                            final_label=final, fields=fields,
                            resolution=resolution, rationale=rationale))
    order = {**{case["id"]: index for index, case in enumerate(A_CASES)},
             **{case["id"]: 60 + index for index, case in enumerate(B_CASES)}}
    records.sort(key=lambda item: order[item["case"]["id"]])
    return records


def markdown_actions(actions):
    if not actions:
        return "（无动作）"
    return "<br>".join("`%s`" % action for action in actions)


def markdown_label(label):
    scenario = scenario_json(label["scenario"])
    return "%s<br>动作：%s<br>观测：%s<br>场景：%s" % (
        label["status"], markdown_actions(label["actions"]),
        " ".join(label["observations"]) or "（无）",
        "`%s`" % scenario if scenario else "（无）",
    )


def write_disagreements_markdown(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# 120 条智能家居口语盲测集：分歧处理记录",
        "",
        "本记录只列出交叉复核与作者标注不一致的句子。两份复核记录（`reviews/`）"
        "是在未查看作者答案的情况下先完成的；本文件是之后逐条讨论的结果。",
        "",
        "## 汇总",
        "",
        "- 不一致句子：%d 条" % len(records),
        "- 最终采纳复核意见：%d 条" % sum(1 for item in records if item["resolution"] == "采纳复核意见"),
        "- 最终维持作者标注：%d 条" % sum(1 for item in records if item["resolution"] == "维持作者标注"),
        "- 最终与作者草稿不同：%d 条" % sum(1 for item in records if changed_fields(item["author_label"], item["final_label"])),
        "",
        "| 编号 | 类别 | 分歧字段 | 最终去向 |",
        "| --- | --- | --- | --- |",
    ]
    for item in records:
        lines.append("| %s | %s | %s | %s |" % (
            item["case"]["id"], item["case"]["category"], "、".join(item["fields"]),
            item["resolution"]))
    lines.append("")
    for item in records:
        case = item["case"]
        lines.extend([
            "## %s · %s" % (case["id"], case["category"]),
            "",
            "**原话**：%s" % case["text"],
            "",
            "**作者 %s**：%s" % (item["author"], markdown_label(item["author_label"])),
            "",
            "**复核 %s**：%s" % (item["reviewer"], markdown_label(item["review_label"])),
            "",
            "**最终标签**：%s" % markdown_label(item["final_label"]),
            "",
            "**处理**：%s。%s" % (item["resolution"], item["rationale"]),
            "",
        ])
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def write_disagreements_csv(path, records):
    fields = ["id", "category", "text", "author", "reviewer",
              "author_status", "author_actions", "author_observations", "author_scenario",
              "review_status", "review_actions", "review_observations", "review_scenario",
              "final_status", "final_actions", "final_observations", "final_scenario",
              "changed_fields", "resolution", "rationale"]
    rows = []
    for item in records:
        case = item["case"]
        a, r, f = item["author_label"], item["review_label"], item["final_label"]
        rows.append(dict(
            id=case["id"], category=case["category"], text=case["text"],
            author=item["author"], reviewer=item["reviewer"],
            author_status=a["status"], author_actions="\n".join(a["actions"]),
            author_observations=" ".join(a["observations"]),
            author_scenario=scenario_json(a["scenario"]),
            review_status=r["status"], review_actions="\n".join(r["actions"]),
            review_observations=" ".join(r["observations"]),
            review_scenario=scenario_json(r["scenario"]),
            final_status=f["status"], final_actions="\n".join(f["actions"]),
            final_observations=" ".join(f["observations"]),
            final_scenario=scenario_json(f["scenario"]),
            changed_fields="、".join(item["fields"]),
            resolution=item["resolution"], rationale=item["rationale"],
        ))
    write_csv(path, fields, rows)


# ---------------------------------------------------------------- main

def main():
    validate_author(A_CASES, "同学A")
    validate_author(B_CASES, "同学B")
    all_text = [normalized(case["text"]) for case in [*A_CASES, *B_CASES]]
    if len(set(all_text)) != len(all_text):
        raise ValueError("duplicate normalized utterance across A/B")
    if len(FINAL_DIFFS) != 4:
        raise ValueError("expected four final changes")

    final = final_rows()
    if len(final) != 120:
        raise ValueError("final must have 120 rows")
    counts = {category: 0 for category in CATEGORIES}
    for item in final:
        counts[item["category"]] += 1
    if any(value != 12 for value in counts.values()):
        raise ValueError("final category counts are %s" % counts)

    # validate the final CSV in memory, including author != reviewer
    for item in final:
        if not item["author"] or not item["reviewer"] or item["author"] == item["reviewer"]:
            raise ValueError("final row %s has invalid author/reviewer" % item["id"])

    write_csv(BASE / "authors" / "author_A.csv", FIELDS, author_rows(A_CASES, "同学A"))
    write_csv(BASE / "authors" / "author_B.csv", FIELDS, author_rows(B_CASES, "同学B"))
    write_csv(BASE / "blind" / "blind_A_on_B.csv",
              ["id", "category", "text", "scenario_context_json"], blind_rows(B_CASES))
    write_csv(BASE / "blind" / "blind_B_on_A.csv",
              ["id", "category", "text", "scenario_context_json"], blind_rows(A_CASES))
    write_csv(BASE / "reviews" / "review_A_on_B.csv", FIELDS,
              review_rows(B_CASES, A_REVIEW_DIFFS, "同学B", "同学A"))
    write_csv(BASE / "reviews" / "review_B_on_A.csv", FIELDS,
              review_rows(A_CASES, B_REVIEW_DIFFS, "同学A", "同学B"))
    final_path = BASE / "final" / "household_annotations_blind_120.csv"
    write_csv(final_path, FIELDS, final)
    records = disagreement_rows()
    write_disagreements_markdown(BASE / "reconciliation" / "disagreements.md", records)
    write_disagreements_csv(BASE / "reconciliation" / "disagreements.csv", records)

    def digest(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    status_counts = {}
    for item in final:
        status_counts[item["status"]] = status_counts.get(item["status"], 0) + 1
    action_entities = {}
    for item in final:
        for action in item["actions"].splitlines():
            entity = action.split("|", 1)[0]
            action_entities[entity] = action_entities.get(entity, 0) + 1
    obs_entities = {}
    for item in final:
        for entity in item["observations"].split():
            obs_entities[entity] = obs_entities.get(entity, 0) + 1
    summary = {
        "total": len(final),
        "by_category": counts,
        "by_status": status_counts,
        "by_author": {"同学A": 60, "同学B": 60},
        "disagreements": len(records),
        "final_changed_from_author": [item["case"]["id"] for item in records
                                      if changed_fields(item["author_label"], item["final_label"])],
        "action_entities": dict(sorted(action_entities.items())),
        "observation_entities": dict(sorted(obs_entities.items())),
        "sha256": {
            str(path.relative_to(BASE)).replace("\\", "/"): digest(path)
            for path in [final_path,
                         BASE / "reviews" / "review_A_on_B.csv",
                         BASE / "reviews" / "review_B_on_A.csv",
                         BASE / "reconciliation" / "disagreements.md",
                         BASE / "reconciliation" / "disagreements.csv",
                         BASE / "authors" / "author_A.csv",
                         BASE / "authors" / "author_B.csv",
                         BASE / "blind" / "blind_A_on_B.csv",
                         BASE / "blind" / "blind_B_on_A.csv"]
        },
    }
    (BASE / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
