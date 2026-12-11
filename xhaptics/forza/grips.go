// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package forza

import (
	"fmt"
	"math"
	"time"
)

type bodyKind uint8

type slipPoint struct{ x, y float32 }

const (
	engine bodyKind = iota
	tireSlip
	absPulse
	lockPulse
	shiftKick
	lightRoad
	heavyRoad
	rumbleStrip
	puddle
	wallImpact
	smashCollision
	landingImpact
	suspensionHit
	impactGuard
)

// Grips selects and renders the stock engine bed, road contact, braking,
// slip, shift and impact effects at the independent motor clock.
type Grips struct {
	impact          impactPlayback
	bedDefaults     EngineBed
	bed             *EngineBed
	frame, previous Frame
	road            road
	held            bodyKind
	contact         contactHistory
	surfaces        surfaceEffects
	started         bool

	brakeMin, brakeSpeed                           float32
	absSlip, absCombined, lockRotation             float32
	absGain, lockGain                              float32
	absEnabled, lockEnabled                        bool
	slipEnabled, slipOutput, absOutput, lockOutput bool
	shiftEnabled                                   bool
	bodyOutput, immersive                          bool
	holdMS, releaseMS                              float32

	shiftDuration, shiftIndex int
	shiftGain, shiftPhase     float64
	lastShift                 time.Duration
	shifted, shiftTail        bool

	lastPulse              bodyKind
	slipCurve              [5]slipPoint
	threshold, speed, gain float32
	until                  time.Duration
	remaining              int
	levels                 [2]float32
	phase, pulse           float64
	strength, bodySpeed    float32

	kind, playing bodyKind
	fade          int
	last, from    [2]byte
}

func (g *Grips) active() bool {
	switch g.playing {
	case engine:
		return g.shiftTail || g.bed.active()
	case wallImpact:
		return g.impact.gain > 0
	case lightRoad, heavyRoad:
		return g.road.speed > 1
	default:
		return true
	}
}

