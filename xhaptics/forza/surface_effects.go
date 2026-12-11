// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package forza

import (
	"math"
	"slices"
	"time"
)

// The telemetry selector holds its candidate in receipt time. The renderer
// separately holds the last selected waveform for a number of output ticks.
type surfaceEffects struct {
	waterEnabled, waterOutput, stripEnabled, stripOutput bool
	puddleDepth, puddleGain, minimumSpeed                float32
	stripMS                                              float32
	kind                                                 bodyKind
	until                                                time.Duration
	remaining                                            int
	candidate                                            bool
	speed                                                float64
	level                                                [2]float64
	stripClassifier                                      stripClassifier
	motion                                               [2][]stripMotion
	sortedMotion                                         []float32
	pulse, carrier, texture                              float64
	waterPhase, waterMod                                 float64
}

// A pair of narrow surface-rumble spikes on the same side may also identify
// a strip, even when Forza does not set the explicit wheel flags.
type stripClassifier struct {
	wheels                               [4]time.Duration
	seen                                 [4]bool
	active, pending                      uint8
	lastActive, lastSingle, pendingSince time.Duration
}

func (c *stripClassifier) mask(m Frame, now time.Duration) uint8 {
	var explicit, near, matched uint8
	window := time.Duration(min(.6, max(.08, 3.4/max(.1, float64(m.SpeedKMH)/3.6))) * float64(time.Second))
	for i, v := range m.Surface {
		side := uint8(1 << (i % 2))
		v = max(v, -v)
		if m.RumbleStrip[i] {
			explicit |= side
		}
		if .22 <= v && v <= .28 {
			c.wheels[i], c.seen[i] = now, true
		}
		if .18 <= v && v <= .32 {
			near |= side
		}
	}
	if explicit != 0 {
		c.active, c.pending, c.lastActive = explicit, 0, now
		if explicit != 3 {
			c.lastSingle = now
		}
		return explicit
	}
	for i := range 2 {
		a, b := c.wheels[i], c.wheels[i+2]
		if c.seen[i] && c.seen[i+2] && now-min(a, b) <= window && max(a-b, b-a) <= window {
			matched |= 1 << i
		}
	}
	if matched == 3 && c.active != 3 && (c.active == 0 || now-c.lastSingle > 250*time.Millisecond) {
		matched = 0
	}
	if matched == 0 && (near == 1 || near == 2) && (near == c.active || near == c.pending) {
		matched = near
	}
	switch {
	case matched != 0 && matched == c.active:
		c.lastActive = now
	case matched != 0 && matched == c.pending && now-c.pendingSince >= 60*time.Millisecond:
		c.pending, c.active, c.lastActive = 0, matched, now
	case matched != c.pending:
		c.pending, c.pendingSince = matched, now
	}
	if c.lastActive == now && (c.active == 1 || c.active == 2) {
		c.lastSingle = now
	}
	if now-c.lastActive > 120*time.Millisecond {
		c.active = 0
	}
	return c.active
}

type stripMotion struct {
	when  time.Duration
	delta float32
}

// The 90th percentile of the past two seconds normalizes each side for its
// suspension travel range. Meter-based travel uses a fixed divisor instead.
func (s *surfaceEffects) motionScale(side int, now time.Duration, delta float32) float32 {
	samples := append(s.motion[side], stripMotion{now, delta})
	for now-samples[0].when > 2*time.Second {
		samples = samples[1:]
	}
	s.motion[side] = samples
	s.sortedMotion = s.sortedMotion[:0]
	for _, v := range samples {
		s.sortedMotion = append(s.sortedMotion, v.delta)
	}
	slices.Sort(s.sortedMotion)
	idx := int(math.Ceil(.9*float64(len(samples)))) - 1
	return min(.08, max(.012, s.sortedMotion[idx]))
}

func waterLevel(depth, threshold float32) float32 {
	depth = max(depth, -depth)
	switch {
	case depth == 0:
		return 0
	case depth < .00005:
		return .3
	case depth >= .5:
		return 1
	default:
		return min(1, max(.3, depth/max(.08, 8*threshold)))
	}
}

// The road and strip classifiers smooth the same two side levels as one
// contact moves from an ordinary road surface onto a curb or back.
type contactHistory struct {
	active bool
	level  [2]float64
	last   time.Duration
}

