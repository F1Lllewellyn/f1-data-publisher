"""Derive track geometry from one OpenF1 lap (car_data + location).

Distance comes from integrating car speed; the location trace (OpenF1 x/y/z units)
is scaled to that distance. Corners are regions where the heading turns by
>= CORNER_MIN_DEG within a sliding window. All outputs are DERIVED estimates
(sampling ~3.7 Hz), not survey values.
"""
import math
from datetime import datetime
import numpy as np

CORNER_MIN_DEG = 25.0      # minimum heading change for a corner
KAPPA_TURN = 1 / 400.0     # |curvature| above this counts as turning (radius < 400 m)
GRID_M = 5.0


def _t(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def geometry(car, loc, lap_duration=None):
    car = sorted(car, key=lambda r: r["date"])
    loc = sorted(loc, key=lambda r: r["date"])
    if len(car) < 100 or len(loc) < 100:
        return None
    tc = np.array([_t(r["date"]) for r in car])
    v = np.array([r["speed"] for r in car], float) / 3.6
    thr = np.array([r["throttle"] if r["throttle"] is not None and r["throttle"] <= 100 else np.nan for r in car], float)
    brk = np.array([1.0 if (r["brake"] or 0) > 0 and r["brake"] <= 100 else 0.0 for r in car])
    drs = np.array([1.0 if (r.get("drs") or 0) >= 10 else 0.0 for r in car])
    t0 = tc[0]
    s_car = np.concatenate([[0], np.cumsum(0.5 * (v[1:] + v[:-1]) * np.diff(tc))])
    if lap_duration:
        # samples cover slightly less than the lap; rescale distance to mean speed x full lap time
        s_car = s_car * (lap_duration / (tc[-1] - tc[0]))
    L = s_car[-1]
    tl = np.array([_t(r["date"]) for r in loc])
    xyz = np.array([[r["x"], r["y"], r["z"]] for r in loc], float)
    # time-align location to speed-integrated distance
    s_loc = np.interp(tl, tc, s_car)
    path = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(xyz[:, :2], axis=0), axis=1))])
    scale = (L / path[-1]) if path[-1] > 0 else float("nan")  # metres per OpenF1 unit
    grid = np.arange(0, L, GRID_M)
    X = np.interp(grid, s_loc, xyz[:, 0]) * scale
    Y = np.interp(grid, s_loc, xyz[:, 1]) * scale
    Z = np.interp(grid, s_loc, xyz[:, 2]) * scale
    V = np.interp(grid, s_car, v) * 3.6
    T = np.interp(grid, s_car, np.nan_to_num(thr, nan=0))
    B = np.interp(grid, s_car, brk)
    D = np.interp(grid, s_car, drs)
    # smooth XY (moving average over 25 m) then heading and curvature
    k = 5
    ker = np.ones(k) / k
    Xs = np.convolve(np.pad(X, k, mode="edge"), ker, "same")[k:-k]
    Ys = np.convolve(np.pad(Y, k, mode="edge"), ker, "same")[k:-k]
    head = np.unwrap(np.arctan2(np.gradient(Ys), np.gradient(Xs)))
    kappa = np.gradient(head) / GRID_M
    kappa = np.convolve(np.pad(kappa, k, mode="edge"), ker, "same")[k:-k]
    sign = np.sign(kappa) * (np.abs(kappa) > KAPPA_TURN)
    # contiguous same-direction turning regions (merge same-sign gaps < 30 m) -> corners;
    # a change of direction always starts a new corner (chicanes = 2 corners)
    regions, i, n = [], 0, len(grid)
    while i < n:
        if sign[i] != 0:
            sg, j = sign[i], i
            while j + 1 < n:
                if sign[j + 1] == sg:
                    j += 1
                    continue
                nxt = sign[j + 1:j + 7]
                if (nxt == sg).any() and not (nxt == -sg).any():
                    j += 1
                    continue
                break
            regions.append((i, j))
            i = j + 1
        else:
            i += 1
    corners = []
    for a, b in regions:
        ang = math.degrees(head[b] - head[a])
        if abs(ang) < CORNER_MIN_DEG:
            continue
        arc = (b - a + 1) * GRID_M
        vmin = float(V[a:b + 1].min())
        corners.append(dict(start_m=float(grid[a]), end_m=float(grid[b]), angle_deg=round(ang, 1),
                            arc_m=arc, radius_m=round(arc / math.radians(abs(ang)), 1),
                            apex_kph=round(vmin, 1), peak_lat_g=round(float(np.max((V[a:b + 1] / 3.6) ** 2 * np.abs(kappa[a:b + 1])) / 9.81), 2)))
    # straights = gaps between corners
    edges = [(0.0, 0.0)] + [(c["start_m"], c["end_m"]) for c in corners] + [(L, L)]
    straights = sorted([edges[i + 1][0] - edges[i][1] for i in range(len(edges) - 1)], reverse=True)
    # wrap-around: first and last gap are the same straight across the line
    if len(straights) >= 2 and corners:
        wrap = corners[0]["start_m"] + (L - corners[-1]["end_m"])
        straights = sorted([s for s in [edges[i + 1][0] - edges[i][1] for i in range(1, len(edges) - 2)]] + [wrap], reverse=True)
    apex = [c["apex_kph"] for c in corners]
    dv = np.diff(V)
    return dict(
        lap_length_m=round(L, 0), xy_scale_m_per_unit=round(scale, 4),
        corners_n=len(corners), corners_left=sum(c["angle_deg"] > 0 for c in corners),
        corners_slow_lt120=sum(a < 120 for a in apex), corners_med_120_200=sum(120 <= a < 200 for a in apex),
        corners_fast_ge200=sum(a >= 200 for a in apex),
        total_turning_deg=round(sum(abs(c["angle_deg"]) for c in corners), 0),
        mean_corner_angle_deg=round(float(np.mean([abs(c["angle_deg"]) for c in corners])), 1) if corners else None,
        median_corner_radius_m=round(float(np.median([c["radius_m"] for c in corners])), 1) if corners else None,
        min_apex_kph=min(apex) if apex else None, median_apex_kph=float(np.median(apex)) if apex else None,
        longest_straight_m=round(straights[0], 0) if straights else None,
        second_straight_m=round(straights[1], 0) if len(straights) > 1 else None,
        straights_over_500m=sum(s >= 500 for s in straights),
        full_throttle_share=round(float(np.mean(T >= 98)), 3), braking_share=round(float(np.mean(B > 0.5)), 3),
        drs_share=round(float(np.mean(D > 0.5)), 3),
        heavy_brake_zones=int(np.sum((B[1:] > 0.5) & (B[:-1] <= 0.5))),
        top_speed_kph=round(float(V.max()), 1), avg_speed_kph=round(float(L / (lap_duration or (tc[-1] - tc[0])) * 3.6), 1),
        elevation_range_m=round(float(Z.max() - Z.min()), 1),
        max_grade_pct=round(float(np.nanmax(np.abs(np.gradient(np.convolve(Z, np.ones(9) / 9, "same"), GRID_M)[10:-10])) * 100), 1),
    ), corners
