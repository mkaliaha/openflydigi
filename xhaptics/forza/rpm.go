// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package forza

import (
	"fmt"
	"math"
)

type point struct{ x, y float64 }
type curve []point

func (c curve) at(x float64) float64 {
	if x <= c[0].x {
		return c[0].y
	}
	for i := 1; i < len(c); i++ {
		a, b := c[i-1], c[i]
		if x <= b.x {
			return a.y + (b.y-a.y)*min(1, max(0, (x-a.x)/max(1e-6, b.x-a.x)))
		}
	}
	return c[len(c)-1].y
}

// RPM is the continuous right trigger layer. Its frequency and amplitude
// smooth once per packet. Both oscillators advance at the sample rate.
type RPM struct {
	enabled                               bool
	gain                                  float64
	engine                                curve
	frequency, amplitude, phase, modPhase float64
	targetFrequency, modulation           float64
	quietTicks                            int
}

func NewRPM(settings map[string]any) (*RPM, error) {
	enabled, ok := settings["enable_rpm_haptics"].(bool)
	gain, valid := settings["rpm_gain_scale"].(float64)
	if !ok || !valid || gain < 0 || !finite(gain) {
		return nil, fmt.Errorf("invalid racing RPM settings")
	}
	r := &RPM{enabled: enabled, gain: gain, frequency: 40, targetFrequency: 40, modulation: 1}
	for i := 1; i <= 5; i++ {
		x, xok := settings[fmt.Sprintf("grip_engine_curve_x%d", i)].(float64)
		y, yok := settings[fmt.Sprintf("grip_engine_curve_y%d", i)].(float64)
		// The profile compiler stores curve coordinates as single precision.
		x, y = float64(float32(x)), float64(float32(y))
		if !xok || !yok || !finite(x) || !finite(y) || i > 1 && x <= r.engine[i-2].x {
			return nil, fmt.Errorf("invalid engine curve point %d", i)
		}
		r.engine = append(r.engine, point{x, y})
	}
	return r, nil
}

func finite(x float64) bool { return !math.IsNaN(x) && !math.IsInf(x, 0) }

func (r *RPM) target(m Frame) (float64, float64) {
	x := m.RPMRatio
	base := curve{{0, 0}, {.2, 0}, {.35, 5}, {.5, 10}, {.58, 17}, {.68, 27}, {.82, 34}, {1, 33}}.at(x)
	reference := curve{{.35, 0}, {.45, 8}, {.6, 23}, {.8, 82}, {1, 100}}.at(x)
	scale := r.engine.at(x)
	if reference <= 1e-6 {
		scale /= 8
	} else {
		scale /= reference
	}
	scale = min(2, max(0, scale))
	boost := min(1, max(0, (x-.55)/.3))
	gain, mod := 1., 1.
	switch {
	case m.Performance >= 900 || m.Performance == 0 && m.Class >= 5:
		gain += .15 * boost
		mod += .35 * boost
	case m.Performance >= 700 || m.Performance == 0 && m.Class >= 3:
		gain += .08 * boost
		mod += .2 * boost
	}
	taper := 1 - .32*math.Pow(float64(float32(x)), 1.4)
	return min(64, max(0, base*taper*r.gain*scale*gain*2)), mod
}

func (r *RPM) Tick(m Frame, suppress bool) (out Block) {
	quiet := r.quietTicks > 0 && !suppress
	if quiet {
		r.quietTicks--
	}
	if !r.enabled {
		return silence()
	}
	amp, mod := r.target(m)
	if m.Race {
		r.targetFrequency = 40 + 40*m.RPMRatio
		r.modulation = mod
	}
	if suppress || quiet || !m.Race {
		amp = 0
	}
	r.frequency += (r.targetFrequency - r.frequency) * (1 - math.Exp(-8./60))
	r.amplitude += (amp*64/127 - r.amplitude) * (1 - math.Exp(-8./80))
	a := r.amplitude * 127 / 64
	depth := min(.22, max(0, (a-10)/70)) * r.modulation
	const tau = 2 * math.Pi
	step := tau * r.frequency / 1000
	slow := tau * (14 + min(16, r.frequency*.18)) / 1000
	for i := range out {
		v := 128 + math.Sin(r.phase)*a*(1+math.Sin(r.modPhase)*depth) + math.Sin(2*r.phase+.35)*a*depth*.35
		out[i] = byte(math.RoundToEven(float64(float32(min(255, max(0, v-9.9e-7))))))
		r.phase = math.Mod(r.phase+step, tau)
		r.modPhase = math.Mod(r.modPhase+slow, tau)
	}
	return
}