func (s *surfaceEffects) update(m, prev Frame, now time.Duration, holdMS, releaseMS, light, heavy float32, history *contactHistory, dt float64) {
	s.candidate = false
	var water, strip [2]float64
	mask := uint8(0)
	if s.stripEnabled && !(s.waterEnabled && m.SpeedKMH >= s.minimumSpeed && m.Puddle != [4]float32{}) {
		mask = s.stripClassifier.mask(m, now)
	}
	hasStrip := mask != 0 && m.SpeedKMH >= s.minimumSpeed
	for i := range 2 {
		if m.SpeedKMH < s.minimumSpeed || !m.Race {
			continue
		}
		water[i] = float64(max(waterLevel(m.Puddle[i], s.puddleDepth), waterLevel(m.Puddle[i+2], s.puddleDepth)))
		if mask&(1<<i) != 0 {
			magnitude := max(m.Surface[i], -m.Surface[i], m.Surface[i+2], -m.Surface[i+2])
			width := float64(max(light, heavy)) - float64(max(0, light))
			span := max(.75, width+.35, width+3*max(.05, width))
			strip[i] = max(float64(float32(.55)), min(1, (float64(magnitude)-float64(light))/span))
		}
	}
	switch {
	case s.waterEnabled && max(water[0], water[1]) > 0:
		history.active = false
		s.kind, s.level, s.until = puddle, water, now+receiptDuration(max(holdMS, releaseMS))
		s.candidate = true
	case s.stripEnabled && hasStrip:
		s.kind, s.until = rumbleStrip, now+receiptDuration(s.stripMS)
		s.candidate = true
		for i, base := range strip {
			if base <= 0 || !history.active {
				s.level[i] = base
				continue
			}
			// Strip impulses follow suspension motion, with the travel distance
			// signal used by titles/cars without normalized suspension telemetry.
			values, previous, divisor := m.Suspension, prev.Suspension, float32(.012)
			if !hasTravel(values) {
				values, previous, divisor = m.Travel, prev.Travel, .025
			}
			a, b := values[i]-previous[i], values[i+2]-previous[i+2]
			impulse := max(a, -a, b, -b)
			if dt <= 0 || dt > .2 || hasTravel(m.Suspension) != hasTravel(prev.Suspension) {
				impulse = 0
			} else if hasTravel(m.Suspension) {
				divisor = s.motionScale(i, now, impulse)
			}
			delta := min(1, impulse/divisor)
			target := max(base, float64(float32(.55))*base+float64(.85*delta*(.78+.22*min(1, m.SpeedKMH/80))))
			tau := .07
			if target >= history.level[i] {
				tau = .035
			}
			s.level[i] = history.level[i] + (target-history.level[i])*(1-math.Exp(-dt/tau))
		}
		history.active, history.level = true, s.level
	}
	if s.candidate {
		s.schedule(m, holdMS)
	}
}

func (s *surfaceEffects) schedule(m Frame, holdMS float32) {
	s.speed = float64(m.SpeedKMH)
	if s.kind == rumbleStrip {
		s.remaining = holdTicks(s.stripMS, 120)
	} else {
		s.remaining = holdTicks(holdMS, 180)
	}
}

func (s *surfaceEffects) tick(roughGain float32) (left, right Block) {
	s.remaining--
	if s.kind == puddle {
		return s.waterTick()
	}
	speed := s.speed
	x := min(1, max(0, (speed-50)/150))
	amp := min(127, max(0, float64(roughGain)*(127./1.4)))
	for i := range left {
		pulse := math.Pow(max(0, math.Sin(s.pulse)), 3.2-1.95*x)
		texture := (.72*math.Sin(s.texture) + .18*math.Sin(1.67*s.texture+.35)) * (.11 - .03*x) * (.35 + .65*pulse)
		wave := (.88*math.Sin(s.carrier)+.1*math.Sin(.51*s.carrier+.45))*(.04+.44*x+(1.18-.66*x)*pulse)*(.82+.23*x) + texture
		for side, out := range []*Block{&left, &right} {
			v := min(1, max(-1, wave*.86))
			sample := motor(128 + amp*saturate(v, .64-.32*x))
			out[i] = motor(128 + float64(int(sample)-128)*min(1, s.level[side]))
		}
		const step = 2 * math.Pi / 1000
		s.pulse = math.Mod(s.pulse+min(32, 5+.14*speed)*step, 2*math.Pi)
		s.carrier = math.Mod(s.carrier+min(68, 43+.07*speed)*step, 2*math.Pi)
		s.texture = math.Mod(s.texture+min(148, 78+.38*speed)*step, 2*math.Pi)
	}
	return
}

func (s *surfaceEffects) waterTick() (left, right Block) {
	speed := s.speed
	var level float32
	switch {
	case speed <= 8:
		level = .3 + .12*float32(speed/8)
	case speed <= 25:
		level = .42 + .4*float32((speed-8)/17)
	case speed <= 55:
		level = .82 + .3*float32((speed-25)/30)
	default:
		level = 1.12 + .16*float32(min(1, (speed-55)/55))
	}
	amp := min(63, 34*level*s.puddleGain)
	for i := range left {
		wave := float32(math.Sin(s.waterPhase) * (.72 + .28*max(0, math.Sin(s.waterMod))))
		v := int(motor(float64(128+amp*wave))) - 128
		left[i] = motor(float64(128 + float32(v)*float32(s.level[0])))
		right[i] = motor(float64(128 + float32(v)*float32(s.level[1])))
		const step = 2 * math.Pi / 1000
		s.waterPhase = math.Mod(s.waterPhase+min(58, 42+.08*speed)*step, 2*math.Pi)
		s.waterMod = math.Mod(s.waterMod+min(9, 3+.035*speed)*step, 2*math.Pi)
	}
	return
}
