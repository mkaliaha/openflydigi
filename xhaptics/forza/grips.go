// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package forza

import (
	"fmt"
	"math"
	"time"
)

type bodyKind uint8

const (
	engine bodyKind = iota
	tireSlip
	absPulse
	lockPulse
	shiftKick
	lightRoad
	heavyRoad
)

// Grips renders the combustion engine and road, braking and shift events.
// A shift updates engine amplitude while pausing the carrier phase.
type Grips struct {
	bed      *EngineBed
	frame    Frame
	road     road
	roadHeld bool

	brakeMin, brakeSpeed               float32
	absSlip, absCombined, lockRotation float32
	absGain, lockGain                  float32
	absEnabled, lockEnabled            bool

	shiftDuration, shiftIndex int
	shiftGain, shiftPhase     float64
	lastShift                 time.Duration
	shifted                   bool

	slipCurve              curve
	threshold, speed, gain float32
	hold, until            time.Duration
	remaining              int
	levels                 [2]float32
	phase, pulse           float64
	strength               float32

	kind, playing bodyKind
	fade          int
	last, from    [2]byte
}

func (g *Grips) active() bool {
	switch g.playing {
	case engine:
		return g.bed.amplitude*127/64*g.bed.duck > .5
	case lightRoad, heavyRoad:
		return g.road.speed > 1
	default:
		return true
	}
}

func NewGrips(settings map[string]any) (*Grips, error) {
	b, err := NewEngineBed(settings)
	if err != nil {
		return nil, err
	}
	g := &Grips{bed: b, last: [2]byte{128, 128}}
	g.road.texture = [2]float64{.3, 2.1}
	g.road.pulse = [2]float64{.8, 3}
	var hold, shiftDuration, shiftGain float32
	for key, dst := range map[string]*float32{
		"grip_rough_light_threshold":    &g.road.light,
		"grip_rough_heavy_threshold":    &g.road.heavy,
		"grip_rough_surface_gain":       &g.road.gain,
		"abs_brake_threshold":           &g.brakeMin,
		"abs_min_speed_kmh":             &g.brakeSpeed,
		"abs_slip_ratio_threshold":      &g.absSlip,
		"abs_combined_slip_threshold":   &g.absCombined,
		"wheel_lock_rotation_threshold": &g.lockRotation,
		"grip_abs_body_gain":            &g.absGain,
		"grip_wheel_lock_body_gain":     &g.lockGain,
		"gear_shift_duration_ms":        &shiftDuration,
		"grip_shift_gain":               &shiftGain,
		"grip_slip_body_threshold":      &g.threshold,
		"grip_slip_body_min_speed_kmh":  &g.speed,
		"grip_tire_slip_body_gain":      &g.gain,
		"grip_event_hold_ms":            &hold,
	} {
		v, ok := settings[key].(float64)
		if !ok || !finite(float64(float32(v))) {
			return nil, fmt.Errorf("invalid %s", key)
		}
		*dst = float32(v)
	}
	for key, dst := range map[string]*bool{"enable_grip_abs_body": &g.absEnabled, "enable_grip_wheel_lock_body": &g.lockEnabled} {
		v, ok := settings[key].(bool)
		if !ok {
			return nil, fmt.Errorf("invalid %s", key)
		}
		*dst = v
	}
	g.shiftDuration = int(math.Round(min(500, max(60, float64(shiftDuration)))))
	g.shiftIndex = g.shiftDuration
	g.shiftGain = min(63, max(0, 86*.85*float64(shiftGain)))
	g.hold = time.Duration(hold * float32(time.Millisecond))
	for i := 1; i <= 5; i++ {
		x, ok := settings[fmt.Sprintf("grip_slip_curve_x%d", i)].(float64)
		y, valid := settings[fmt.Sprintf("grip_slip_curve_y%d", i)].(float64)
		if !ok || !valid || !finite(float64(float32(x))) || !finite(float64(float32(y))) || i > 1 && float64(float32(x)) <= g.slipCurve[i-2].x {
			return nil, fmt.Errorf("invalid slip curve point %d", i)
		}
		g.slipCurve = append(g.slipCurve, point{float64(float32(x)), float64(float32(y))})
	}
	return g, nil
}

