// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package forza

import (
	"fmt"
	"math"
)

// WheelLock tracks the brake waveform across Data Out updates and motor ticks.
type WheelLock struct {
	enabled                           bool
	minimum, slip, combined, rotation float32
	gain                              float64
	target, level                     float32
	attack, release                   int
	armed                             bool
	transient                         int
	phase                             float64
}

func NewWheelLock(settings map[string]any) (*WheelLock, error) {
	enabled, ok := settings["enable_wheel_lock"].(bool)
	if !ok {
		return nil, fmt.Errorf("missing wheel lock switch")
	}
	var v [5]float32
	for i, name := range []string{"abs_min_speed_kmh", "abs_slip_ratio_threshold", "abs_combined_slip_threshold", "wheel_lock_rotation_threshold", "wheel_lock_gain_scale"} {
		n, ok := settings[name].(float64)
		if !ok || !finite(float64(float32(n))) {
			return nil, fmt.Errorf("invalid %s", name)
		}
		v[i] = float32(n)
	}
	return &WheelLock{enabled: enabled, minimum: max(0, v[0]), slip: max(.001, v[1]), combined: max(.001, v[2]),
		rotation: (min(12, max(.1, v[3])) - .1) / 11.9, gain: float64(min(1.25, max(0, v[4]))), armed: true}, nil
}

func smooth(x, lo, hi float32) float32 {
	t := min(1, max(0, (x-lo)/(hi-lo)))
	return (3 - 2*t) * (t * t)
}

func (w *WheelLock) strength(m Frame) float32 {
	if !w.enabled || !m.Race || m.Brake == 0 || m.SpeedKMH < w.minimum {
		return 0
	}
	var slip, combined float32
	fastest, slowest := float32(.001), float32(math.MaxFloat32)
	for i, v := range m.Rotation {
		speed := max(v, -v)
		fastest = max(fastest, speed)
		slowest = min(slowest, speed)
		slip = max(slip, m.SlipRatio[i], -m.SlipRatio[i])
		combined = max(combined, m.CombinedSlip[i], -m.CombinedSlip[i])
	}
	tire := smooth(max(slip/w.slip, combined/w.combined), .75-.3*w.rotation, 1)
	rotation := smooth(1-slowest/fastest, .85-.25*w.rotation, .98)
	pedal := smooth(float32(m.Brake)/255, .12, .75)
	return min(1, pedal*(.7*tire+.3*rotation))
}

// Update runs once per accepted game frame, including repeated pedal values.
func (w *WheelLock) Update(m Frame) {
	w.setTarget(w.strength(m))
}

func (w *WheelLock) setTarget(target float32) {
	if target == 0 {
		if w.target > 0 {
			w.target = 0
			w.attack = 0
			w.release = 60
			w.armed = true
			w.transient = 0
		}
		return
	}
	w.target = target
	if target <= .45 {
		w.armed = true
	}
	if w.armed && target >= .6 {
		w.transient = 25
		w.armed = false
	}
	if target > w.level {
		w.attack = 25
	}
	w.release = 0
}

// A different sampled LT effect replaces the lock oscillator immediately.
func (w *WheelLock) clear() {
	w.target, w.level, w.phase = 0, 0, 0
	w.attack, w.release, w.transient = 0, 0, 0
	w.armed = true
}

func (w *WheelLock) Tick() (out Block) {
	if w.target == 0 && w.release == 0 {
		return silence()
	}
	level, target := float64(w.level), float64(w.target)
	response := curve{{0, 0}, {.2, .2}, {.55, .575}, {.8, .85}, {1, 1}}
	for i := range out {
		switch {
		case level < target && w.attack > 0:
			level += (target - level) / float64(w.attack)
			w.attack--
		case level > target && w.release > 0:
			level += (target - level) / float64(w.release)
			w.release--
		default:
			level = target
		}
		amp := min(127, response.at(level)*50.8*w.gain*2)
		v := math.Sin(w.phase)
		if w.transient > 0 {
			env := math.Sin(float64(25-w.transient) / 24 * math.Pi)
			v = (v - .12*env*env*math.Sin(3*w.phase)) / 1.12
			w.transient--
		}
		out[i] = byte(math.RoundToEven(128 + v*amp))
		w.phase = math.Mod(w.phase+2*math.Pi*80/1000, 2*math.Pi)
	}
	w.level = float32(level)
	if w.target == 0 && w.release == 0 {
		w.phase = 0
	}
	return
}
