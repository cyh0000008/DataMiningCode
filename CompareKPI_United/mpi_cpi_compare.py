#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Generate an MPI/CPI comparison workbook from base and target reports.

Supported input layouts:
  1. Latest unified reports:
       base/J6B/Unified_Longitudinal_Report_....xlsx
       target/J6B/Unified_Longitudinal_Report_....xlsx
       base/MMT/Unified_Longitudinal_Report_....xlsx
       target/MMT/Unified_Longitudinal_Report_....xlsx

     The summary sheet uses columns like:
       指标来源, 指标名称, 指标类型, 总里程(km), 总次数, 触发次数, MPI, CPI

  Old Longitudinal_CPI_Report workbooks are converted to the latest summary
  structure under .converted_reports/ before comparison.

  2. Legacy reports copied from CompareKPI:
       base/J6B/Topic_车型_开始日期_结束日期_软件版本.xlsx
       base/J6B/Can_车型_开始日期_结束日期_软件版本.xlsx
       target/J6B/Topic_车型_开始日期_结束日期_软件版本.xlsx
       target/J6B/Can_车型_开始日期_结束日期_软件版本.xlsx
"""

from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import sys
import unicodedata
import warnings
from copy import copy
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from mining_common.heavy_braking_scenes import PROFILE_SCENES, SCENE_NAMES, SCENE_RULES, metric_key
from mining_common.calibration import (FOLLOW_STOP_DYNAMICS, FOLLOW_START_JERK_LIMIT, JERK_INTENSITY, PROFILE_SCREENING, POWERTRAIN_RELEASE_THRESHOLDS, RELEASE_THRESHOLDS, powertrain_threshold)
from mining_common.brake_interface import MMT_ONLY_METRICS, normalize_brake_interface, metric_matches_interface
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter


SUMMARY_SHEET = "Sheet1"
MAPPING_SHEET = "信号对照表"
LEGACY_REPORT_PREFIX = "Longitudinal_CPI_Report"
LATEST_REPORT_PREFIX = "Unified_Longitudinal_Report"
REPORT_PREFIXES = (LATEST_REPORT_PREFIX, LEGACY_REPORT_PREFIX)
CONVERTED_REPORT_DIR = ".converted_reports"
DEFAULT_REPORT_DIR = "reports"
DEFAULT_TEMPLATE_DIR = "templates"

BASE_MPI_COL = "E"
BASE_CPI_COL = "F"
TARGET_MPI_COL = "G"
TARGET_CPI_COL = "H"
MISSING_DISPLAY = "\\"
REPORT_FONT_NAME = "微软雅黑"
DEFAULT_FONT_COLOR = "000000"
DEFAULT_ROW_HEIGHT = 18.0
MAX_ROW_HEIGHT = 160.0
ROW_HEIGHT_PER_LINE = 16.5

GREEN_FILL = PatternFill("solid", fgColor="C6EFCE")
RED_FILL = PatternFill("solid", fgColor="FFC7CE")
YELLOW_FILL = PatternFill("solid", fgColor="FFF2CC")
WHITE_FILL = PatternFill("solid", fgColor="FFFFFF")
HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
HEADER_FONT = Font(name=REPORT_FONT_NAME, bold=True, color="FFFFFF")


# 中文指标名 -> (legacy 结果文件类型, 英文指标名, 填入模板的指标类型列)
# unified 格式会忽略 legacy 类型，只按英文指标名 + MPI/CPI 查找。
SIGNAL_MAP: dict[str, tuple[str, str, str]] = {
    **{label: ("can", metric_key(scene), "MPI") for scene, label in SCENE_NAMES.items()},
    "制动跳变导致的实车加速度抖动": ("can", "acc_brake_rapid_toggle_decel_jump_count", "MPI"),
    "刹停顿挫": ("topic", "stop_jerk", "CPI"),
    "起步最大加速度": ("topic", "stop2go_max_acc", "CPI"),
    "起步最大jerk": ("topic", "stop2go_max_jerk", "CPI"),
    "初段建立时间": ("topic", "stop2go_start_time", "CPI"),
    "起步加速建立时间": ("topic", "stop2go_max_acc_time", "CPI"),
    "弯道安全速度": ("topic", "curvature_min_speed", "CPI"),
    "弯道限速最大减速度": ("topic", "curvature_min_acc", "CPI"),
    "弯道限速减速舒适性": ("topic", "curvature_min_jerk", "CPI"),
    "坡道稳速抖动": ("topic", "slope_no_frnt_vel_fluct", "CPI"),
    "坡道控速稳定性": ("topic", "slope_no_frnt_acc", "CPI"),
    "坡道控速舒适性": ("topic", "slope_no_frnt_jerk", "CPI"),
    "跟车刹停最大减速度": ("topic", "follow_stop_max_acc", "CPI"),
    "跟车刹停距离": ("topic", "follow_stop_min_frntobj_dis", "CPI"),
    "跟车刹停舒适性": ("topic", "follow_stop_min_jerk", "CPI"),
    "跟车刹停反应": ("topic", "follow_stop_ttc", "CPI"),
    "跟车刹停风险": ("topic", "follow_stop_min_ttc_frntobj_dec", "CPI"),
    "跟车起步响应时延": ("topic", "follow_start_latency", "CPI"),
    "跟车起步舒适性": ("topic", "follow_start_jerk", "CPI"),
    "红灯刹停距停止线距离": ("topic", "redlight_stop_dis", "CPI"),
    "红灯刹停舒适性": ("topic", "redlight_min_jerk", "CPI"),
    "绿灯起步响应时延": ("topic", "traffic_light_stop2go_time", "CPI"),
    "绿灯起步最大加速度": ("topic", "traffic_light_stop2go_max_accel", "CPI"),
    "绿灯起步加速时间": ("topic", "traffic_light_stop2go_accel_time", "CPI"),
    "绿灯起步舒适性": ("topic", "traffic_light_stop2go_max_jerk", "CPI"),
    "溜车": ("can", "acc_rollback_count", "MPI"),
    "无前车稳速未达到SetSpeed": ("can", "acc_set_speed_reach", "MPI"),
    "不合理低速": ("can", "acc_unreasonable_low_speed_count", "MPI"),
    "点刹": ("can", "acc_brake_tap_count", "MPI"),
    "重制动": ("can", "acc_heavy_braking_count", "MPI"),
    "顿挫": ("can", "acc_jerkiness", "MPI"),
    "Override后顿挫": ("can", "acc_jerkiness_after_override_release", "MPI"),
    "Override后重制动": ("can", "acc_heavy_braking_after_override_release_count", "MPI"),
    "行车断握手": ("can", "acc_lost_arbitration", "MPI"),
    "驱动扭矩响应超调": ("can", "drive_torque_response_overshoot", "MPI"),
    "制动扭矩响应超调": ("can", "brake_torque_response_overshoot", "MPI"),
    "驱动扭矩响应不足": ("can", "drive_torque_response_insufficient", "MPI"),
    "制动扭矩响应不足": ("can", "brake_torque_response_insufficient", "MPI"),
    "驱动扭矩响应过慢": ("can", "drive_torque_response_slow", "MPI"),
    "制动扭矩响应过慢": ("can", "brake_torque_response_slow", "MPI"),
    "ABS触发关联ACC退出": ("can", "acc_exit_after_abs", "MPI"),
    "TCS触发关联ACC退出": ("can", "acc_exit_after_tcs", "MPI"),
    "VSE触发关联ACC退出": ("can", "acc_exit_after_vse", "MPI"),
    "进Override后顿挫": ("can", "acc_override_brake_request_jerkiness", "MPI"),
    "起步顿挫": ("can", "acc_start_no_override_jerkiness", "MPI"),
}

REPORT_PROFILE_J6B = "J6B"
REPORT_PROFILE_MMT = "MMT"
REPORT_PROFILES = (REPORT_PROFILE_J6B, REPORT_PROFILE_MMT)

POWERTRAIN_PHEV = "PHEV"
POWERTRAIN_BEV = "BEV"
POWERTRAIN_EREV = "EREV"
POWERTRAIN_ICE = "ICE"
POWERTRAIN_TYPES = (POWERTRAIN_ICE, POWERTRAIN_PHEV, POWERTRAIN_BEV, POWERTRAIN_EREV)
DEFAULT_POWERTRAIN_TYPE = POWERTRAIN_PHEV

RELEASE_FONT_COLORS = {
    "可准出": "008000",
    "不满足准出": "FF0000",
    "样本不足，无法判定": "9C6500",
    "数据缺失或无效，无法判定": "9C6500",
    "未配置准出标准": "666666",
}

# J6B 保留当前 J6B 配置需要的指标；MMT 使用完整模板。
J6B_METRIC_NAMES = frozenset(
    {
        "刹停顿挫",
        "制动跳变导致的实车加速度抖动",
        "起步最大加速度",
        "起步最大jerk",
        "初段建立时间",
        "起步加速建立时间",
        "弯道安全速度",
        "弯道限速最大减速度",
        "弯道限速减速舒适性",
        "坡道稳速抖动",
        "坡道控速稳定性",
        "坡道控速舒适性",
        "跟车刹停最大减速度",
        "跟车刹停距离",
        "跟车刹停舒适性",
        "跟车刹停反应",
        "跟车刹停风险",
        "跟车起步响应时延",
        "跟车起步舒适性",
        "溜车",
        "无前车稳速未达到SetSpeed",
        "不合理低速",
        "点刹",
        "重制动",
        *(SCENE_NAMES[key] for key in PROFILE_SCENES["J6B"]),
        "顿挫",
        "Override后顿挫",
        "Override后重制动",
        "行车断握手",
        "驱动扭矩响应超调",
        "制动扭矩响应超调",
        "驱动扭矩响应不足",
        "制动扭矩响应不足",
        "驱动扭矩响应过慢",
        "制动扭矩响应过慢",
        "ABS触发关联ACC退出",
        "TCS触发关联ACC退出",
        "VSE触发关联ACC退出",
        "进Override后顿挫",
        "起步顿挫",
    }
)

J6B_CURVE_MPI_METRICS = {
    "弯道安全速度": "curvature_min_speed",
    "弯道限速最大减速度": "curvature_min_acc",
    "弯道限速减速舒适性": "curvature_min_jerk",
}


PROFILE_SIGNAL_MAP_OVERRIDES: dict[str, dict[str, tuple[str, str, str]]] = {
    REPORT_PROFILE_J6B: {
        "顿挫": ("can", "acc_torque_jerkiness_count", "MPI"),
        **{name: ("can", key, "MPI") for name, key in J6B_CURVE_MPI_METRICS.items()},
    },
}


METRIC_STANDARDS: dict[str, str] = {
    "驱动扭矩响应超调": "Fx；观察全段要求IACCATC_ACCAct=1且IACCATCS_RqStat=1；目标扭矩稳定后1s内，响应持续60ms高于目标+max(200 Nm,10%目标)",
    "制动扭矩响应超调": "Fx；观察全段要求ACCAct1=1、AutBrkTp1=6、BrkngReqDenied=0；目标扭矩稳定后1s内，响应持续60ms高于目标+max(200 Nm,10%目标)",
    "驱动扭矩响应不足": "Fx；观察全段要求IACCATC_ACCAct=1且IACCATCS_RqStat=1；目标扭矩稳定后等待升扭350ms或降扭300ms，响应持续60ms低于目标−max(200 Nm,10%目标)",
    "制动扭矩响应不足": "Fx；观察全段要求ACCAct1=1、AutBrkTp1=6、BrkngReqDenied=0；目标扭矩稳定250ms后，响应持续60ms低于目标−max(200 Nm,10%目标)",
    "驱动扭矩响应过慢": "Fx；观察全段要求IACCATC_ACCAct=1且IACCATCS_RqStat=1；同方向请求与响应各自跨越20%变化量，连续确认60ms；ICE升扭延迟>350ms或降扭延迟>300ms，非ICE升降扭延迟>250ms计异常，请求状态有效期间继续观察",
    "制动扭矩响应过慢": "Fx；观察全段要求ACCAct1=1、AutBrkTp1=6、BrkngReqDenied=0；同方向请求与响应各自跨越20%变化量，连续确认60ms；响应延迟>250ms计异常，归零后仅在上述条件持续满足时继续观察",
    "ABS触发关联ACC退出": "ABS 激活时 ACC 已激活，且 1 s 内 ACC 退出，按关联退出事件计数",
    "TCS触发关联ACC退出": "TCS 激活时 ACC 已激活，且 1 s 内 ACC 退出，按关联退出事件计数",
    "VSE触发关联ACC退出": "VSE 激活时 ACC 已激活，且 1 s 内 ACC 退出，按关联退出事件计数",

    "制动跳变导致的实车加速度抖动": "ACC active且无override；AutoBrake 2→1→2，中间态≤0.10s，随后1s加速度极差>2.0m/s²",
    "刹停顿挫": "刹停前最多8s；实际加速度经Z轴自适应双向低通（7→6→5→4→1Hz）及0.4s稳健二次拟合jerk；稳定换向各≥3点且|jerk|>0.8；候选>0.5~4s；1s内峰谷差≥0.75m/s²；转折两侧0.45s内各变化≥0.30m/s²",
    "起步最大加速度": "1.0~3.0m/s2",
    "起步最大jerk": "<=3.5m/s3",
    "初段建立时间": "达到3.33m/s所需时间：1.0~3.5s",
    "起步加速建立时间": "首次acc>0.2到最大acc，仅限上限：J6B ICE≤4.5s、PHEV/BEV≤4.0s；MMT ICE≤4.0s、PHEV/BEV≤3.5s",
    "弯道安全速度": "sqrt(1.0*R)-2 ~ sqrt(2.9*R)+2m/s；SetSpeed<=sqrt(1.0*R)不判bad",
    "弯道限速最大减速度": ">=-2m/s2",
    "弯道限速减速舒适性": ">=-2m/s3",
    "坡道稳速抖动": "速度波动<=1m/s",
    "坡道控速稳定性": "|加速度|<=0.75m/s2",
    "坡道控速舒适性": "|jerk|<=1m/s3",
    "跟车刹停最大减速度": f"平滑峰值≥动态下限；动态下限=−max(旧下限幅值,初始制动需求+{FOLLOW_STOP_DYNAMICS['margin_mps2']:.2f}m/s²)；无法评估时沿用旧口径",
    "跟车刹停距离": "刹停完成时距前车距离，按动力形式选用对应标定范围",
    "跟车刹停舒适性": ">=-2m/s3",
    "跟车刹停反应": "TTC>=2.5s",
    "跟车刹停风险": "TTC>=1.5s",
    "跟车起步响应时延": "<=2.5s",
    "跟车起步舒适性": "最大jerk仅限上限：" + "；".join(f"{profile}≤{limit:g}m/s3" for profile, limit in FOLLOW_START_JERK_LIMIT.items()),
    "红灯刹停距停止线距离": "0~4m",
    "红灯刹停舒适性": ">=-2m/s3",
    "绿灯起步响应时延": "<=2.0s",
    "绿灯起步最大加速度": "1.0~2.3m/s2",
    "绿灯起步加速时间": "<=6.0s",
    "绿灯起步舒适性": "最大jerk≤2.5m/s3，无下限",
    "溜车": "ACC active/hold/前进挡，车速<=0.5kph且轮速非零，持续>=0.20s",
    "无前车稳速未达到SetSpeed": "ACC active且无override，场景>=8s、车速波动<=2kph，未达到SetSpeed",
    "不合理低速": "ACC active且无override，无前车风险/红灯停车/曲率限速；SetSpeed不变，表显车速>5kph且稳定>=8s，波动<1.5kph，SetSpeed-v_max>=8kph",
    "点刹": "ACC active且无override，无前车稳速或有前车稳定跟车中出现制动点刹；制动扭矩短脉冲0.08~1.50s，峰值突出>=180Nm，加速度下探>=0.2m/s2",
    "重制动": "ACC active且无override；主规则：1.6s内降幅>=3.0m/s2、斜率>=3.0m/s3，加速度<=-2.0m/s2持续>=0.20s，滤波jerk<=-2.0m/s3；补充：深短尖峰<=-2.7m/s2、降幅>=2.6m/s2、驻留<=0.12s、jerk<=-10，或深持续制动<=-2.7m/s2、降幅>=1.3m/s2、驻留>=0.35s、jerk<=-5",
    "顿挫": "仅统计排除Override后顿挫（释放后2s）、进Override后顿挫及起步顿挫（ACC激活后1s）场景后的顿挫；ACC active且无override，平滑加速度振荡幅值>=0.75、符号翻转>=1、候选时长>0.5s且<=4s，并通过驱动/制动扭矩校验",
    "Override后顿挫": "override释放后完整2s窗口（数据不足2s丢弃），窗口内持续ACC active且无再次override；按顿挫规则检测，按窗口计数",
    "Override后重制动": "释放后200ms内扭矩突变及重制动开始；制动扭矩速率≥2500Nm/s且增加≥120Nm，或驱动扭矩速率≤-1500Nm/s且减少≥80Nm；加速度<-2m/s2、jerk<-3m/s3，持续≥0.20s；突变后观察1s",
    "行车断握手": "ACC active且仲裁状态=2，持续>=5s",
    "进Override后顿挫": "ACC active且override中，油门>0，按顿挫规则；不限制制动请求加速度",
    "起步顿挫": "起步1s窗口内，按顿挫规则",
}
# J6B 专用标准只覆盖当前模板已有指标；不额外引入 J6B_UnifiedMining
# filters 中存在但模板未放入的指标。
J6B_METRIC_STANDARDS: dict[str, str] = {
    "ABS触发关联ACC退出": "ABS 激活时 ACC 已激活，且 1 s 内 ACC 退出，按关联退出事件计数",
    "TCS触发关联ACC退出": "TCS 激活时 ACC 已激活，且 1 s 内 ACC 退出，按关联退出事件计数",
    "VSE触发关联ACC退出": "VSE 激活时 ACC 已激活，且 1 s 内 ACC 退出，按关联退出事件计数",

    "弯道限速最大减速度": ">=-2.5m/s2",
    "弯道限速减速舒适性": ">=-2.5m/s3",
    "坡道稳速抖动": "速度波动<=1m/s",
    "坡道控速稳定性": "Z轴自适应低通后|加速度|<=1.0m/s2",
    "坡道控速舒适性": "|jerk|<=1.5m/s3",
    "跟车刹停舒适性": ">=-2.5m/s3",
    "跟车刹停风险": "TTC>=1.5s",
    "溜车": "ACC active，前进挡，车速<=0.5kph，轮速>=0.01，持续>=0.20s",
    "无前车稳速未达到SetSpeed": "ACC active且无override/前车/cutin，稳定>=8s、车速波动<=2kph，未达到SetSpeed",
    "不合理低速": "ACC active且无override/前车/cutin/曲率限速；SetSpeed波动<=0.1kph，表显车速>=5kph且稳定>=8s，波动<1.5kph，SetSpeed-v_max>=8kph",
    "点刹": "ACC active且无override；无前车稳速或稳定跟车中制动点刹。点刹：制动扭矩短脉冲0.08~1.50s、峰值突出>=180Nm、加速度下探>=0.2m/s2；无前车稳速：无前车/cutin、车速>5kph、稳定>=8s、车速波动<=2kph、SetSpeed波动<=0.1kph；稳定跟车：前车有效、距离5~100m、相对速度<=1.5m/s、稳定>=8s、车速波动<=5kph、前车距离波动<=10m",
    "重制动": "ACC active且无override；加速度<-2.0m/s2持续>=0.20s，1.0s回看窗内减速度跳变>=3.0m/s2且负向斜率>=3.0m/s3，相邻事件间隔<=0.50s合并",
    "顿挫": "仅统计排除Override后顿挫（释放后2s）、进Override后顿挫及起步顿挫（ACC激活后1s）场景后的顿挫；ACC active且无override，车速>0，候选时长>0.5s且<=4s，幅值>=0.75，符号翻转>=1，扭矩/jerk校验通过",
    "进Override后顿挫": "ACC active且override中，油门>0，按顿挫规则；不限制制动请求加速度",
}
PROFILE_METRIC_STANDARD_OVERRIDES: dict[str, dict[str, str]] = {
    REPORT_PROFILE_J6B: J6B_METRIC_STANDARDS,
}

# Labeled templates define independent standards for each powertrain.
POWERTRAIN_METRIC_STANDARD_OVERRIDES: dict[str, dict[str, dict[str, str]]] = {
    POWERTRAIN_PHEV: {},
    POWERTRAIN_BEV: {},
    POWERTRAIN_EREV: {},
    POWERTRAIN_ICE: {},
}

for _powertrain in POWERTRAIN_TYPES:
    for _profile in (REPORT_PROFILE_J6B, REPORT_PROFILE_MMT):
        _is_j6b = _profile == REPORT_PROFILE_J6B
        _is_ice = _powertrain == POWERTRAIN_ICE
        _build_upper = powertrain_threshold("stop2go_max_acc_time", _profile, _powertrain)
        _fluct_upper = powertrain_threshold("slope_no_frnt_vel_fluct" if _is_j6b else "slope_no_front_scene", _profile, _powertrain)
        _distance_lower, _distance_upper = powertrain_threshold("follow_stop_min_frntobj_dis", _profile, _powertrain)
        _distance_range = f"{_distance_lower:g}~{_distance_upper:g}m"
        _standards = {
            "Override后重制动": (
                "释放后200ms内扭矩突变和重制动开始；制动速率≥2500Nm/s且增≥120Nm或驱动速率≤-1500Nm/s且降≥80Nm；"
                + ("平滑加速度<-2m/s2且jerk<-3m/s3同时持续≥0.20s" if _is_j6b else
                   "自适应低通后加速度<-2m/s2持续≥0.20s，段内平滑jerk<-3m/s3")
                + "；突变后最多1s"
            ),
            "起步加速建立时间": f"<={_build_upper:g}s",
            "跟车起步舒适性": f"最大jerk<={FOLLOW_START_JERK_LIMIT[_profile]:g}m/s3",
            "坡道稳速抖动": (
                f"车速半极差<={_fluct_upper:g}m/s" if _is_j6b
                else f"仪表车速极差<={_fluct_upper:g}km/h"
            ),
            "坡道控速稳定性": "Z轴自适应低通后" + f"|加速度|<={PROFILE_SCREENING['slope_no_frnt_acc'][_profile]:g}m/s2",
            "坡道控速舒适性": f"|jerk|<={PROFILE_SCREENING['slope_no_frnt_jerk'][_profile]:g}m/s3",
            "跟车刹停距离": _distance_range,
            "弯道安全速度": (
                "sqrt(1.0*R)-2 ~ sqrt(2.9*R)+2m/s；SetSpeed<=sqrt(1.0*R)不判bad"
            ),
            "弯道限速最大减速度": f">={PROFILE_SCREENING['curvature_min_acc'][_profile]:g}m/s2",
            "弯道限速减速舒适性": f">={PROFILE_SCREENING['curvature_min_jerk'][_profile]:g}m/s3",
        }
        if not _is_j6b:
            _standards["绿灯起步舒适性"] = "最大jerk<=2.5m/s3"
        from mining_common.jerk_screening import (
            J6B_OSCILLATION_MAX_SECONDS, J6B_OSCILLATION_MIN_LEG_MPS2,
            J6B_OSCILLATION_MIN_HIGHPASS_PEAK_MPS2,
        )

        waveform = (
            "实际加速度经Z轴自适应双向低通，0.4s稳健二次拟合jerk用于辨认方向。"
            "两条分支任一通过。两者均要求至少2个连续完整周期，每方向至少3点越过±0.8m/s³。"
            "连续纵向振荡分支要求"
            f"0.5s<窗口时长≤{J6B_OSCILLATION_MAX_SECONDS:g}s，"
            f"单程变化≥{J6B_OSCILLATION_MIN_LEG_MPS2:.2f}m/s²。"
            "旧版加速度分支要求0.5s<窗口时长≤4s，单程变化≥0.30m/s²，"
            f"正jerk≥{JERK_INTENSITY['min_positive_jerk_peak']:g}、"
            f"负jerk≤{JERK_INTENSITY['max_negative_jerk_peak']:g}、"
            f"|jerk|P95≥{JERK_INTENSITY['min_abs_jerk_p95']:g}m/s³。"
            "旧版分支还要求内部峰谷与前后各0.45秒处的加速度差均≥0.30m/s²，"
            "超出候选窗口时取窗口边界。两条分支均要求每周期1秒内峰谷差≥0.75m/s²。"
            f"连续振荡分支高通峰值≥{J6B_OSCILLATION_MIN_HIGHPASS_PEAK_MPS2:.2f}m/s²，"
            f"旧版分支高通峰值≥{JERK_INTENSITY['min_highpass_accel_peak']:.2f}m/s²，"
            f"高通RMS≥{JERK_INTENSITY['min_highpass_accel_rms']:g}m/s²。连续振荡分支的Fx和Ax均以加速度波形判定。"
        )
        _standards["刹停顿挫"] = "刹停前最多8s；" + waveform
        if not _is_j6b:
            waveform += (
                "旧版分支Ax不使用扭矩；Fx要求驱动/制动扭矩幅值≥80/120Nm，"
                "正/负jerk峰附近±0.18s内驱动/制动扭矩上升速率≥1500/2500Nm/s。"
            )
        start_window = 3 if not _is_j6b and _is_ice else 1
        _standards.update({
            "顿挫": f"ACC active且无override、车速>0；排除override释放后2s及起步{start_window}s；" + waveform,
            "Override后顿挫": "释放后完整2s内持续active且无再次override；不足2s丢弃，按窗口计数；" + waveform,
            "进Override后顿挫": "ACC active且override中、油门>0、车速>0；" + waveform,
            "起步顿挫": f"ACC激活后{start_window}s内、无override、车速>0；" + waveform,
        })
        POWERTRAIN_METRIC_STANDARD_OVERRIDES[_powertrain][_profile] = _standards


def resolve_signal_mapping(cn_name: str, report_profile: str) -> tuple[str, str, str] | None:
    normalized_name = normalize(cn_name)
    profile_overrides = PROFILE_SIGNAL_MAP_OVERRIDES.get(report_profile, {})
    mapping = profile_overrides.get(normalized_name) or SIGNAL_MAP.get(normalized_name)
    if normalized_name in SCENE_NAMES.values() and normalized_name not in {
        SCENE_NAMES[key] for key in PROFILE_SCENES[report_profile]
    }:
        return None
    if report_profile == REPORT_PROFILE_J6B and mapping and mapping[1] in MMT_ONLY_METRICS:
        return None
    return mapping


def normalize_powertrain_type(value: str) -> str:
    key = normalize(value).upper().replace(" ", "")
    if key == "PHEV/BEV":
        warnings.warn("旧动力形式 PHEV/BEV 已迁移为 PHEV；纯电车辆请重新选择 BEV。", UserWarning)
        return POWERTRAIN_PHEV
    if key in POWERTRAIN_TYPES:
        return key
    raise ValueError(f"未知动力形式：{value}，可选：ICE、PHEV、BEV 或 EREV")


def resolve_metric_standard(
    cn_name: str,
    report_profile: str,
    powertrain_type: str = DEFAULT_POWERTRAIN_TYPE,
) -> str | None:
    normalized_name = normalize(cn_name)
    normalized_powertrain = normalize_powertrain_type(powertrain_type)
    powertrain_standard = POWERTRAIN_METRIC_STANDARD_OVERRIDES[normalized_powertrain].get(
        report_profile, {}
    ).get(normalized_name)
    if powertrain_standard is not None:
        return powertrain_standard
    profile_standard = PROFILE_METRIC_STANDARD_OVERRIDES.get(report_profile, {}).get(normalized_name)
    if profile_standard is not None:
        standard = profile_standard
    else:
        standard = METRIC_STANDARDS.get(normalized_name)
    if standard is None:
        return None
    return f"{normalized_powertrain}：{standard}"


@dataclass(frozen=True)
class ResultFile:
    side: str
    kind: str
    vehicle: str
    start_date: str
    end_date: str
    version: str
    path: Path

    @property
    def date_range(self) -> str:
        if self.start_date and self.end_date and self.start_date != self.end_date:
            return f"{self.start_date}-{self.end_date}"
        return self.start_date or self.end_date


@dataclass
class MetricValue:
    raw: Any = None
    number: float | None = None
    bad_case: float | None = None
    source_column: str = ""
    source_file: str = ""
    total: Any = None
    bad: Any = None


def normalize(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", "", str(value).strip())


def parse_date(token: str) -> str:
    digits = re.sub(r"\D", "", token)
    if len(digits) == 8:
        return digits
    return token


def format_date_token(match: re.Match[str]) -> str:
    return f"{match.group(1)}{match.group(2)}{match.group(3)}"


def extract_dates_from_text(text: str) -> list[str]:
    dates: list[str] = []
    patterns = (
        re.compile(r"(20\d{2})[-_]?(\d{2})[-_]?(\d{2})"),
        re.compile(r"(20\d{2})(\d{2})(\d{2})"),
    )
    for pattern in patterns:
        for match in pattern.finditer(text):
            value = format_date_token(match)
            if value not in dates:
                dates.append(value)
    return dates


def normalize_date_range_label(value: Any) -> str:
    dates = extract_dates_from_text(str(value or ""))
    if len(dates) >= 2:
        return f"{dates[0]}-{dates[1]}"
    if len(dates) == 1:
        return dates[0]
    return normalize(value)


def parse_legacy_filename(path: Path, side: str) -> ResultFile | None:
    parts = [part for part in path.stem.split("_") if part]
    if len(parts) < 5:
        return None
    kind = parts[0].lower()
    if kind not in {"topic", "can"}:
        return None
    return ResultFile(
        side=side,
        kind=kind,
        vehicle=parts[1],
        start_date=parse_date(parts[2]),
        end_date=parse_date(parts[3]),
        version="_".join(parts[4:]),
        path=path,
    )


def parse_named_report_filename(path: Path, side: str) -> ResultFile | None:
    # Anchor the date boundary: vehicle and software version may both contain hyphens.
    stem = re.sub(r" \(\d+\)$", "", path.stem)
    match = re.fullmatch(
        r"(?P<vehicle>.+?)-(?P<start>20\d{6})(?:[-~](?P<end>20\d{6}))?-(?P<version>.+)",
        stem,
    )
    if match:
        vehicle = re.sub(r"^(.+-\d+)-([A-Za-z0-9]+)$", r"\1 \2", match["vehicle"])
        return ResultFile(
            side=side, kind="unified", vehicle=vehicle,
            start_date=match["start"], end_date=match["end"] or match["start"],
            version=match["version"], path=path,
        )
    parts = [part for part in path.stem.split("_") if part]
    if len(parts) < 4 or parts[0].lower() in {"topic", "can"}:
        return None

    date_index = None
    for idx in range(1, len(parts) - 2):
        start_date = parse_date(parts[idx])
        end_date = parse_date(parts[idx + 1])
        if re.fullmatch(r"20\d{6}", start_date) and re.fullmatch(r"20\d{6}", end_date):
            date_index = idx
            break

    if date_index is None:
        return None

    return ResultFile(
        side=side,
        kind="unified",
        vehicle="_".join(parts[:date_index]),
        start_date=parse_date(parts[date_index]),
        end_date=parse_date(parts[date_index + 1]),
        version="_".join(parts[date_index + 2:]),
        path=path,
    )


def load_manifest(report_path: Path) -> dict[str, Any]:
    manifest_path = report_path.with_name("run_manifest.json")
    if not manifest_path.exists():
        return {}
    try:
        with manifest_path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def infer_vehicle(report_path: Path, manifest: dict[str, Any], side: str) -> str:
    for text in manifest.get("input_paths", []):
        match = re.search(r"([A-Za-z]\d+[A-Za-z]*)[_-]?Data", str(text))
        if match:
            return match.group(1)

    skip_names = {
        "base",
        "target",
        "dataminingresult",
        "comparekpi_united",
        "comparekpi",
    }
    for parent in [report_path.parent, *report_path.parents]:
        name = parent.name.strip()
        if not name or name.lower() in skip_names or any(name.startswith(prefix) for prefix in REPORT_PREFIXES):
            continue
        match = re.match(r"([A-Za-z]+\d+[A-Za-z0-9]*)", name)
        if match:
            return match.group(1)
    return side


def infer_dates(report_path: Path, manifest: dict[str, Any]) -> tuple[str, str]:
    dates: list[str] = []
    for item in manifest.get("input_paths", []):
        for date in extract_dates_from_text(str(item)):
            if date not in dates:
                dates.append(date)
    if not dates:
        dates = extract_dates_from_text(report_path.stem)
    if not dates:
        return "", ""
    dates = sorted(dates)
    return dates[0], dates[-1]


def infer_version(report_path: Path, manifest: dict[str, Any]) -> str:
    created_at = manifest.get("created_at")
    if isinstance(created_at, str) and created_at:
        try:
            return datetime.fromisoformat(created_at).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            return created_at

    for prefix in REPORT_PREFIXES:
        match = re.search(
            rf"{re.escape(prefix)}_(\d{{4}}-\d{{2}}-\d{{2}})_(\d{{2}}-\d{{2}}-\d{{2}})",
            report_path.stem,
        )
        if match:
            return f"{match.group(1)} {match.group(2).replace('-', ':')}"
    return report_path.stem


def make_unified_result(side: str, report_path: Path) -> ResultFile:
    filename_info = parse_named_report_filename(report_path, side)
    if filename_info is not None:
        return filename_info

    manifest = load_manifest(report_path)
    start_date, end_date = infer_dates(report_path, manifest)
    return ResultFile(
        side=side,
        kind="unified",
        vehicle=infer_vehicle(report_path, manifest, side),
        start_date=start_date,
        end_date=end_date,
        version=infer_version(report_path, manifest),
        path=report_path,
    )


def is_candidate_report(path: Path) -> bool:
    if path.suffix.lower() != ".xlsx":
        return False
    if path.name.startswith("~$"):
        return False
    if path.name.lower() == "bad_case_report.xlsx":
        return False
    return True


def report_sort_key(path: Path) -> tuple[int, float, str]:
    if parse_named_report_filename(path, "") is not None:
        preferred = 0
    elif any(path.stem.startswith(prefix) for prefix in REPORT_PREFIXES):
        preferred = 1
    else:
        preferred = 2
    try:
        mtime = path.stat().st_mtime
    except OSError:
        mtime = 0
    return preferred, -mtime, path.name.lower()


def resolve_unified_report_path(folder_or_file: Path) -> Path:
    if folder_or_file.is_file():
        if not is_candidate_report(folder_or_file):
            raise ValueError(f"不是可读取的汇总报告：{folder_or_file}")
        return folder_or_file
    if not folder_or_file.exists():
        raise FileNotFoundError(f"未找到路径：{folder_or_file}")

    direct = [path for path in folder_or_file.glob("*.xlsx") if is_candidate_report(path)]
    nested = [
        path
        for prefix in REPORT_PREFIXES
        for path in folder_or_file.glob(f"{prefix}*/*.xlsx")
        if is_candidate_report(path)
    ]
    candidates = direct + nested
    if not candidates:
        raise FileNotFoundError(f"{folder_or_file} 中未找到 unified 汇总报告")
    return sorted(candidates, key=report_sort_key)[0]


def find_legacy_reports(folder: Path, side: str) -> dict[str, ResultFile]:
    reports: dict[str, ResultFile] = {}
    if not folder.exists() or not folder.is_dir():
        return reports
    for path in folder.glob("*.xlsx"):
        if path.name.startswith("~$"):
            continue
        info = parse_legacy_filename(path, side)
        if info:
            reports.setdefault(info.kind, info)
    return reports


def find_side_reports(
    root: Path,
    side: str,
    input_path: Path | None,
    required: bool = True,
) -> dict[str, ResultFile]:
    folder_or_file = input_path if input_path is not None else root / side
    if not folder_or_file.is_absolute():
        folder_or_file = root / folder_or_file
    folder_or_file = folder_or_file.resolve()

    legacy_reports = find_legacy_reports(folder_or_file, side)
    if {"topic", "can"}.issubset(legacy_reports):
        return legacy_reports

    try:
        report_path = resolve_unified_report_path(folder_or_file)
    except FileNotFoundError:
        if not required:
            return {}
        raise
    return {"unified": make_unified_result(side, report_path)}


def profile_dir_name(report_profile: str) -> str:
    return report_profile.replace("+", "P").replace(" ", "_")


def default_side_input_path(root: Path, side: str, report_profile: str) -> Path:
    return root / side / profile_dir_name(report_profile)


def default_template_path(root: Path, report_profile: str) -> Path:
    return root / DEFAULT_TEMPLATE_DIR / f"template_{profile_dir_name(report_profile)}.xlsx"


def parse_metric_number(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    match = re.search(r"-?\d+(?:\.\d+)?", text.replace(",", ""))
    if not match:
        return None
    return float(match.group(0))


def parse_bad_case_from_metric(value: Any) -> float | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    text = (
        text.replace("（", "(")
        .replace("）", ")")
        .replace("／", "/")
        .replace(",", "")
    )
    match = re.search(r"\(([^()]*)\)", text)
    if not match:
        return None
    parts = match.group(1).split("/")
    if len(parts) < 2:
        return None
    bad_match = re.search(r"-?\d+(?:\.\d+)?", parts[-1].strip())
    if not bad_match:
        return None
    return float(bad_match.group(0))


def display_raw(value: MetricValue) -> Any:
    return value.raw if value.raw not in (None, "") else MISSING_DISPLAY


def pick_summary_sheet(wb):
    for name in ("所有指标统计汇总", "汇总", "Summary", "summary"):
        if name in wb.sheetnames:
            return wb[name]
    return wb.worksheets[0]


def get_header_col(headers: dict[str, int], candidates: tuple[str, ...]) -> int | None:
    for candidate in candidates:
        key = normalize(candidate).lower()
        if key in headers:
            return headers[key]
    return None


def find_header(ws) -> tuple[int, dict[str, int]]:
    for row_idx, row in enumerate(ws.iter_rows(min_row=1, max_row=10, values_only=True), start=1):
        headers: dict[str, int] = {}
        for col_idx, value in enumerate(row, start=1):
            key = normalize(value).lower()
            if key:
                headers[key] = col_idx
        if get_header_col(headers, ("指标名称", "metric", "signal")) is not None:
            return row_idx, headers
    raise ValueError(f"{ws.title} 未找到“指标名称”表头")


def is_latest_summary_headers(headers: dict[str, int]) -> bool:
    required = ("指标来源", "指标名称", "指标类型", "总里程(km)", "总次数", "触发次数")
    return all(normalize(name).lower() in headers for name in required) and (
        normalize("MPI").lower() in headers or normalize("CPI").lower() in headers
    )


def is_old_value_summary_headers(headers: dict[str, int]) -> bool:
    required = ("指标类型", "指标名称", "指标值")
    return all(normalize(name).lower() in headers for name in required) and not is_latest_summary_headers(headers)


def needs_latest_report_conversion(path: Path) -> bool:
    wb = load_workbook(path, data_only=True, read_only=True)
    try:
        ws = pick_summary_sheet(wb)
        _, headers = find_header(ws)
        return is_old_value_summary_headers(headers)
    finally:
        wb.close()


def metric_source_from_type(metric_type: str) -> str:
    return "can" if metric_type.upper() == "MPI" else "topic"


def parse_total_distance_from_metric(value: Any) -> float | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    text = (
        text.replace("（", "(")
        .replace("）", ")")
        .replace("／", "/")
        .replace(",", "")
    )
    match = re.search(r"\(([^()/]+)/(?:[^()]*)\)", text)
    if not match:
        return None
    try:
        return float(match.group(1).strip())
    except ValueError:
        return None


def parse_metric_parenthetical(value: Any) -> tuple[float | None, float | None]:
    if value is None:
        return None, None
    text = str(value).strip()
    if not text:
        return None, None
    text = (
        text.replace("（", "(")
        .replace("）", ")")
        .replace("／", "/")
        .replace(",", "")
    )
    match = re.search(r"\(([^()]*)\)", text)
    if not match:
        return None, None
    parts = match.group(1).split("/")
    if len(parts) < 2:
        return None, None
    try:
        total = float(parts[0].strip())
    except ValueError:
        total = None
    try:
        bad = float(parts[-1].strip())
    except ValueError:
        bad = None
    return total, bad


def find_comparison_date_groups(ws) -> list[dict[str, Any]]:
    header_offset = 0
    while normalize(ws.cell(2 + header_offset, 1).value) in {"动力形式", "制动接口"}:
        header_offset += 1
    groups: list[dict[str, Any]] = []
    for col in range(1, max(1, ws.max_column)):
        mpi_label = normalize(ws.cell(4 + header_offset, col).value).upper()
        cpi_label = normalize(ws.cell(4 + header_offset, col + 1).value).upper()
        if (mpi_label, cpi_label) != ("MPI", "CPI"):
            continue
        date_range = normalize_date_range_label(ws.cell(2 + header_offset, col).value)
        if not date_range:
            continue
        start_date, end_date = split_date_range(date_range)
        groups.append(
            {
                "start_col": col,
                "vehicle": ws.cell(1, col).value or "",
                "date_range": f"{start_date}-{end_date}" if start_date and end_date else date_range,
                "start_date": start_date,
                "end_date": end_date,
                "version": ws.cell(3 + header_offset, col).value or "",
            }
        )
    return groups


def select_comparison_date_group(ws, requested_date_range: str | None) -> dict[str, Any] | None:
    groups = find_comparison_date_groups(ws)
    if not groups:
        return None

    if requested_date_range:
        requested = normalize_date_range_label(requested_date_range)
        for group in groups:
            if normalize_date_range_label(group["date_range"]) == requested:
                return group
        raise ValueError(
            f"{ws.parent.path if hasattr(ws.parent, 'path') else ws.title} 中未找到日期组：{requested_date_range}"
        )

    return sorted(groups, key=lambda item: (item["end_date"], item["start_date"], item["start_col"]))[-1]


def convert_comparison_report_to_latest(
    input_path: Path,
    output_path: Path,
    requested_date_range: str | None,
    report_profile: str,
) -> tuple[Path, ResultFile] | None:
    src_wb = load_workbook(input_path, data_only=True)
    try:
        if SUMMARY_SHEET in src_wb.sheetnames:
            ws = src_wb[SUMMARY_SHEET]
        else:
            ws = src_wb.worksheets[0]
        group = select_comparison_date_group(ws, requested_date_range)
        if group is None:
            return None

        output_path.parent.mkdir(parents=True, exist_ok=True)
        out_wb = Workbook()
        try:
            out_ws = out_wb.active
            out_ws.title = "所有指标统计汇总"
            latest_headers = ["指标来源", "指标名称", "指标类型", "总里程(km)", "总次数", "触发次数", "MPI", "CPI"]
            out_ws.append(latest_headers)
            for cell in out_ws[1]:
                cell.fill = HEADER_FILL
                cell.font = HEADER_FONT

            for row in range(6, ws.max_row + 1):
                cn_name = normalize(ws.cell(row, 2).value)
                mapping = resolve_signal_mapping(cn_name, report_profile)
                if not cn_name or mapping is None:
                    continue
                kind, english_name, _ = mapping
                for metric_type, source_col in (("MPI", group["start_col"]), ("CPI", group["start_col"] + 1)):
                    raw_value = ws.cell(row, source_col).value
                    if raw_value in (None, "", MISSING_DISPLAY):
                        continue
                    total_value, bad_value = parse_metric_parenthetical(raw_value)
                    out_ws.append(
                        [
                            kind,
                            english_name,
                            metric_type,
                            total_value if metric_type == "MPI" else None,
                            total_value,
                            bad_value,
                            raw_value if metric_type == "MPI" else None,
                            raw_value if metric_type == "CPI" else None,
                        ]
                    )

            for idx, width in enumerate([12, 38, 12, 14, 12, 12, 20, 20], start=1):
                out_ws.column_dimensions[get_column_letter(idx)].width = width
            out_ws.freeze_panes = "A2"
            out_ws.auto_filter.ref = out_ws.dimensions
            out_wb.save(output_path)
        finally:
            out_wb.close()

        info = ResultFile(
            side="",
            kind="unified",
            vehicle=str(group["vehicle"]),
            start_date=str(group["start_date"]),
            end_date=str(group["end_date"]),
            version=str(group["version"]),
            path=output_path,
        )
        return output_path, info
    finally:
        src_wb.close()


def safe_sheet_title(title: str, used: set[str]) -> str:
    clean = re.sub(r"[\[\]:*?/\\]", "_", title)[:31]
    if not clean:
        clean = "Sheet"
    candidate = clean
    suffix = 1
    while candidate in used:
        suffix_text = f"_{suffix}"
        candidate = f"{clean[:31 - len(suffix_text)]}{suffix_text}"
        suffix += 1
    used.add(candidate)
    return candidate


def copy_cell_style(source, target) -> None:
    if source.has_style:
        target._style = copy(source._style)
    target.font = copy(source.font)
    target.fill = copy(source.fill)
    target.border = copy(source.border)
    target.alignment = copy(source.alignment)
    target.number_format = source.number_format
    target.protection = copy(source.protection)


def convert_old_report_to_latest(input_path: Path, output_path: Path) -> Path:
    if output_path.exists() and output_path.stat().st_mtime >= input_path.stat().st_mtime:
        return output_path

    output_path.parent.mkdir(parents=True, exist_ok=True)
    src_wb = load_workbook(input_path)
    try:
        summary_ws = pick_summary_sheet(src_wb)
        header_row, headers = find_header(summary_ws)
        if not is_old_value_summary_headers(headers):
            return input_path

        name_col = get_header_col(headers, ("指标名称", "metric", "signal"))
        type_col = get_header_col(headers, ("指标类型", "category", "type"))
        total_col = get_header_col(headers, ("总Case之和", "总次数", "total", "总里程(km)"))
        bad_col = get_header_col(headers, ("Bad Case之和", "触发次数", "bad", "badcase"))
        value_col = get_header_col(headers, ("指标值", "value", "metricvalue"))
        if name_col is None or type_col is None or value_col is None:
            return input_path

        out_wb = Workbook()
        try:
            out_ws = out_wb.active
            out_ws.title = "所有指标统计汇总"
            latest_headers = ["指标来源", "指标名称", "指标类型", "总里程(km)", "总次数", "触发次数", "MPI", "CPI"]
            out_ws.append(latest_headers)
            for cell in out_ws[1]:
                cell.fill = HEADER_FILL
                cell.font = HEADER_FONT

            for source_row in summary_ws.iter_rows(min_row=header_row + 1):
                metric_name = normalize(source_row[name_col - 1].value)
                metric_type = normalize(source_row[type_col - 1].value).upper()
                if not metric_name or metric_type not in {"MPI", "CPI"}:
                    continue

                raw_value = source_row[value_col - 1].value
                total_value = source_row[total_col - 1].value if total_col else None
                bad_value = source_row[bad_col - 1].value if bad_col else None
                out_ws.append(
                    [
                        metric_source_from_type(metric_type),
                        metric_name,
                        metric_type,
                        parse_total_distance_from_metric(raw_value),
                        total_value,
                        bad_value,
                        raw_value if metric_type == "MPI" else None,
                        raw_value if metric_type == "CPI" else None,
                    ]
                )

            for idx, width in enumerate([12, 38, 12, 14, 12, 12, 20, 20], start=1):
                out_ws.column_dimensions[get_column_letter(idx)].width = width
            out_ws.freeze_panes = "A2"
            out_ws.auto_filter.ref = out_ws.dimensions

            used_titles = {"所有指标统计汇总"}
            for src_ws in src_wb.worksheets:
                if src_ws.title == summary_ws.title:
                    continue
                parts = src_ws.title.split("_", 1)
                if len(parts) == 2 and parts[0].upper() in {"MPI", "CPI"}:
                    prefix = "can" if parts[0].upper() == "MPI" else "topic"
                    new_title = safe_sheet_title(f"{prefix}__{parts[1]}", used_titles)
                else:
                    new_title = safe_sheet_title(src_ws.title, used_titles)
                dst_ws = out_wb.create_sheet(new_title)
                skip_first_col = normalize(src_ws.cell(1, 1).value) == normalize("指标类型")
                for row in src_ws.iter_rows():
                    for cell in row:
                        if skip_first_col and cell.column == 1:
                            continue
                        target_col = cell.column - 1 if skip_first_col else cell.column
                        dst_cell = dst_ws.cell(cell.row, target_col)
                        dst_cell.value = cell.value
                        copy_cell_style(cell, dst_cell)
                for col_idx, col_dim in src_ws.column_dimensions.items():
                    if skip_first_col and col_idx == "A":
                        continue
                    target_idx = get_column_letter(max(1, src_ws[col_idx + "1"].column - (1 if skip_first_col else 0)))
                    dst_ws.column_dimensions[target_idx].width = col_dim.width

            out_wb.save(output_path)
        finally:
            out_wb.close()
    finally:
        src_wb.close()

    return output_path


def prepare_latest_reports(
    root: Path,
    report_profile: str,
    side: str,
    reports: dict[str, ResultFile],
    source_date_range: str | None = None,
) -> dict[str, ResultFile]:
    prepared: dict[str, ResultFile] = {}
    converted_root = root / CONVERTED_REPORT_DIR / profile_dir_name(report_profile) / side
    for kind, info in reports.items():
        if kind != "unified":
            prepared[kind] = info
            continue
        comparison_date_token = normalize_date_range_label(source_date_range or "").replace("-", "_")
        if comparison_date_token:
            comparison_output = (
                converted_root / f"{info.path.stem}_{comparison_date_token}_latest.xlsx"
            )
        else:
            comparison_output = converted_root / f"{info.path.stem}_latest.xlsx"
        comparison_result = convert_comparison_report_to_latest(
            info.path, comparison_output, source_date_range, report_profile
        )
        if comparison_result is not None:
            converted_path, selected_info = comparison_result
            prepared[kind] = replace(selected_info, side=info.side, path=converted_path)
            continue
        if needs_latest_report_conversion(info.path):
            output_path = converted_root / info.path.name
            converted_path = convert_old_report_to_latest(info.path, output_path)
            prepared[kind] = replace(info, path=converted_path)
        else:
            prepared[kind] = info
    return prepared


def row_value(row: tuple[Any, ...], col_idx: int | None) -> Any:
    if col_idx is None:
        return None
    if col_idx - 1 >= len(row):
        return None
    return row[col_idx - 1]


def make_metric_value(
    raw: Any,
    source_col: int,
    info: ResultFile,
    total_value: Any,
    bad_value: Any,
) -> MetricValue:
    parsed_bad = parse_bad_case_from_metric(raw)
    return MetricValue(
        raw=raw,
        number=parse_metric_number(raw),
        bad_case=parsed_bad if parsed_bad is not None else parse_metric_number(bad_value),
        source_column=get_column_letter(source_col),
        source_file=info.path.name,
        total=total_value,
        bad=bad_value,
    )


def load_metric_values(info: ResultFile) -> dict[str, dict[str, MetricValue]]:
    wb = load_workbook(info.path, data_only=True, read_only=True)
    ws = pick_summary_sheet(wb)
    header_row, headers = find_header(ws)

    name_col = get_header_col(headers, ("指标名称", "metric", "signal"))
    source_kind_col = get_header_col(headers, ("指标来源", "source", "sourcekind", "kind"))
    type_col = get_header_col(headers, ("指标类型", "category", "type"))
    value_col = get_header_col(headers, ("指标值", "value", "metricvalue"))
    total_col = get_header_col(headers, ("总Case之和", "总次数", "total", "总里程(km)"))
    bad_col = get_header_col(headers, ("Bad Case之和", "触发次数", "bad", "badcase"))
    mpi_col = get_header_col(headers, ("MPI",))
    cpi_col = get_header_col(headers, ("CPI",))

    if name_col is None:
        wb.close()
        raise ValueError(f"{info.path} 未找到“指标名称”列")
    if value_col is None and mpi_col is None and cpi_col is None:
        wb.close()
        raise ValueError(f"{info.path} 未找到“指标值”或 MPI/CPI 列")

    values: dict[str, dict[str, MetricValue]] = {}
    for row in ws.iter_rows(min_row=header_row + 1, values_only=True):
        metric = normalize(row_value(row, name_col))
        if not metric:
            continue
        source_kind = normalize(row_value(row, source_kind_col)).lower()
        metric_keys: list[tuple[str, bool]] = []
        if source_kind:
            metric_keys.append((f"{source_kind}::{metric}", True))
        metric_keys.append((metric, not source_kind))
        total_value = row_value(row, total_col)
        bad_value = row_value(row, bad_col)

        def store_metric_value(metric_type: str, metric_value: MetricValue) -> None:
            for metric_key, allow_overwrite in metric_keys:
                metric_values = values.setdefault(metric_key, {})
                if allow_overwrite or metric_type not in metric_values:
                    metric_values[metric_type] = metric_value

        if value_col is not None and type_col is not None:
            metric_type = normalize(row_value(row, type_col)).upper()
            if metric_type in {"MPI", "CPI"}:
                raw = row_value(row, value_col)
                store_metric_value(
                    metric_type,
                    make_metric_value(raw, value_col, info, total_value, bad_value),
                )
            continue

        if mpi_col is not None:
            raw = row_value(row, mpi_col)
            store_metric_value(
                "MPI",
                make_metric_value(raw, mpi_col, info, total_value, bad_value),
            )
        if cpi_col is not None:
            raw = row_value(row, cpi_col)
            store_metric_value(
                "CPI",
                make_metric_value(raw, cpi_col, info, total_value, bad_value),
            )

    wb.close()
    return values


def get_value(
    datasets: dict[tuple[str, str], dict[str, dict[str, MetricValue]]],
    side: str,
    kind: str,
    english_name: str,
    metric_type: str,
) -> MetricValue:
    metric_key = normalize(english_name)
    source_metric_key = f"{normalize(kind).lower()}::{metric_key}"
    for dataset_kind in (kind, "unified"):
        by_metric = datasets.get((side, dataset_kind), {})
        for lookup_key in (source_metric_key, metric_key):
            values = by_metric.get(lookup_key, {})
            preferred = values.get(metric_type)
            if preferred and preferred.raw not in (None, ""):
                return preferred
            if metric_type == "MPI" and metric_key in J6B_CURVE_MPI_METRICS.values():
                continue  # Historical CPI values are not interchangeable with mileage-based MPI.
            for fallback in ("MPI", "CPI"):
                candidate = values.get(fallback)
                if candidate and candidate.raw not in (None, ""):
                    return candidate
    return MetricValue()


def compare_metric(base: MetricValue, target: MetricValue) -> tuple[str, float | None, float | None, str]:
    number_diff = (
        target.number - base.number
        if base.number is not None and target.number is not None
        else None
    )
    bad_diff = (
        target.bad_case - base.bad_case
        if base.bad_case is not None and target.bad_case is not None
        else None
    )

    if base.raw in (None, "") or target.raw in (None, ""):
        return "缺失", number_diff, bad_diff, "缺少base或target数据"

    if base.bad_case is not None and target.bad_case is not None:
        if base.bad_case == 0 and target.bad_case == 0:
            return "一致", number_diff, bad_diff, "base和target bad case均为0"
        if target.bad_case == 0:
            return "提升", number_diff, bad_diff, "target bad case为0"
        if base.bad_case == 0:
            return "降低", number_diff, bad_diff, "base bad case为0"

    if number_diff is not None:
        if abs(number_diff) < 1e-12:
            return "持平", number_diff, bad_diff, "MPI/CPI数值相同"
        if number_diff > 0:
            return "提升", number_diff, bad_diff, "MPI/CPI数值提升"
        return "降低", number_diff, bad_diff, "MPI/CPI数值降低"

    if base.bad_case is not None and target.bad_case is not None:
        if target.bad_case < base.bad_case:
            return "提升", number_diff, bad_diff, "target bad case更少"
        if target.bad_case > base.bad_case:
            return "降低", number_diff, bad_diff, "target bad case更多"
        return "持平", number_diff, bad_diff, "base和target bad case相同"

    if number_diff is None:
        return "无法比较", number_diff, bad_diff, "缺少可比较数值"


def assess_release(
    value: MetricValue, threshold: float | None, metric_type: str, *, require_zero_exposure: bool = False,
) -> str:
    if threshold is None:
        return "未配置准出标准"
    text = "" if value.raw is None else str(value.raw).strip()
    invalid = "数据缺失或无效，无法判定"
    if not text or re.search(r"\bn\s*=", text):
        return invalid
    total, bad = parse_metric_parenthetical(text)
    if total is not None and bad is not None:
        prefix = text.replace("（", "(").split("(", 1)[0].strip().replace(",", "")
        if (
            re.fullmatch(r"(?:>=|>|≥)?\s*\d+(?:\.\d+)?", prefix) is None
            or not math.isfinite(total) or not math.isfinite(bad)
            or total < 0 or bad < 0 or not bad.is_integer()
            or (metric_type == "CPI" and bad > total)
        ):
            return invalid
        if total == 0:
            return "样本不足，无法判定" if bad == 0 else invalid
        if bad == 0:
            return "样本不足，无法判定" if require_zero_exposure and total < threshold else "可准出"
        return "可准出" if total / bad >= threshold else "不满足准出"

    # Bare numeric legacy results remain usable; never extract a number from N/A or n=.
    match = re.fullmatch(r"(>=|>|≥)?\s*(\d+(?:\.\d+)?)", text.replace(",", ""))
    if match is None:
        return invalid
    number = float(match.group(2))
    if not math.isfinite(number):
        return invalid
    if number >= threshold:
        return "可准出"
    if match.group(1):
        return "样本不足，无法判定"
    return "不满足准出"


def write_release_columns(ws) -> None:
    for col, label in (
        (9, "Base准出标准"), (10, "Base准出结论"),
        (11, "Target准出标准"), (12, "Target准出结论"),
    ):
        cell = ws.cell(5, col, label)
        copy_cell_style(ws["D5"], cell)
        cell.comment = Comment(
            "按本报告动力形式判断。CPI=总次数/Bad Case；MPI=总里程(km)/Bad Case。"
            "零Bad时，CPI总次数或MPI总里程大于0即可准出；等于0时样本不足。"
            "未配置标准、缺失数据及历史测量均值不作通过/不通过判断。",
            "MPI/CPI 对比工具",
        )
        ws.column_dimensions[get_column_letter(col)].width = 24 if col in (9, 11) else 34


def compare_measurement(
    base: MetricValue,
    target: MetricValue,
) -> tuple[str, float | None, float | None, str]:
    number_diff = (
        target.number - base.number
        if base.number is not None and target.number is not None
        else None
    )
    if base.raw in (None, "") or target.raw in (None, "") or base.number is None or target.number is None:
        return "缺失", number_diff, None, "缺少base或target测量值"
    return "数值对比", number_diff, None, "展示样本均值及差值；未定义优劣阈值，不作优劣着色"


def target_highlight(
    base: MetricValue, target: MetricValue, threshold: float | None, metric_type: str,
    *, require_zero_exposure: bool = False,
) -> str:
    base_status = assess_release(base, threshold, metric_type, require_zero_exposure=require_zero_exposure)
    target_status = assess_release(target, threshold, metric_type, require_zero_exposure=require_zero_exposure)
    if base_status not in {"可准出", "不满足准出"} or target_status not in {"可准出", "不满足准出"}:
        return ""

    def comparable_value(value: MetricValue) -> tuple[float | None, float | None]:
        total, bad = parse_metric_parenthetical(value.raw)
        if total is not None and bad is not None:
            return (total / bad if bad > 0 else None), bad
        text = str(value.raw).strip().replace(",", "")
        if re.fullmatch(r"\d+(?:\.\d+)?", text):
            return float(text), None
        return None, None

    base_number, base_bad = comparable_value(base)
    target_number, target_bad = comparable_value(target)
    if base_status == "不满足准出":
        if target_bad == 0 and base_bad is not None and base_bad > 0:
            return "提升"
        if base_number is not None and target_number is not None:
            if target_number > base_number and (
                (target_number >= base_number * 4 and target_number - base_number >= 5)
                or target_number - base_number >= 10
            ):
                return "提升"
    if target_status == "不满足准出":
        if base_bad == 0 and target_bad is not None and target_bad > 0:
            return "降低"
        if base_number is not None and target_number is not None:
            if base_number > target_number and (
                (base_number >= target_number * 4 and base_number - target_number >= 5)
                or base_number - target_number >= 10
            ):
                return "降低"
    return ""


def color_target_cell(cell, result: str) -> None:
    cell.fill = WHITE_FILL
    if result == "提升":
        cell.fill = GREEN_FILL
    elif result == "降低":
        cell.fill = YELLOW_FILL


def set_font_name(cell, font_name: str = REPORT_FONT_NAME, color: str | None = None) -> None:
    font = copy(cell.font)
    font.name = font_name
    font.scheme = None
    if color is not None:
        font.color = color
    cell.font = font


def set_wrapped_alignment(cell) -> None:
    alignment = copy(cell.alignment)
    alignment.wrap_text = True
    alignment.vertical = "center"
    cell.alignment = alignment


def text_display_width(value: Any) -> int:
    if value is None:
        return 0
    width = 0
    for char in str(value):
        if unicodedata.east_asian_width(char) in {"F", "W", "A"}:
            width += 2
        else:
            width += 1
    return width


def column_display_width(ws, col: int) -> float:
    width = ws.column_dimensions[get_column_letter(col)].width
    return float(width) if width is not None else 8.43


def effective_cell_width(ws, row: int, col: int) -> float:
    for merged_range in ws.merged_cells.ranges:
        if (
            merged_range.min_row <= row <= merged_range.max_row
            and merged_range.min_col <= col <= merged_range.max_col
        ):
            if row != merged_range.min_row or col != merged_range.min_col:
                return 0.0
            return sum(
                column_display_width(ws, merged_col)
                for merged_col in range(merged_range.min_col, merged_range.max_col + 1)
            )
    return column_display_width(ws, col)


def estimate_cell_line_count(ws, row: int, col: int) -> int:
    cell = ws.cell(row, col)
    value = cell.value
    if value is None:
        return 1

    width = max(effective_cell_width(ws, row, col) - 1.0, 1.0)
    lines = 0
    for part in str(value).splitlines() or [""]:
        lines += max(1, math.ceil(text_display_width(part) / width))
    return max(lines, 1)


def apply_auto_row_heights(ws) -> None:
    for row in range(1, ws.max_row + 1):
        if ws.row_dimensions[row].hidden:
            continue
        line_count = 1
        for col in range(1, ws.max_column + 1):
            line_count = max(line_count, estimate_cell_line_count(ws, row, col))
        ws.row_dimensions[row].height = min(
            max(DEFAULT_ROW_HEIGHT, line_count * ROW_HEIGHT_PER_LINE + 2.0),
            MAX_ROW_HEIGHT,
        )


def apply_report_format(ws) -> None:
    header_rows = 5 if ws.title == SUMMARY_SHEET else 1
    for row in range(1, ws.max_row + 1):
        for col in range(1, ws.max_column + 1):
            cell = ws.cell(row, col)
            set_font_name(cell)
            set_wrapped_alignment(cell)
            if row > header_rows:
                set_font_name(cell, color=DEFAULT_FONT_COLOR)
            if row >= 6 and 2 <= col <= 4:
                cell.fill = WHITE_FILL
                set_font_name(cell, color=DEFAULT_FONT_COLOR)
    apply_auto_row_heights(ws)


def normalize_workbook_font_table(wb) -> None:
    """Ensure inherited/default styles, including merged-cell placeholders, use the report font."""
    for index, font in enumerate(list(wb._fonts)):
        normalized_font = copy(font)
        normalized_font.name = REPORT_FONT_NAME
        normalized_font.scheme = None
        wb._fonts[index] = normalized_font

    for named_style in getattr(wb, "_named_styles", []):
        normalized_font = copy(named_style.font)
        normalized_font.name = REPORT_FONT_NAME
        normalized_font.scheme = None
        named_style.font = normalized_font


def apply_workbook_format(wb) -> None:
    for ws in wb.worksheets:
        apply_report_format(ws)
    normalize_workbook_font_table(wb)


def keep_sheets(wb, keep_names: set[str]) -> None:
    for sheet_name in list(wb.sheetnames):
        if sheet_name not in keep_names:
            del wb[sheet_name]
    wb.active = wb.sheetnames.index(SUMMARY_SHEET)


def write_top_headers(ws, base_info: ResultFile, target_info: ResultFile) -> None:
    # E/F and G/H are merged in the template.
    ws["E1"] = base_info.vehicle
    ws["G1"] = target_info.vehicle
    ws["E2"] = base_info.date_range
    ws["G2"] = target_info.date_range
    ws["E3"] = base_info.version
    ws["G3"] = target_info.version


def insert_powertrain_header(ws, powertrain_type: str, label: str = "动力形式") -> None:
    # Insert after metric processing so legacy template row coordinates stay valid.
    merged_ranges = [copy(merged_range) for merged_range in ws.merged_cells.ranges]
    for merged_range in merged_ranges:
        ws.unmerge_cells(str(merged_range))
    row_dimensions = {
        row: copy(dimension)
        for row, dimension in ws.row_dimensions.items()
        if row >= 2
    }
    for row in row_dimensions:
        del ws.row_dimensions[row]
    ws.insert_rows(2)
    for row, dimension in row_dimensions.items():
        dimension.index = row + 1
        ws.row_dimensions[row + 1] = dimension
    for merged_range in merged_ranges:
        if merged_range.min_row >= 2:
            merged_range.shift(row_shift=1)
        elif merged_range.max_row >= 2:
            merged_range.max_row += 1
        ws.merge_cells(str(merged_range))
    for col in range(1, ws.max_column + 1):
        copy_cell_style(ws.cell(1, col), ws.cell(2, col))
    ws.merge_cells("A2:D2")
    ws.merge_cells("E2:F2")
    ws.merge_cells("G2:H2")
    ws["A2"] = label
    ws["E2"] = powertrain_type
    ws["G2"] = powertrain_type
    ws.row_dimensions[2].height = ws.row_dimensions[1].height


def remove_retired_metric_rows(ws, report_profile: str) -> None:
    retired = {
        "TCS激活", "VSE激活",
    }
    retired.update(
        normalize(f"{measure}（{band}）")
        for measure in ("最大加速度", "加速建立时间", "平均加速度")
        for band in ("0-30 km/h", "30-60 km/h", "60-90 km/h", ">=90 km/h")
    )
    if report_profile == REPORT_PROFILE_MMT:
        retired.update({"泊车换挡顿挫", "泊车顿挫", "泊车断握手", "泊车完成", "泊车溜车"})
    if report_profile == REPORT_PROFILE_J6B:
        retired.update(name for name, mapping in SIGNAL_MAP.items() if mapping[1] in MMT_ONLY_METRICS)
    rows = {
        row for row in range(6, ws.max_row + 1)
        if normalize(ws.cell(row, 2).value) in retired
    }
    if not rows:
        return

    # openpyxl does not shift merged ranges or row dimensions when deleting rows.
    ranges = [(copy(area), ws.cell(area.min_row, area.min_col).value)
              for area in ws.merged_cells.ranges]
    for area, _value in ranges:
        ws.unmerge_cells(str(area))
    dimensions = {row: copy(dimension) for row, dimension in ws.row_dimensions.items()}
    ws.row_dimensions.clear()
    for row in sorted(rows, reverse=True):
        ws.delete_rows(row)
    for row, dimension in dimensions.items():
        if row not in rows:
            shifted = row - sum(deleted < row for deleted in rows)
            dimension.index = shifted
            ws.row_dimensions[shifted] = dimension
    for area, value in ranges:
        if all(row in rows for row in range(area.min_row, area.max_row + 1)):
            continue
        start = area.min_row - sum(row < area.min_row for row in rows)
        end = area.max_row - sum(row <= area.max_row for row in rows)
        ws.cell(start, area.min_col, value)
        ws.merge_cells(start_row=start, end_row=end,
                       start_column=area.min_col, end_column=area.max_col)


def hide_unmapped_template_rows(
    ws, report_profile: str, metric_filter: set[str] | None = None
) -> set[int]:
    hidden_rows: set[int] = set()
    for row in range(6, ws.max_row + 1):
        cn_name = normalize(ws.cell(row, 2).value)
        if not cn_name:
            continue
        mapping = resolve_signal_mapping(cn_name, report_profile)
        if mapping is None or (metric_filter is not None and cn_name not in metric_filter):
            ws.row_dimensions[row].hidden = True
            hidden_rows.add(row)
        else:
            ws.row_dimensions[row].hidden = False
    return hidden_rows


def apply_metric_standards(
    ws,
    report_profile: str,
    powertrain_type: str = DEFAULT_POWERTRAIN_TYPE,
) -> None:
    for merged_range in list(ws.merged_cells.ranges):
        if merged_range.min_col <= 4 <= merged_range.max_col and merged_range.max_row >= 6:
            anchor = ws.cell(merged_range.min_row, merged_range.min_col)
            ws.unmerge_cells(str(merged_range))
            for row in range(merged_range.min_row, merged_range.max_row + 1):
                for col in range(merged_range.min_col, merged_range.max_col + 1):
                    copy_cell_style(anchor, ws.cell(row, col))

    for row in range(6, ws.max_row + 1):
        template_standard = ws.cell(row, 4).value
        selected_powertrain = normalize_powertrain_type(powertrain_type)
        labeled_standards = {}
        if isinstance(template_standard, str):
            labeled_standards = {
                line.split("：", 1)[0].strip(): line.split("：", 1)[1]
                for line in template_standard.splitlines()
                if "：" in line and line.split("：", 1)[0].strip() in (*POWERTRAIN_TYPES, "PHEV/BEV")
            }
        if "PHEV/BEV" in labeled_standards:
            legacy_standard = labeled_standards.pop("PHEV/BEV")
            labeled_standards.setdefault("PHEV", legacy_standard)
            labeled_standards.setdefault("BEV", legacy_standard)
        current_standard = POWERTRAIN_METRIC_STANDARD_OVERRIDES[selected_powertrain].get(
            report_profile, {}
        ).get(normalize(ws.cell(row, 2).value))
        if current_standard is not None:
            standard = current_standard
        elif labeled_standards:
            if selected_powertrain not in labeled_standards:
                raise ValueError(
                    f"模板第 {row} 行（{ws.cell(row, 2).value}）缺少 "
                    f"{selected_powertrain} 筛选标准"
                )
            standard = f"{selected_powertrain}：{labeled_standards[selected_powertrain]}"
        else:
            standard = resolve_metric_standard(
                ws.cell(row, 2).value, report_profile, selected_powertrain
            )
        if standard is None:
            if not isinstance(template_standard, str) or not template_standard.strip():
                continue
            standard = f"{selected_powertrain}：{template_standard}"
        ws.cell(row, 4).value = re.sub(
            r"^(?:PHEV/BEV|PHEV|BEV|EREV|ICE)\s*[:：]\s*", "", standard
        )
        metric_name = normalize(ws.cell(row, 2).value)
        if report_profile == "MMT" and metric_name.startswith("绿灯起步"):
            cell = ws.cell(row, 4)
            previous = cell.comment.text + "\n" if cell.comment else ""
            cell.comment = Comment(
                previous + "规划停车标志经双向5帧防抖，确认后的下降沿回溯至首个False帧。"
                "允许下降沿前5秒内实际起步。响应按实际起步减解除停车时刻计算，"
                "加速度和jerk从实际起步开始统计。",
                "DataMining",
            )
        if metric_name in {
            "起步最大jerk", "弯道限速减速舒适性", "坡道控速舒适性", "跟车刹停舒适性",
            "跟车起步舒适性", "红灯刹停舒适性", "绿灯起步舒适性",
        }:
            cell = ws.cell(row, 4)
            previous = cell.comment.text + "\n" if cell.comment else ""
            cell.comment = Comment(
                previous + "同一方向的 jerk 连续超过该方向阈值至少 0.1 秒才计入 Bad Case。"
                "事件取合格超限区间内最严重的 jerk 及其时刻。",
                "DataMining",
            )
        j6b_smoothed_decel = {
            "跟车刹停最大减速度": "取判定区间内0.3秒居中滑动平均后的最小纵向加速度，与动态下限比较。",
            "跟车刹停反应": "以0.3秒居中滑动平均后的纵向加速度首次≤−0.5 m/s²的时刻取TTC。",
            "制动跳变导致的实车加速度抖动": "用判定窗口内0.3秒居中滑动平均后的纵向加速度计算峰峰值。",
        }
        if report_profile == "J6B" and metric_name in {"重制动", "Override后重制动"}:
            ws.cell(row, 4).comment = Comment(
                "排除经双车运动复核的必要重制动。复核使用制动前连续同一目标的车距及两车运动状态。Cut-in本身不会触发排除。",
                "DataMining",
            )
        if metric_name == "跟车刹停最大减速度":
            ws.cell(row, 4).value = METRIC_STANDARDS[metric_name]
            ws.cell(row, 4).comment = Comment(
                "按双车运动估计首次风险时的制动需求。采用0.3秒平滑峰值，无法评估时沿用旧口径。",
                "DataMining",
            )
        elif report_profile == "J6B" and metric_name in j6b_smoothed_decel:
            ws.cell(row, 4).comment = Comment(j6b_smoothed_decel[metric_name], "DataMining")

        if metric_name in {"坡道控速稳定性", "弯道限速最大减速度", "起步最大加速度",
                           "起步加速建立时间", "绿灯起步最大加速度"}:
            ws.cell(row, 4).comment = Comment(
                "在有效判定区间内，对加速度做0.3秒居中滑动平均。峰值和对应时刻取自同一条平滑曲线。",
                "DataMining",
            )
        if report_profile == "J6B" and metric_name in {
            "弯道安全速度", "弯道限速最大减速度", "弯道限速减速舒适性",
        }:
            cell = ws.cell(row, 4)
            details = cell.comment.text + "\n" if cell.comment else ""
            cell.comment = Comment(
                details + "Debug_uint_Reserved_11 从 4 跳到 5 后，持续为 5 的区间按横向 Override 截断。"
                "截断后剩余弯道片段各自满足至少 3 秒才纳入统计。",
                "DataMining",
            )


def write_mapping_sheet(wb, rows: list[list[Any]]) -> None:
    if MAPPING_SHEET in wb.sheetnames:
        del wb[MAPPING_SHEET]
    ws = wb.create_sheet(MAPPING_SHEET)
    headers = [
        "序号",
        "模板行",
        "指标类型",
        "指标名称",
        "英文名",
        "取值列",
        "base来源文件",
        "base原始值",
        "base数值",
        "base总量",
        "base bad case",
        "target来源文件",
        "target原始值",
        "target数值",
        "target总量",
        "target bad case",
        "MPI/CPI差值(target-base)",
        "bad case差值(target-base)",
        "比较结果",
        "比较依据",
    ]
    ws.append(headers)
    for cell in ws[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT

    for row in rows:
        ws.append(row)
        result = row[-2]
        result_cell = ws.cell(ws.max_row, 19)
        target_value_cell = ws.cell(ws.max_row, 13)
        number_diff_cell = ws.cell(ws.max_row, 17)
        bad_diff_cell = ws.cell(ws.max_row, 18)
        if result == "提升":
            for cell in (result_cell, target_value_cell, number_diff_cell, bad_diff_cell):
                cell.fill = GREEN_FILL
        elif result == "降低":
            for cell in (result_cell, target_value_cell, number_diff_cell, bad_diff_cell):
                cell.fill = RED_FILL
        elif result == "缺失":
            result_cell.fill = YELLOW_FILL

    widths = [8, 8, 12, 28, 38, 10, 36, 18, 12, 12, 14, 36, 18, 12, 12, 14, 18, 20, 12, 28]
    for idx, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = width
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions


def choose_header_info(reports: dict[str, ResultFile]) -> ResultFile:
    return reports.get("topic") or reports.get("unified") or next(iter(reports.values()))


def blank_header_info(side: str) -> ResultFile:
    return ResultFile(
        side=side,
        kind="",
        vehicle="",
        start_date="",
        end_date="",
        version="",
        path=Path(),
    )


def normalize_report_profile(value: str) -> str:
    key = normalize(value).lower()
    if key in {"1", "j6b"}:
        return REPORT_PROFILE_J6B
    if key in {"2", "mmt"}:
        return REPORT_PROFILE_MMT
    raise ValueError(f"未知报告配置：{value}，可选：J6B 或 MMT")


def choose_report_profile(value: str | None) -> str:
    if value:
        return normalize_report_profile(value)

    if sys.stdin.isatty():
        while True:
            choice = input("请选择报告配置：1) J6B  2) MMT（默认 2）：").strip()
            if not choice:
                return REPORT_PROFILE_MMT
            try:
                return normalize_report_profile(choice)
            except ValueError as exc:
                print(exc)

    print("未检测到交互输入，默认使用 MMT。如需 J6B，请加 --report-profile J6B。")
    return REPORT_PROFILE_MMT


def ensure_driving_metric_row(ws, name):
    if any(normalize(ws.cell(r, 2).value) == name for r in range(1, ws.max_row + 1)):
        return
    row = max(r for r in range(1, ws.max_row + 1) if ws.cell(r, 2).value) + 1
    for col in range(1, max(ws.max_column, 8) + 1):
        copy_cell_style(ws.cell(row - 1, col), ws.cell(row, col))
    ws.cell(row, 2, name)
    ws.cell(row, 3, "行车")
    ws.cell(row, 4, METRIC_STANDARDS.get(name))


def ensure_stop_jerk_row(ws):
    if any(normalize(ws.cell(row, 2).value) == "刹停顿挫" for row in range(1, ws.max_row + 1)):
        return
    row = max(row for row in range(1, ws.max_row + 1) if ws.cell(row, 2).value) + 1
    for col in range(1, max(ws.max_column, 8) + 1):
        copy_cell_style(ws.cell(row - 1, col), ws.cell(row, col))
    ws.cell(row, 2, "刹停顿挫")
    ws.cell(row, 3, "行车")
    ws.cell(row, 4, METRIC_STANDARDS["刹停顿挫"])


def choose_powertrain_type(value: str | None) -> str:
    if value:
        return normalize_powertrain_type(value)

    if sys.stdin.isatty():
        while True:
            choice = input("请选择动力形式：1) ICE  2) PHEV  3) BEV  4) EREV（默认 2）：").strip()
            if not choice:
                return DEFAULT_POWERTRAIN_TYPE
            if choice == "1":
                return POWERTRAIN_ICE
            if choice == "2":
                return POWERTRAIN_PHEV
            if choice == "4":
                return POWERTRAIN_EREV
            if choice == "3":
                return POWERTRAIN_BEV
            try:
                return normalize_powertrain_type(choice)
            except ValueError as exc:
                print(exc)

    print(
        "未检测到交互输入，默认使用 PHEV；"
        "如需其他动力形式，请加 --powertrain-type ICE、BEV 或 EREV。"
    )
    return DEFAULT_POWERTRAIN_TYPE


def metric_filter_for_profile(report_profile: str) -> set[str] | None:
    if report_profile == REPORT_PROFILE_J6B:
        return {normalize(name) for name in J6B_METRIC_NAMES if resolve_signal_mapping(name, report_profile)}
    return None


def safe_filename_token(value: str) -> str:
    token = normalize(value).replace("+", "P")
    token = re.sub(r'[<>:"/\\|?*]+', "_", token)
    return token.strip("._ ") or "NA"


def make_default_output_path(
    root: Path,
    base_info: ResultFile,
    target_info: ResultFile,
    mining_report_time: datetime,
    powertrain_type: str = DEFAULT_POWERTRAIN_TYPE,
) -> Path:
    # Comparison filenames contain the model only; headers retain the vehicle ID.
    vehicle = target_info.vehicle.strip()
    model_match = re.fullmatch(r"([A-Za-z0-9]+-\d+)(?:[\s-]+[A-Za-z0-9]+)?", vehicle)
    if model_match:
        vehicle = model_match.group(1)
    vehicle = re.sub(r"\s+", "-", vehicle)
    parts = [
        safe_filename_token(vehicle),
        safe_filename_token(normalize_powertrain_type(powertrain_type)),
        safe_filename_token(base_info.version or "无基线"),
        safe_filename_token(target_info.version),
        mining_report_time.strftime("%Y-%m-%d-%H-%M"),
    ]
    stem = "-".join(parts)
    directory = root / DEFAULT_REPORT_DIR
    output = directory / f"{stem}.xlsx"
    index = 2
    while output.exists():
        output = directory / f"{stem} ({index}).xlsx"
        index += 1
    return output


def split_date_range(value: str) -> tuple[str, str]:
    dates = extract_dates_from_text(value)
    if len(dates) >= 2:
        dates = sorted(dates)
        return dates[0], dates[-1]
    if len(dates) == 1:
        return dates[0], dates[0]
    return value.strip(), ""


def apply_header_overrides(
    info: ResultFile,
    vehicle: str | None,
    date_range: str | None,
    version: str | None,
) -> ResultFile:
    start_date = info.start_date
    end_date = info.end_date
    if date_range:
        start_date, end_date = split_date_range(date_range)
    return replace(
        info,
        vehicle=vehicle or info.vehicle,
        start_date=start_date,
        end_date=end_date,
        version=version or info.version,
    )


def build_report(
    root: Path,
    template: Path,
    output: Path | None,
    base_path: Path | None,
    target_path: Path | None,
    include_details: bool,
    report_profile: str,
    base_vehicle: str | None = None,
    target_vehicle: str | None = None,
    base_date: str | None = None,
    target_date: str | None = None,
    base_version: str | None = None,
    target_version: str | None = None,
    base_source_date: str | None = None,
    target_source_date: str | None = None,
    powertrain_type: str = DEFAULT_POWERTRAIN_TYPE,
    brake_interface: str = "Fx",
) -> Path:
    powertrain_type = normalize_powertrain_type(powertrain_type)
    brake_interface = normalize_brake_interface(brake_interface)
    base_input_path = base_path or default_side_input_path(root, "base", report_profile)
    target_input_path = target_path or default_side_input_path(root, "target", report_profile)
    base_reports = find_side_reports(root, "base", base_input_path, required=False)
    target_reports = find_side_reports(root, "target", target_input_path, required=True)
    # Read before conversion: converted workbooks have a new modification time.
    # Mining archive copies use copy2, preserving the original XLSX write time.
    mining_report_time = datetime.fromtimestamp(choose_header_info(target_reports).path.stat().st_mtime)
    # Keep filename metadata even if a historical comparison workbook is converted.
    base_filename_info = (
        parse_named_report_filename(choose_header_info(base_reports).path, "base")
        if base_reports else None
    )
    target_filename_info = parse_named_report_filename(choose_header_info(target_reports).path, "target")
    base_reports = prepare_latest_reports(root, report_profile, "base", base_reports, base_source_date)
    target_reports = prepare_latest_reports(root, report_profile, "target", target_reports, target_source_date)
    base_available = bool(base_reports)
    base_info = base_filename_info or apply_header_overrides(
        choose_header_info(base_reports) if base_available else blank_header_info("base"),
        base_vehicle,
        base_date,
        base_version,
    )
    target_info = target_filename_info or apply_header_overrides(
        choose_header_info(target_reports), target_vehicle, target_date, target_version
    )
    if output is None:
        output = make_default_output_path(
            root, base_info, target_info, mining_report_time, powertrain_type
        )

    output.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(template, output)

    wb = load_workbook(output)
    if SUMMARY_SHEET not in wb.sheetnames:
        raise ValueError(f"模板中未找到 {SUMMARY_SHEET}")
    ws = wb[SUMMARY_SHEET]

    ensure_stop_jerk_row(ws)
    ensure_driving_metric_row(ws, "制动跳变导致的实车加速度抖动")
    ensure_driving_metric_row(ws, "驱动扭矩响应超调")
    ensure_driving_metric_row(ws, "制动扭矩响应超调")
    ensure_driving_metric_row(ws, "驱动扭矩响应不足")
    ensure_driving_metric_row(ws, "制动扭矩响应不足")
    ensure_driving_metric_row(ws, "驱动扭矩响应过慢")
    ensure_driving_metric_row(ws, "制动扭矩响应过慢")
    ensure_driving_metric_row(ws, "ABS触发关联ACC退出")
    ensure_driving_metric_row(ws, "TCS触发关联ACC退出")
    ensure_driving_metric_row(ws, "VSE触发关联ACC退出")
    for scene in PROFILE_SCENES[report_profile]:
        name = SCENE_NAMES[scene]
        ensure_driving_metric_row(ws, name)
        row = next(r for r in range(1, ws.max_row + 1) if ws.cell(r, 2).value == name)
        rules = PROFILE_METRIC_STANDARD_OVERRIDES.get(report_profile, {}).get("重制动", METRIC_STANDARDS["重制动"])
        ws.cell(row, 4).value = f"{SCENE_RULES[scene]}；按减速度峰值归类，MPI=场景有效里程/事件数"
        priority = " > ".join(SCENE_NAMES[key] for key in PROFILE_SCENES[report_profile])
        necessity = "；J6B 继续排除满足双车运动复核的必要重制动" if report_profile == "J6B" else ""
        ws.cell(row, 4).comment = Comment(f"检出条件：{rules}{necessity}。互斥优先级：{priority}。", "DataMining")
    remove_retired_metric_rows(ws, report_profile)
    write_top_headers(ws, base_info, target_info)
    hidden_rows = hide_unmapped_template_rows(
        ws, report_profile, metric_filter_for_profile(report_profile)
    )
    for row in range(1, ws.max_row + 1):
        mapping = resolve_signal_mapping(normalize(ws.cell(row, 2).value), report_profile)
        if mapping and not metric_matches_interface(mapping[1], brake_interface):
            ws.row_dimensions[row].hidden = True
            hidden_rows.add(row)
    apply_metric_standards(ws, report_profile, powertrain_type)
    write_release_columns(ws)
    release_thresholds = POWERTRAIN_RELEASE_THRESHOLDS[powertrain_type][report_profile]
    release_cells: list[tuple[Any, str]] = []

    datasets: dict[tuple[str, str], dict[str, dict[str, MetricValue]]] = {}
    for kind, info in base_reports.items():
        datasets[("base", kind)] = load_metric_values(info)
    for kind, info in target_reports.items():
        datasets[("target", kind)] = load_metric_values(info)

    mapping_rows: list[list[Any]] = []
    sequence = 1
    for row in range(1, ws.max_row + 1):
        if row in hidden_rows:
            continue
        cn_name = normalize(ws.cell(row, 2).value)
        mapping = resolve_signal_mapping(cn_name, report_profile)
        if mapping is None:
            continue

        kind, english_name, metric_type = mapping
        base_col = BASE_MPI_COL if metric_type == "MPI" else BASE_CPI_COL
        target_col = TARGET_MPI_COL if metric_type == "MPI" else TARGET_CPI_COL

        base_value = (
            get_value(datasets, "base", kind, english_name, metric_type)
            if base_available
            else MetricValue()
        )
        target_value = get_value(datasets, "target", kind, english_name, metric_type)
        threshold = release_thresholds.get(cn_name)
        scene_metric = cn_name in SCENE_NAMES.values()
        for col, value in ((9, base_value), (11, target_value)):
            status = assess_release(value, threshold, metric_type, require_zero_exposure=scene_metric)
            standard = f"{metric_type} ≥{threshold:g}" if threshold is not None else "未配置准出标准"
            standard_cell = ws.cell(row, col, standard)
            copy_cell_style(ws.cell(row, 8), standard_cell)
            cell = ws.cell(row, col + 1, status)
            copy_cell_style(ws.cell(row, 8), cell)
            release_cells.append((cell, status))

        for col in (BASE_MPI_COL, BASE_CPI_COL, TARGET_MPI_COL, TARGET_CPI_COL):
            ws[f"{col}{row}"] = MISSING_DISPLAY
            ws[f"{col}{row}"].fill = WHITE_FILL

        if base_available:
            ws[f"{base_col}{row}"] = display_raw(base_value)
        ws[f"{target_col}{row}"] = display_raw(target_value)
        if base_available:
            result, number_diff, bad_diff, compare_reason = compare_metric(base_value, target_value)
            color_target_cell(
                ws[f"{target_col}{row}"],
                target_highlight(base_value, target_value, threshold, metric_type, require_zero_exposure=scene_metric),
            )
        else:
            result, number_diff, bad_diff = "仅target", None, None
            compare_reason = "base为空，仅展示target结果"

        mapping_rows.append(
            [
                sequence,
                row + 2,
                kind,
                cn_name,
                english_name,
                metric_type,
                base_value.source_file,
                display_raw(base_value),
                base_value.number,
                base_value.total,
                base_value.bad_case,
                target_value.source_file,
                display_raw(target_value),
                target_value.number,
                target_value.total,
                target_value.bad_case,
                number_diff,
                bad_diff,
                result,
                compare_reason,
            ]
        )
        sequence += 1

    if include_details:
        write_mapping_sheet(wb, mapping_rows)
        keep_sheets(wb, {SUMMARY_SHEET, MAPPING_SHEET})
    else:
        keep_sheets(wb, {SUMMARY_SHEET})
    wb.properties.subject = f"动力形式：{powertrain_type}"
    wb.properties.keywords = f"动力形式,{powertrain_type}"
    ws["D5"].comment = Comment(
        text=(
            f"本报告选择的动力形式：{powertrain_type}。筛选标准列按该动力形式展示。"
            "纵向加速度使用 Z 轴自适应双向低通（7→6→5→4→1 Hz）。"
            "模板按动力形式分列时使用所选类型的标准，不同动力形式的阈值可能不同。"
        ),
        author="MPI/CPI 对比工具",
    )
    apply_workbook_format(wb)
    for cell, status in release_cells:
        set_font_name(cell, color=RELEASE_FONT_COLORS[status])
    insert_powertrain_header(ws, brake_interface, "制动接口")
    insert_powertrain_header(ws, powertrain_type)
    ws.print_area = f"A1:L{ws.max_row}"
    wb.save(output)
    return output


def resolve_path(root: Path, value: str) -> Path:
    path = Path(value)
    if not path.is_absolute():
        path = root / path
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description="生成 MPI/CPI 汇总对比表")
    parser.add_argument("--root", default=".", help="项目根目录，默认当前目录")
    parser.add_argument("--base", default=None, help="base 报告文件或目录，默认读取 root/base/<报告配置>")
    parser.add_argument("--target", default=None, help="target 报告文件或目录，默认读取 root/target/<报告配置>")
    parser.add_argument(
        "--template",
        default=None,
        help="模板文件；默认读取 templates/template_<报告配置>.xlsx",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="输出文件名；默认文件名包含车辆、动力形式、版本和报告时间",
    )
    parser.add_argument(
        "--report-profile",
        "--report-version",
        dest="report_profile",
        default=None,
        help="报告配置：J6B 或 MMT；不传时交互选择",
    )
    parser.add_argument(
        "--powertrain-type",
        choices=POWERTRAIN_TYPES,
        default=None,
        help="动力形式：ICE、PHEV、BEV 或 EREV；不传时交互选择",
    )
    parser.add_argument("--brake-interface", choices=("Fx", "Ax"), default="Fx", help="制动接口，默认Fx")
    parser.add_argument("--details-sheet", action="store_true", help="保留“信号对照表”明细 sheet")
    parser.add_argument("--base-vehicle", default=None, help="覆盖 base 表头车型")
    parser.add_argument("--target-vehicle", default=None, help="覆盖 target 表头车型")
    parser.add_argument("--base-date", default=None, help="覆盖 base 表头日期")
    parser.add_argument("--target-date", default=None, help="覆盖 target 表头日期")
    parser.add_argument("--base-version", default=None, help="覆盖 base 表头软件版本")
    parser.add_argument("--target-version", default=None, help="覆盖 target 表头软件版本")
    parser.add_argument(
        "--base-source-date",
        default=None,
        help="当 base 是 MPI_CPI 汇总对比表时，选择其中某个日期组作为 base，例如 20260722-20260723",
    )
    parser.add_argument(
        "--target-source-date",
        default=None,
        help="当 target 是 MPI_CPI 汇总对比表时，选择其中某个日期组作为 target",
    )
    args = parser.parse_args()

    try:
        report_profile = choose_report_profile(args.report_profile)
        powertrain_type = choose_powertrain_type(args.powertrain_type)
    except ValueError as exc:
        parser.error(str(exc))

    root = Path(args.root).resolve()
    template = resolve_path(root, args.template) if args.template else default_template_path(root, report_profile)
    output = resolve_path(root, args.output) if args.output else None
    base_path = resolve_path(root, args.base) if args.base else None
    target_path = resolve_path(root, args.target) if args.target else None

    if not template.exists():
        raise FileNotFoundError(f"模板不存在：{template}")

    output = build_report(
        root,
        template,
        output,
        base_path,
        target_path,
        args.details_sheet,
        report_profile,
        powertrain_type=powertrain_type,
        brake_interface=args.brake_interface,
        base_vehicle=args.base_vehicle,
        target_vehicle=args.target_vehicle,
        base_date=args.base_date,
        target_date=args.target_date,
        base_version=args.base_version,
        target_version=args.target_version,
        base_source_date=args.base_source_date,
        target_source_date=args.target_source_date,
    )
    print(f"报告配置：{report_profile}")
    print(f"动力形式：{powertrain_type}")
    print(f"已生成：{output}")


if __name__ == "__main__":
    main()