func NewGrips(settings map[string]any, bank *Samples) (*Grips, error) {
	b, err := NewEngineBed(settings)
	if err != nil {
		return nil, err
	}
	g := &Grips{bed: b, bedDefaults: *b, last: [2]byte{128, 128}}
	if bank == nil {
		return nil, fmt.Errorf("racing grip sample bank required")
	}
	g.impact.bank = bank
	g.road.texture = [2]float64{.3, 2.1}
	g.road.pulse = [2]float64{.8, 3}
	var shiftDuration, shiftGain float32
	for key, dst := range map[string]*float32{
		"grip_rough_light_threshold":       &g.road.light,
		"grip_rough_heavy_threshold":       &g.road.heavy,
		"grip_rough_surface_gain":          &g.road.gain,
		"abs_brake_threshold":              &g.brakeMin,
		"abs_min_speed_kmh":                &g.brakeSpeed,
		"abs_slip_ratio_threshold":         &g.absSlip,
		"abs_combined_slip_threshold":      &g.absCombined,
		"wheel_lock_rotation_threshold":    &g.lockRotation,
		"grip_abs_body_gain":               &g.absGain,
		"grip_wheel_lock_body_gain":        &g.lockGain,
		"gear_shift_duration_ms":           &shiftDuration,
		"grip_shift_gain":                  &shiftGain,
		"grip_slip_body_threshold":         &g.threshold,
		"grip_slip_body_min_speed_kmh":     &g.speed,
		"grip_tire_slip_body_gain":         &g.gain,
		"grip_event_release_ms":            &g.releaseMS,
		"grip_event_hold_ms":               &g.holdMS,
		"grip_rumble_strip_hold_ms":        &g.surfaces.stripMS,
		"grip_puddle_gain":                 &g.surfaces.puddleGain,
		"grip_puddle_depth_threshold":      &g.surfaces.puddleDepth,
		"grip_body_event_min_speed_kmh":    &g.surfaces.minimumSpeed,
		"grip_wall_impact_gain":            &g.impact.gain,
		"grip_wall_impact_min_speed_kmh":   &g.impact.minSpeed,
		"grip_wall_impact_speed_drop_kmh":  &g.impact.drop,
		"grip_wall_impact_accel_threshold": &g.impact.accel,
		"grip_wall_impact_cooldown_ms":     &g.impact.cooldown,
		"grip_collision_vel_threshold":     &g.impact.collisionThreshold,
		"grip_suspension_thud_delta_m":     &g.impact.travelThreshold,
		"grip_suspension_hit_delta_per_s":  &g.impact.suspensionRate,
		"grip_landing_impact_threshold":    &g.impact.landingAccel,
	} {
		v, ok := settings[key].(float64)
		if !ok || !finite(float64(float32(v))) {
			return nil, fmt.Errorf("invalid %s", key)
		}
		*dst = float32(v)
	}
	for key, dst := range map[string]*bool{
		"enable_grip_abs_body":               &g.absEnabled,
		"enable_grip_wheel_lock_body":        &g.lockEnabled,
		"enable_grip_immersive_beta":         &g.immersive,
		"enable_grip_shift_kick":             &g.shiftEnabled,
		"enable_grip_tire_slip_body":         &g.slipEnabled,
		"enable_grip_tire_slip_body_output":  &g.slipOutput,
		"enable_grip_abs_body_output":        &g.absOutput,
		"enable_grip_wheel_lock_body_output": &g.lockOutput,
		"enable_grip_body_low_output":        &g.bodyOutput,
		"enable_grip_wall_impact":            &g.impact.wallEnabled,
		"enable_grip_wall_impact_output":     &g.impact.output,
		"enable_grip_puddle":                 &g.surfaces.waterEnabled,
		"enable_grip_puddle_output":          &g.surfaces.waterOutput,
		"enable_grip_rough_surface":          &g.surfaces.stripEnabled,
		"enable_grip_rough_surface_output":   &g.surfaces.stripOutput,
	} {
		v, ok := settings[key].(bool)
		if !ok {
			return nil, fmt.Errorf("invalid %s", key)
		}
		*dst = v
	}
	if g.absCombined <= 0 {
		g.absCombined = 1
	}
	if g.absSlip <= 0 {
		g.absSlip = 1
	}
	g.impact.detect = g.immersive
	master := float32(b.gain)
	g.road.gain *= master
	g.absGain *= master
	g.lockGain *= master
	g.gain *= master
	g.surfaces.puddleGain *= master
	g.shiftDuration = int(math.Round(min(500, max(60, float64(shiftDuration)))))
	g.shiftIndex = g.shiftDuration
	g.shiftGain = min(63, max(0, float64(master)*86*min(2, max(0, .85*float64(shiftGain)))))
	for i := 1; i <= 5; i++ {
		x, ok := settings[fmt.Sprintf("grip_slip_curve_x%d", i)].(float64)
		y, valid := settings[fmt.Sprintf("grip_slip_curve_y%d", i)].(float64)
		if !ok || !valid || !finite(float64(float32(x))) || !finite(float64(float32(y))) || i > 1 && float32(x) <= g.slipCurve[i-2].x {
			return nil, fmt.Errorf("invalid slip curve point %d", i)
		}
		g.slipCurve[i-1] = slipPoint{float32(x), float32(y) / 100}
	}
	return g, nil
}

// ResetOutput clears the renderer's oscillators, effect holds and transition
// memory when the adapter hands the grips to native rumble or rearms.
func (g *Grips) ResetOutput() {
	// The receipt-time classifier continues to run during native water. Its
	// previous frame, axle timestamps and smoothed road levels survive rearm.
	*g.bed = g.bedDefaults
	g.frame = Frame{}
	g.impact.ticks, g.impact.index, g.impact.guard, g.impact.recovery = 0, 0, 0, 0
	g.impact.previousSample, g.impact.latched = 0, false
	g.remaining, g.surfaces.remaining, g.road.remaining = 0, 0, 0
	g.phase, g.pulse = 0, 0
	g.road.phase, g.road.mod = 0, 0
	g.road.texture, g.road.pulse = [2]float64{.3, 2.1}, [2]float64{.8, 3}
	g.surfaces.pulse, g.surfaces.carrier, g.surfaces.texture = 0, 0, 0
	g.surfaces.waterPhase, g.surfaces.waterMod = 0, 0
	g.shiftIndex, g.shiftPhase, g.shiftTail = g.shiftDuration, 0, false
	g.playing, g.lastPulse, g.fade, g.started = engine, engine, 0, false
	g.last = [2]byte{128, 128}
}

func (g *Grips) slip(v float32) float32 {
	x := max(0, v*3/7) - max(0, g.threshold)
	if x <= 0 {
		return 0
	}
	base := g.slipCurve[0].x
	for _, p := range g.slipCurve {
		if p.y <= 1e-6 {
			base = max(base, p.x)
		}
	}
	x += base
	prev := g.slipCurve[0]
	if x <= prev.x {
		return prev.y
	}
	for _, curr := range g.slipCurve[1:] {
		if x <= curr.x {
			return (curr.y-prev.y)*(x-prev.x)/max(.0001, curr.x-prev.x) + prev.y
		}
		prev = curr
	}
	return prev.y
}

