"""Shared J6B/MMT repeated-oscillation and interface-specific intensity screening."""
import numpy as np
from mining_common.stop_jerk import moving_average, fitted_jerk, max_rolling_range

PARAMETERS = dict(min_complete_cycles=2, min_positive_jerk_peak=9.0,
                  max_negative_jerk_peak=-4.0, min_abs_jerk_p95=3.5,
                  min_highpass_accel_peak=0.4, min_highpass_accel_rms=0.10,
                  min_drive_torque_range=80.0, min_brake_torque_range=120.0,
                  min_drive_rate_peak_near_positive_jerk=1500.0,
                  min_brake_rate_peak_near_negative_jerk=2500.0)


def repeated_jerk_events(times, acceleration, valid, *, interface="Ax", drive=None, brake=None,
                         thresholds=None):
    if interface not in ("Fx", "Ax"):
        raise ValueError("Invalid brake interface")
    p = {**PARAMETERS, **(thresholds or {})}
    t, a, valid = np.asarray(times, float), np.asarray(acceleration, float), np.asarray(valid, bool)
    if not (t.shape == a.shape == valid.shape):
        raise ValueError("Jerk inputs must have matching shapes")
    if interface == "Fx" and (drive is None or brake is None):
        raise ValueError("Fx 顿挫强度筛选缺少驱动/制动扭矩")
    if interface == "Fx" and (len(drive) != len(t) or len(brake) != len(t)):
        raise ValueError("Fx 扭矩与加速度时间轴长度不一致")
    if interface == "Fx":
        drive, brake = np.asarray(drive, float), np.asarray(brake, float)
    valid = valid & np.isfinite(t) & np.isfinite(a)
    output = []
    start = 0
    while start < len(t):
        if not valid[start]:
            start += 1
            continue
        end = start + 1
        while end < len(t) and valid[end] and 0 < t[end] - t[end-1] <= .15 + 1e-9:
            end += 1
        x = t[start:end] - t[start]
        raw = a[start:end]
        smooth = moving_average(x, raw, .30)
        jerk = fitted_jerk(x, smooth)
        highpass = moving_average(x, raw, .12) - moving_average(x, raw, .80)
        edge_slope = np.gradient(raw, x, edge_order=2) if len(raw) >= 3 else None
        signs = (jerk > .8).astype(int) - (jerk < -.8).astype(int)
        edges = np.r_[0, np.flatnonzero(np.diff(signs)) + 1, len(signs)]
        phases = [(l, r-1, signs[l]) for l, r in zip(edges, edges[1:]) if r-l >= 3 and signs[l]]
        last_accepted = -1
        for index in range(len(phases) - 3):
            block = phases[index:index+4]
            if any(u[2] == v[2] for u, v in zip(block, block[1:])):
                continue
            first, last = block[0], block[-1]
            lo = phases[index-1][1] if index else 0
            hi = phases[index+4][0] if index+4 < len(phases) else len(x)-1
            left = lo + int(np.argmin(first[2] * smooth[lo:first[0]+1]))
            right = last[1] + int(np.argmax(last[2] * smooth[last[1]:hi+1]))
            turns = [u[1] + int(np.argmax(u[2]*smooth[u[1]:v[0]+1])) for u,v in zip(block,block[1:])]
            vertices = [left, *turns, right]
            duration = x[right] - x[left]
            if left < last_accepted or not .5 < duration <= 4.0 + 1e-9:
                continue
            # A clipped first/last half-leg is not a complete cycle. Interior
            # extrema are supported by both directions; at a scene edge require
            # the measured acceleration to have levelled off (same jerk deadband).
            if ((left == 0 and abs(edge_slope[left]) > .8) or
                (right == len(x)-1 and abs(edge_slope[right]) > .8)):
                continue
            if any(abs(smooth[v]-smooth[u]) < .30 for u,v in zip(vertices,vertices[1:])):
                continue
            if any(min(abs(smooth[k]-smooth[max(left,np.searchsorted(x,x[k]-.45))]),
                       abs(smooth[k]-smooth[min(right,np.searchsorted(x,x[k]+.45,side='right')-1)])) < .30
                   for k in turns):
                continue
            if any(max_rolling_range(x[vertices[k]:vertices[k+2]+1],
                                     smooth[vertices[k]:vertices[k+2]+1], 1.0) < .75 for k in (0,2)):
                continue
            sl = slice(left,right+1)
            j = jerk[sl]
            if not np.all(np.isfinite(j)):
                continue
            strength = dict(positive_jerk_peak=float(np.max(j)), negative_jerk_peak=float(np.min(j)),
                            abs_jerk_p95=float(np.percentile(abs(j),95)),
                            highpass_acc_peak=float(np.max(abs(highpass[sl]))),
                            highpass_acc_rms=float(np.sqrt(np.mean(highpass[sl]**2))))
            if (strength['positive_jerk_peak'] < p['min_positive_jerk_peak'] or
                strength['negative_jerk_peak'] > p['max_negative_jerk_peak'] or
                strength['abs_jerk_p95'] < p['min_abs_jerk_p95'] or
                strength['highpass_acc_peak'] < p['min_highpass_accel_peak'] or
                strength['highpass_acc_rms'] < p['min_highpass_accel_rms']):
                continue
            if interface == "Fx":
                torques = [values[start+left:start+right+1] for values in (drive,brake)]
                if any(not np.all(np.isfinite(v)) for v in torques):
                    continue
                torques = [moving_average(x[sl], values, .08) for values in torques]
                if any(np.ptp(v) < p[name] for v,name in zip(torques,('min_drive_torque_range','min_brake_torque_range'))):
                    continue
                strength.update(drive_torque_range=float(np.ptp(torques[0])),
                                brake_torque_range=float(np.ptp(torques[1])))
                matched = True
                for values, direction, name in zip(torques,(1,-1),('min_drive_rate_peak_near_positive_jerk','min_brake_rate_peak_near_negative_jerk')):
                    rate = np.gradient(values,x[sl])
                    signed = direction*j
                    threshold = p['min_positive_jerk_peak'] if direction==1 else -p['max_negative_jerk_peak']
                    peaks = np.flatnonzero((signed[1:-1] >= signed[:-2]) &
                        (signed[1:-1] >= signed[2:]) & (signed[1:-1] >= threshold)) + 1
                    rate_peaks = np.flatnonzero((rate[1:-1] >= rate[:-2]) &
                        (rate[1:-1] >= rate[2:]) & (rate[1:-1] >= p[name])) + 1
                    pairs = [(k,r) for k in peaks for r in rate_peaks if abs(x[sl][r]-x[sl][k]) <= .18+1e-9]
                    matched &= bool(pairs)
                    if pairs:
                        k,r = max(pairs,key=lambda pair:rate[pair[1]])
                        strength[name.removeprefix('min_')] = float(rate[r])
                        prefix = 'drive' if direction == 1 else 'brake'
                        strength[prefix+'_rate_peak_time_s'] = float(t[start+left+r])
                        strength[prefix+'_rate_peak_lag_s'] = float(abs(x[sl][r]-x[sl][k]))
                if not matched:
                    continue
            amplitude = float(np.ptp(smooth[sl]))
            output.append(dict(start_index=start+left,end_index=start+right,
                start_timestamp=float(t[start+left]),end_timestamp=float(t[start+right]),
                duration=float(duration),sample_count=right-left+1,amplitude=amplitude,sign_flips=3,
                complete_cycles=2,severity=100*amplitude/.75,detection_type='repeated_intensity_verified',**strength))
            last_accepted = right
        start = end
    return output
