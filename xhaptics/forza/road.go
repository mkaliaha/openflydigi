// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package forza

import (
	"math"
)

// Each side follows the stronger wheel. A surface event freezes its own
// speed and suspension snapshot during the short output hold.
type road struct {
	light, heavy, gain float32
	kind               bodyKind
	remaining          int
	speed              float64
	level, suspension  [2]float64
	phase, mod         float64
	texture, pulse     [2]float64
}

func (r *road) snapshot(m Frame) {
	r.speed = float64(m.SpeedKMH)
	for side := range 2 {
		a, b := m.Suspension[side], m.Suspension[side+2]
		r.suspension[side] = float64(max(a, -a, b, -b))
	}
}

func (r *road) update(m, previous Frame, ticks int, minimumSpeed float32, history *contactHistory, dt float64) bool {
	surface := func(i int) float32 {
		a, b := m.Surface[i], m.Surface[i+2]
		return max(a, -a, b, -b)
	}
	peak := max(surface(0), surface(1))
	if peak <= r.light || m.SpeedKMH < minimumSpeed {
		history.active = false
		return false
	}
	r.kind = lightRoad
	if peak > r.heavy {
		r.kind = heavyRoad
	}
	r.snapshot(m)
	r.remaining = ticks
	light := max(float32(0), r.light)
	width := max(light, r.heavy) - light
	span := max(.75, width+.35, width+3*max(float32(.05), width))
	current, prev, limit := m.Suspension, previous.Suspension, float32(.16)
	if !hasTravel(current) {
		current, prev, limit = m.Travel, previous.Travel, .025
	}
	for side := range 2 {
		base := float32(math.Pow(float64(min(1, max(0, (surface(side)-light)/span))), .75))
		if !history.active || dt <= 0 || dt > .2 {
			r.level[side] = float64(base)
			continue
		}
		x, y := current[side]-prev[side], current[side+2]-prev[side+2]
		delta := min(1, max(x, -x, y, -y)/limit)
		if hasTravel(m.Suspension) != hasTravel(previous.Suspension) {
			delta = 0
		}
		target := float64(max(base, .55*base+.85*delta*(.78+.22*min(1, m.SpeedKMH/80))))
		tau := .07
		if target > history.level[side] {
			tau = .035
		}
		r.level[side] = history.level[side] + (target-history.level[side])*(1-math.Exp(-dt/tau))
	}
	history.active, history.level = true, r.level
	return true
}

func noise(x float64) float64 {
	v := math.Sin(12.9898*x+78.233) * 43758.5453
	return v - 2*math.Floor(v*.5) - 1
}

func (r *road) tick() (left, right Block) {
	r.remaining--
	if r.speed <= 1 {
		return silence(), silence()
	}
	x := min(1, max(0, (r.speed-1)/84))
	low := 1 - min(1, max(0, (r.speed-1)/19))
	gain, freq, body, texture, pulse := 32., 48., .47+.57*x, .12-.078*x, .14
	if r.kind == heavyRoad {
		gain, freq, body, texture, pulse = 42, 43, .47+.75*x, .12-.07*x, .18
	}
	gain *= float64(r.gain)
	pulse += (.035 - pulse) * x
	const step = 2 * math.Pi / 1000
	for i := range left {
		env := min(1.04, max(.76, .92+.07*math.Sin(r.mod)+.04*math.Sin(.43*r.mod+1.4)))
		wave := .88*math.Sin(r.phase) + .1*math.Sin(.51*r.phase+.45)
		for j, col := range []*Block{&left, &right} {
			a, b := r.texture[j], r.pulse[j]
			n := noise(b*.73 + a*.17)
			ratio, offset, rate := 1.67, .35, 1.29
			weight := env
			if j == 1 {
				n = noise(b*.71 + a*.19 + 3.7)
				ratio, offset, rate = 1.59, 1.1, 1.23
				weight = .97*env + .03*math.Sin(b)
			}
			v := wave * weight * body
			v += texture * (.72*math.Sin(a) + .18*math.Sin(a*ratio+offset) + .1*n)
			v += low * pulse * math.Pow(max(0, math.Sin(b+.35*n)), 4) * (.62*math.Sin(a*rate+n) + .38*n)
			v *= .86 + .42*min(1, r.suspension[j])
			level := min(1, max(0, r.level[j]))
			scale := .62*level + .38*ease(level/.03)
			col[i] = motor(128 + (float64(min(192, max(64, motor(128+v*gain))))-128)*scale)
			r.texture[j] = math.Mod(a+min(148, 78+.38*r.speed)*(.97+.06*float64(j))*step, 2*math.Pi)
			r.pulse[j] = math.Mod(b+min(18, 5+.11*r.speed)*(.91+.20*float64(j))*step, 2*math.Pi)
		}
		r.phase = math.Mod(r.phase+min(68, freq+.07*r.speed)*step, 2*math.Pi)
		r.mod = math.Mod(r.mod+min(8.5, 2.2+.055*r.speed)*step, 2*math.Pi)
	}
	return
}