// The stock adapter truncates milliseconds on the packet receipt clock.
func receiptDuration(ms float32) time.Duration { return time.Duration(int32(ms)) * time.Millisecond }

// Renderer holds round the number of 8 ms ticks to nearest even; the
// telemetry classifier separately measures its release deadline in receipt time.
func holdTicks(ms, fallback float32) int {
	if ms <= 0 {
		ms = fallback
	}
	return int(math.RoundToEven(float64(min(700, max(20, ms))) / 8))
}

func (g *Grips) Update(m Frame, now time.Duration) {
	prev := g.previous
	g.previous = m
	// Only a telemetry receipt can enable the engine again after the guard.
	g.bed.mutedByImpact = g.impact.ticks > 0 || g.impact.guard > 0
	g.bed.update(m)
	kind := g.classify(m, prev, now)
	g.frame = m
	if !m.Race {
		// Menu clears the playback slots. Receipt-time holds and wheel
		// history can still supply the first candidate when driving resumes.
		g.remaining, g.road.remaining, g.surfaces.remaining = 0, 0, 0
		g.shiftIndex = g.shiftDuration
		g.impact.ticks, g.impact.guard, g.impact.recovery = 0, 0, 0
		g.impact.latched = false
		return
	}
	switch kind {
	case wallImpact, smashCollision, landingImpact, suspensionHit:
		if g.impact.start() {
			g.remaining, g.road.remaining, g.surfaces.remaining = 0, 0, 0
			g.bed.mutedByImpact = true
		}
	case rumbleStrip, puddle:
		g.road.remaining = 0
		g.surfaces.schedule(m, g.holdMS)
	case lightRoad, heavyRoad:
		g.surfaces.remaining = 0
		g.road.snapshot(m)
		g.road.remaining = holdTicks(g.holdMS, 140)
	case tireSlip, absPulse, lockPulse:
		if g.lastPulse != kind {
			g.lastPulse = kind
			g.phase, g.pulse = 0, 0
			g.impact.index = 0
		}
		g.kind, g.bodySpeed = kind, m.SpeedKMH
		g.remaining = holdTicks(g.holdMS, 100)
	default:
		if now >= g.until && g.impact.ticks == 0 {
			g.impact.latched = false
		}
	}
	if prev.Race && m.Gear != prev.Gear && (m.Accel > 5 || m.Brake > 5) {
		g.updateShift(now)
	}
}

// Classify every accepted receipt. Held body and road events refresh their
// motor slots with the current vehicle speed until the receipt deadline.
func (g *Grips) classify(m, prev Frame, now time.Duration) bodyKind {
	dt := (now - g.contact.last).Seconds()
	g.contact.last = now
	wallHeld := (g.held == wallImpact || g.held == smashCollision) && now < g.until
	wet := g.surfaces.waterEnabled && m.SpeedKMH >= g.surfaces.minimumSpeed && m.Puddle != [4]float32{}
	hit := g.impact.candidate(m, prev, now, g.surfaces.minimumSpeed, g.road.light, wallHeld, wet)
	if hit != engine {
		g.held, g.until = hit, now+receiptDuration(max(impactHoldMS(hit), g.holdMS, g.releaseMS))
		g.contact.active = false
		return hit
	}
	if wallHeld {
		return engine
	}
	g.surfaces.update(m, prev, now, g.holdMS, g.releaseMS, g.road.light, g.road.heavy, &g.contact, dt)
	if g.surfaces.candidate {
		g.held, g.until = g.surfaces.kind, g.surfaces.until
		return g.held
	}
	if g.surfaces.stripEnabled && g.road.update(m, prev, g.surfaces.minimumSpeed, &g.contact, dt) {
		g.held, g.until = g.road.kind, now+receiptDuration(max(g.holdMS, g.releaseMS))
		return g.held
	}
	kind, levels, strength := g.bodyCandidate(m)
	if strength > 0 {
		g.held, g.levels, g.strength = kind, levels, strength
		g.until = now + receiptDuration(max(g.holdMS, g.releaseMS, 90))
		return kind
	}
	if now < g.until && g.held != rumbleStrip && impactHoldMS(g.held) == 0 {
		return g.held
	}
	return engine
}

// Shift eligibility is checked after submitting (or holding) the grip
// candidate, so a newly latched impact can block a simultaneous shift.
func (g *Grips) updateShift(now time.Duration) {
	if !g.immersive || !g.shiftEnabled || g.impact.latched || g.shifted && now-g.lastShift < 150*time.Millisecond {
		return
	}
	g.shiftIndex, g.shiftPhase = 0, 0
	g.bed.duckSamples = min(g.shiftDuration, 100) + 180
	if g.shiftGain > 0 {
		g.shifted, g.lastShift = true, now
	}
}

