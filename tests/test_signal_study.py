"""Offline unit checks for the signal discovery study helpers."""
import math, os, sys, importlib.util
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts", "signal_study"))
import track_geometry as tg  # noqa: E402


def _load_density():
    src = open(os.path.join(HERE, "..", "scripts", "signal_study", "build_dataset.py")).read()
    start = src.index("def density(")
    end = src.index("\ndef ", start + 1)
    ns = {"math": math}
    exec(src[start:end], ns)
    return ns["density"]


def test_density_isa_sea_level():
    density = _load_density()
    assert abs(density(15.0, 1013.25, 0.0) - 1.225) < 0.002


def test_density_mexico_about_quarter_lower():
    density = _load_density()
    sigma = density(20.0, 780.0, 50.0) / 1.225
    assert 0.70 < sigma < 0.80


def _synthetic_lap(radius=100.0, straight=800.0, v_str=80.0, v_corner=30.0):
    """oval: two straights and two 180-degree corners, sampled at 4 Hz"""
    pts, t, s_tot = [], 0.0, 0.0
    segs = [("S", straight, v_str), ("C", math.pi * radius, v_corner), ("S", straight, v_str), ("C", math.pi * radius, v_corner)]
    x, y, h = 0.0, 0.0, 0.0
    car, loc = [], []
    for kind, length, v in segs:
        n = int(length / v * 4)
        for _ in range(n):
            ds = v / 4
            if kind == "C":
                h += ds / radius
            x += ds * math.cos(h); y += ds * math.sin(h)
            t += 0.25
            stamp = f"2025-01-01T00:{int(t // 60):02d}:{t % 60:06.3f}+00:00"
            car.append({"date": stamp, "speed": v * 3.6, "throttle": 100 if kind == "S" else 40, "brake": 0, "drs": 0})
            loc.append({"date": stamp, "x": x * 10, "y": y * 10, "z": 0})
    return car, loc, 2 * straight + 2 * math.pi * radius


def test_geometry_oval():
    car, loc, length = _synthetic_lap()
    g, corners = tg.geometry(car, loc)
    assert abs(g["lap_length_m"] / length - 1) < 0.03
    assert abs(g["xy_scale_m_per_unit"] - 0.1) < 0.005
    assert g["corners_n"] == 2
    assert all(abs(abs(c["angle_deg"]) - 180) < 25 for c in corners)
    assert all(60 < c["radius_m"] < 160 for c in corners)