func (g *Grips) slip(v float32) float32 {
	x := v*3/7 - g.threshold
	if x <= 0 {
		return 0
	}
	base := float32(0)
	for _, p := range g.slipCurve {
		if p.y > 1e-6 {
			break
		}
		base = max(base, float32(p.x))
	}
	return float32(g.slipCurve.at(float64(x+base))) / 100
}

func (g *Grips) Update(m Frame, now time.Duration) {
	if g.frame.Race && m.Gear != g.frame.Gear && (!g.shifted || now-g.lastShift >= 150*time.Millisecond) {
		g.shiftIndex, g.shiftPhase = 0, 0
		g.bed.duckSamples = min(g.shiftDuration, 100) + 180
		g.shifted, g.lastShift = true, now
	}
	prev := g.frame
	g.frame = m
	if g.road.update(m, prev, now, max(1, int(g.hold/Period))) {
		g.roadHeld = true
		g.until = now + g.hold
		return
	}
	var levels [2]float32
	if m.SpeedKMH >= g.speed {
		for side := range levels {
			a, b := m.CombinedSlip[side], m.CombinedSlip[side+2]
			levels[side] = g.slip(max(a, -a, b, -b))
		}
	}
	kind := tireSlip
	strength := max(levels[0], levels[1])
	if float32(m.Brake) >= g.brakeMin && m.SpeedKMH >= g.brakeSpeed {
		var ratio, combined, lock float32
		var sides [2]float32
		for i, v := range m.Rotation {
			ratio = max(ratio, m.SlipRatio[i], -m.SlipRatio[i])
			combined = max(combined, m.CombinedSlip[i], -m.CombinedSlip[i])
			if a := max(v, -v); a < g.lockRotation {
				lock = max(lock, 1-a/g.lockRotation)
				sides[i%2] = 1
			}
		}
		if g.lockEnabled && lock > 0 {
			kind, levels, strength = lockPulse, sides, max(.28, lock)
		} else if g.absEnabled && (ratio >= g.absSlip || combined >= g.absCombined) {
			kind, levels = absPulse, [2]float32{1, 1}
			strength = min(1, max(.28, (ratio-g.absSlip)/max(.4, 1.8*g.absSlip), (combined-g.absCombined)/max(.4, 1.8*g.absCombined)))
		}
	}
	if strength > 0 {
		g.roadHeld = false
		if g.kind != kind {
			g.phase, g.pulse = 0, 0
		}
		g.kind, g.strength = kind, strength
		g.levels = levels
		g.until = now + g.hold
	}
	if now < g.until {
		if g.roadHeld {
			g.road.remaining = max(1, int(g.hold/Period))
			g.road.snapshot(m)
			return
		}
		g.remaining = max(1, int(g.hold/Period))
	}
}

func motor(v float64) byte { return byte(math.RoundToEven(min(255, max(0, v)))) }