func (g *Grips) bodyCandidate(m Frame) (bodyKind, [2]float32, float32) {
	var levels [2]float32
	if g.slipEnabled && m.SpeedKMH >= g.speed {
		for side := range levels {
			a, b := m.CombinedSlip[side], m.CombinedSlip[side+2]
			levels[side] = g.slip(max(a, -a, b, -b))
		}
	}
	kind := tireSlip
	strength := max(levels[0], levels[1])
	if int(m.Brake) >= max(1, int(g.brakeMin)) && m.SpeedKMH >= g.brakeSpeed {
		var ratio, combined, lock float32
		var sides [2]float32
		for i, v := range m.Rotation {
			ratio = max(ratio, m.SlipRatio[i], -m.SlipRatio[i])
			combined = max(combined, m.CombinedSlip[i], -m.CombinedSlip[i])
			if a, limit := max(v, -v), max(.1, g.lockRotation); a < limit {
				lock = max(lock, (limit-a)/limit)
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
	return kind, levels, strength
}

func (g *Grips) outputEnabled(kind bodyKind) bool {
	switch kind {
	case absPulse:
		return g.absOutput
	case lockPulse:
		return g.lockOutput
	default:
		return g.slipOutput
	}
}

func motor(v float64) byte { return byte(math.RoundToEven(min(255, max(0, v)))) }

func (g *Grips) Tick() (left, right Block) {
	g.shiftTail = false
	if g.impact.ticks > 0 {
		left = g.impact.tick()
		g.playing, g.fade, g.last = wallImpact, 0, [2]byte{left[7], left[7]}
		return left, left
	}
	if g.impact.guard > 0 {
		g.bed.advance(g.frame, bedEnvelopeOnly)
		left = silence()
		g.playing, g.fade, g.last = impactGuard, 0, [2]byte{128, 128}
		g.impact.guard -= 8
		if g.impact.guard == 0 {
			g.impact.recovery = 420
		}
		return left, left
	}
	next := engine
	if g.shiftIndex < min(g.shiftDuration, 100) {
		next = shiftKick
	} else if g.shiftIndex >= g.shiftDuration && g.immersive {
		switch {
		case g.surfaces.remaining > 0 && (g.surfaces.kind == puddle && g.surfaces.waterOutput || g.surfaces.kind == rumbleStrip && g.surfaces.stripOutput):
			next = g.surfaces.kind
		case g.road.remaining > 0 && g.surfaces.stripOutput:
			next = g.road.kind
		case g.remaining > 0 && g.bodyOutput && g.outputEnabled(g.kind):
			next = g.kind
		}
	}
	if next != g.playing {
		g.from = g.last
		g.fade = 32
		if !g.started || g.playing == wallImpact || g.playing == impactGuard || (g.playing == engine && !g.bed.canFade()) || next == puddle || g.playing == puddle || next == shiftKick || g.playing == shiftKick || (g.playing == lightRoad || g.playing == heavyRoad) && g.road.speed <= 1 {
			g.fade = 0
		}
		g.playing = next
	}
	g.started = true
	if next == shiftKick {
		g.bed.advance(g.frame, bedEnvelopeOnly)
		left = silence()
		g.shift(left[:], false)
		right = left
	} else if next == rumbleStrip || next == puddle {
		left, right = g.surfaces.tick(g.road.gain)
	} else if next == lightRoad || next == heavyRoad {
		left, right = g.road.tick()
	} else if next != engine {
		g.remaining--
		left, right = g.body()
	} else {
		g.shiftTail = g.shiftIndex < g.shiftDuration
		mode := bedNormal
		if g.shiftTail {
			mode = bedShiftTail
		}
		left = g.bed.advance(g.frame, mode)
		if !g.bed.canFade() {
			g.fade = 0
		}
		if g.shiftTail {
			g.shift(left[:], true)
		}
		right = left
	}
	g.impact.recover(&left, &right, g.active())
	for i := range left {
		if g.fade == 0 {
			break
		}
		a := float64(33-g.fade) / 32
		for j, col := range []*Block{&left, &right} {
			if next == engine || next == rumbleStrip && g.surfaces.level[j] > 0 || (next == lightRoad || next == heavyRoad) && g.road.level[j] > 0 || (next < lightRoad && g.levels[j] > 0) {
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
		mod = min(12, 7+2.5*strength+g.bodySpeed/110)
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
