# acc_jerkiness 指标说明

## 当前生效口径（优先于下方历史算法说明）

普通、进 Override、Override 释放后、起步顿挫及 Ax 刹停顿挫 CPI，均要求连续至少两个完整
往返周期（峰→谷→峰→谷→峰，或谷→峰→谷→峰→谷），在同一连续有效场景内检出，
不能跨排除区间、断帧或稳定间隔拼接。候选时长 >0.5 s 且 ≤4 s。
加速度先做 0.3 s 平滑，再用 0.3 s 线性拟合计算 jerk；每个方向至少连续 3 点越过 ±0.8 m/s³。
每周期在 1 s 窗口内峰谷差 ≥0.75 m/s²；转折前后 0.45 s 内变化分别 ≥0.30 m/s²。
同时要求正 jerk ≥9、负 jerk ≤−4、|jerk| P95 ≥3.5 m/s³；高通加速度峰值 ≥0.4、RMS ≥0.10 m/s²。
高通为 0.12 s 平滑加速度减 0.80 s 趋势。
Ax 不读取或校验任何扭矩。Fx 额外要求有效驱动/制动扭矩幅值分别 ≥80/120 Nm，
对应正/负 jerk 峰值附近 ±0.18 s 的扭矩上升速率分别 ≥1500/2500 Nm/s。
Fx 缺少扭矩或有效位信号时按缺信号处理，不降级为 Ax 规则。

## 1. 检查对象

检查 ACC active、车辆行驶且驾驶员没有 override 时的纵向顿挫。

驱动与制动两侧均采用双向局部峰值匹配：从 jerk 峰值查找扭矩上升速率峰值，
也从扭矩上升速率峰值查找 jerk 峰值。匹配限制在候选的扭矩校验窗口内，时间差 ≤0.18 秒。
只有两侧各自找到同时满足 jerk、扭矩速率门槛的峰值对才通过；不再只围绕全窗口最大/最小 jerk 搜索。
输出的 jerk、扭矩速率及时间记录实际选中的匹配对，供复核。专用顿挫指标共用此逻辑。

高频加速度绝对峰值门槛为 0.4 m/s²；高频加速度为 0.12 秒平滑加速度减去
0.80 秒趋势加速度。RMS 门槛保持 0.10 m/s²。

扭矩校验要求：正 jerk 峰值附近的驱动扭矩上升速率 ≥1500 Nm/s，
负 jerk 峰值附近的制动扭矩上升速率 ≥2500 Nm/s；峰值匹配时间范围为 ±0.18 s。
共用本算法的 Override 后顿挫、进 Override 后顿挫、起步顿挫也使用这两个默认门槛。

普通“顿挫”仅统计排除以下专用场景后的事件：

- override 释放后 2 秒（含结束点；独立指标对数据不足完整 2 秒的窗口丢弃）。
- override 期间，包括“进 Override 后顿挫”的场景。
- ACC 从 inactive 进入 active 后 1 秒（含结束点）。

这些场景仍由各自独立指标统计。普通指标先排除对应采样点，再剔除合并或扩展后
跨入这些场景的事件；CAN、Topic 两条处理路径均应用此规则。

这里不按单个瞬时 jerk 超阈值判定，而是看短时间内纵向加速度的振荡、长周期交替加减速，以及减速度短时跳变。这样比单点阈值更抗噪，也更接近实际体感顿挫。

## 2. 使用信号

- `IMU_Yaw_Long_Acc_037_M2.IIMULonAccSec`
  纵向加速度，用于顿挫识别。
- `PPEI_Vehicle_Speed_and_Distance_209_M1.IVehSpdAvgDrvn_1`
  车辆速度，用于过滤静止状态。
- `Adaptive_Cruise_Disp_Stat.IACCAct376`
  ACC active 状态。
- `PPEI_Propulsion_General_Data_1_0C2_M.IAccPdlOvrrdAtv`
  驾驶员油门 override 状态。

## 3. 有效样本条件

单点有效条件：

- `IAccPdlOvrrdAtv == false`
- `IACCAct376 == true`
- `IVehSpdAvgDrvn_1 > 0`

保留当前点和前一个点均满足场景条件的门控；拟合无有效结果的点不作为候选。

## 4. 基础计算