func (g *Grips) Tick() (left, right Block) {
	if g.shiftIndex < min(g.shiftDuration, 100) {
		g.bed.advance(g.frame, false)
		left = silence()
		g.shift(left[:], false)
		g.last = [2]byte{left[7], left[7]}
		g.fade = 0
		g.playing = shiftKick
		return left, left
	}
	next := engine
	if g.remaining > 0 && g.shiftIndex >= g.shiftDuration {
		next = g.kind
	}
	if g.road.remaining > 0 && g.shiftIndex >= g.shiftDuration {
		next = g.road.kind
	}
	if next != g.playing {
		g.from = g.last
		g.fade = 32
		if g.playing == shiftKick || g.playing >= lightRoad && g.road.speed <= 1 {
			g.fade = 0
		}
		g.playing = next
	}
	if next == lightRoad || next == heavyRoad {
		left, right = g.road.tick()
	} else if next != engine {
		g.remaining--
		left, right = g.body()
	} else {
		left = g.bed.Tick(g.frame)
		if g.shiftIndex < g.shiftDuration {
			g.shift(left[:], true)
		}
		right = left
	}
	for i := range left {
		if g.fade == 0 {
			break
		}
		a := float64(33-g.fade) / 32
		for j, col := range []*Block{&left, &right} {
			if next == engine || (next >= lightRoad && g.road.level[j] > 0) || (next < lightRoad && g.levels[j] > 0) {
				from := float64(g.from[j])
				col[i] = motor(from + (float64(col[i])-from)*a)
			}
		}
		g.fade--
	}
	g.last = [2]byte{left[7], right[7]}
	return
}

// A shift first replaces the engine, then its tail is mixed at reduced gain.
func (g *Grips) shift(out []byte, tail bool) {
	for i := range out {
		if g.shiftIndex >= g.shiftDuration {
			return
		}
		t := float64(g.shiftIndex) / 1000
		a := t - .018
		env := ease(a/.018) * math.Exp(-max(0, a-.018)/.052)
		if t > .155 {
			env = .16 * math.Exp(-(t-.155)/(.05+.8*max(.001, float64(g.shiftDuration)/1000-.155)))
		}
		p := g.shiftPhase
		v := .88*math.Sin(p) + .16*math.Sin(p*.5+1.1)
		v += .08 * math.Sin(p*1.65+.55) * math.Exp(-max(0, a)/.038)
		v -= .18 * math.Sin(p*.5+.15) * math.Exp(-max(0, a-.065)/.045)
		v = .94 * math.Tanh(v/.94)
		v = saturate(v, .58)
		amp := env * g.shiftGain
		value := motor(128 + min(.98, max(-.98, v))*amp)
		if tail {
			scale := min(1, max(1, g.shiftGain*.3)/max(1, amp))
			value = motor(float64(out[i]) + (float64(value)-128)*scale)
		}
		out[i] = value
		g.shiftPhase = math.Mod(p+2*math.Pi*.1, 2*math.Pi)
		g.shiftIndex++
	}
}

func saturate(v, drive float64) float64 {
	return v + drive*(math.Tanh(v*1.65)/math.Tanh(1.65)-v)
}

func (g *Grips) body() (left, right Block) {
	strength := g.strength
	freq, mod, amp := float32(70), float32(0), g.gain*(float32(710)/18)
	switch g.kind {
	case absPulse:
		freq = 106 + 18*strength
		mod = min(12, 7+2.5*strength+g.frame.SpeedKMH/110)
		amp = g.absGain * (66 + 42*strength)
	case lockPulse:
		freq = 52 + 12*strength
		amp = g.lockGain * (26 + 56*strength)
	}
	amp = min(float32(63), amp)
	for i := range left {
		p := g.phase
		s := math.Sin(p)
		x := s * math.Abs(s)
		switch g.kind {
		case absPulse:
			v := .78*s + .07*math.Sin(.5*p+1.1) + .15*math.Sin(1.42*p+.35)
			x = saturate(.98*math.Tanh(v/.98), .78) * (.6 + .4*math.Pow(.5+.5*math.Sin(g.pulse+.52), 1.25))
		case lockPulse:
			x = saturate(.75*s+(.02+.02*float64(strength))*math.Sin(2*p+.42), .36+.08*float64(strength))
		}
		v := float32(int(motor(float64(128+amp*float32(x)))) - 128)
		left[i] = motor(float64(128 + v*g.levels[0]))
		right[i] = motor(float64(128 + v*g.levels[1]))
		g.phase = math.Mod(p+float64(freq)*2*math.Pi/1000, 2*math.Pi)
		g.pulse = math.Mod(g.pulse+float64(mod)*2*math.Pi/1000, 2*math.Pi)
	}
	return
}