纵向加速度先做 0.3 秒居中时间窗平均，再在 0.3 秒居中时间窗内进行多点线性拟合，
以拟合斜率作为 jerk。不再做相邻点差分或 jerk 二次平滑。拟合至少需要 3 个有限值，
有效时间跨度至少 0.15 秒，不足时为 NaN；时间轴非有限或非严格递增时明确报错。
`smoothing_window=5` 仅保留默认调用兼容，不再表示实际窗口；非默认覆盖会报错。
扭矩校验中的 jerk 同样使用此算法，高频加速度与扭矩变化率的计算不变。

## 5. 短时振荡分支

斜率按死区转换为三态：

- `1`：`slope > deadband`
- `-1`：`slope < -deadband`
- `0`：落在死区内

默认：

- `deadband = 0.8`

在连续有效区间内统计斜率符号换向次数，并用滑动短窗计算加速度峰谷差：

- `amplitude_window_seconds = 1.00`
- `amplitude = 1s 短窗内 max(acc) - min(acc) 的最大值`

短时振荡事件需要满足：

- `sign_flips >= min_sign_flips`
- `amplitude >= min_oscillation_amplitude`
- `min_event_duration_seconds <= duration <= max_event_duration_seconds`

默认：

- `min_sign_flips = 1`
- `min_oscillation_amplitude = 0.75`
- `min_event_duration_seconds = 0.50`（候选时长必须严格 >0.5 秒）
- `max_event_duration_seconds = 4.00`

如果连续振荡段超过 `max_event_duration_seconds`，不会直接丢弃；代码会在长段内滑动搜索局部子窗口，保留严重度最高的那一段。

## 6. 长周期交替分支

该分支补充识别“加速一段、减速一段、再加速、再减速”的低频顿挫。

单个相位需要满足：

- `duration >= long_pattern_min_phase_seconds`
- `duration <= long_pattern_max_phase_seconds`
- `phase_amplitude >= long_pattern_min_phase_amplitude`

相邻相位要求：

- 符号交替
- 相位间隔不超过 `long_pattern_max_gap_seconds`

至少需要 `long_pattern_min_phase_count = 4` 个相位。

默认：

- `long_pattern_min_phase_seconds = 1.5`
- `long_pattern_max_phase_seconds = 3.5`
- `long_pattern_min_phase_amplitude = 0.30`
- `long_pattern_min_phase_count = 4`
- `long_pattern_max_gap_seconds = 0.60`

## 7. 减速度跳变分支

从某个有效采样点开始，向后搜索一个短窗口。如果加速度在窗口内明显下降，并且终点进入明显减速区间，记为减速度跳变顿挫。

判定条件：

- 搜索窗口不超过 `decel_jump_window_seconds`
- 加速度下降量 `drop >= decel_jump_min_drop`
- 终点加速度 `acc <= -decel_jump_min_peak_decel`

默认：

- `decel_jump_window_seconds = 0.80`
- `decel_jump_min_drop = 0.80`
- `decel_jump_min_peak_decel = 0.60`

## 8. 事件合并

三类分支检出的事件统一按时间合并。事件重叠，或间隔不超过以下阈值时，合并为一个最终事件：

- `merge_gap_seconds = 0.0`（不跨间隔合并候选片段）

合并后重新计算时间范围、持续时间、样本数、幅值、换向次数、严重度和 `detection_type`。

## 9. 输出字段

事件级输出：

- `start_timestamp`
- `end_timestamp`
- `duration`
- `sample_count`
- `amplitude`
- `sign_flips`
- `severity`
- `detection_type`

## 10. 严重度和统计口径

严重度：

- `amplitude_ratio = amplitude / min_oscillation_amplitude`
- `flip_ratio = sign_flips / min_sign_flips`
- `duration_ratio = duration / 1.0`
- `severity = amplitude_ratio * 50 + flip_ratio * 30 + duration_ratio * 20`

统计字段：

- `All Case Count`：检出的顿挫事件数
- `Bad Case`：同 `All Case Count`
- `Severity Score`：该文件夹内最大单事件严重度

## 11. 输出示例

```text
[Event start=48.682, end=51.452, duration=2.770, sample_count=269, amplitude=0.750, sign_flips=52, severity=985.397]
```

## 12. 边界说明

- ACC 未开启、override 存在或车速为 0 时，不形成有效候选点。
- 该指标关注连续行为，不把单个瞬时尖峰直接当作顿挫。
- 严重度是当前工程评分方式，后续可按主观评价结果重新标定权重。
