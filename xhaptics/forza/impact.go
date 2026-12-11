// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package forza

import (
	"math"
	"time"
)

// All four collision candidates select the same 160 ms bilateral strike. The
// native renderer follows it with a quiet guard and slowly restores the mix.
type impactPlayback struct {
	bank                                                      *Samples
	detect, wallEnabled, output                               bool
	gain, minSpeed, drop, accel, cooldown, collisionThreshold float32
	travelThreshold, suspensionRate, landingAccel             float32
	previous, next                                            time.Duration
	ticks, index, guard, recovery                             int
	seen, latched                                             bool
	previousSample                                            float64
}

// The adapter evaluates wall and smashable collisions ahead of an existing
// wall hold. A puddle precedes suspension. A landing or suspension hold is
// used only if none of the wheel, road or braking detectors select an event.
func (p *impactPlayback) candidate(m, prev Frame, now time.Duration, minSpeed, rough float32, wallHeld, wet bool) bodyKind {
	dt := now - p.previous
	valid := p.seen && dt > 0 && dt <= 450*time.Millisecond
	p.seen, p.previous = true, now
	if !p.detect || !p.wallEnabled {
		return engine
	}
	if now >= p.next {
		kind := engine
		if m.SpeedKMH >= minSpeed && max(m.Impact[0], -m.Impact[0]) > max(3, p.collisionThreshold) && max(m.Impact[1], -m.Impact[1]) > 1 {
			kind = smashCollision
		} else if valid && p.wall(m, prev, dt) {
			kind = wallImpact
		}
		if kind != engine {
			p.next = now + receiptDuration(max(0, p.cooldown))
			return kind
		}
	}
	if wallHeld || wet || !valid || m.SpeedKMH < minSpeed {
		return engine
	}
	return p.suspension(m, prev, dt, rough)
}

func impactHoldMS(kind bodyKind) float32 {
	switch kind {
	case wallImpact, smashCollision:
		return 420
	case landingImpact:
		return 160
	case suspensionHit:
		return 120
	default:
		return 0
	}
}

func (p *impactPlayback) start() bool {
	if p.latched || !p.output || p.gain <= 0 {
		return false
	}
	// The output slot replaces the classifier's level and directional weights
	// with 1.0 on both sides for all four candidates (206a09).
	p.ticks, p.index, p.guard, p.recovery, p.previousSample = 20, 0, 480, 0, 0
	p.latched = true
	return true
}

func maxMagnitude(a [3]float32) float32 {
	return max(a[0], -a[0], a[1], -a[1], a[2], -a[2])
}

func hasTravel(values [4]float32) bool {
	for _, value := range values {
		if max(value, -value) > 1e-6 {
			return true
		}
	}
	return false
}

// Both collision detectors prefer travel in meters when the game supplies
// it. Without it, the normalized suspension delta is time-scaled.
func (p *impactPlayback) compression(m, prev Frame, dt time.Duration) (side [2]float32, threshold float32) {
	threshold = p.travelThreshold
	if hasTravel(m.Travel) {
		for i, v := range m.Travel {
			side[i%2] = max(side[i%2], prev.Travel[i]-v)
		}
		return
	}
	threshold = max(threshold, (float32(dt)/1e9)*p.suspensionRate*.35)
	for i, v := range m.Suspension {
		d := v - prev.Suspension[i]
		side[i%2] = max(side[i%2], d, -d)
	}
	return
}

func (p *impactPlayback) suspension(m, prev Frame, dt time.Duration, rough float32) bodyKind {
	accel := maxMagnitude(m.Acceleration)
	if !hasTravel(m.Travel) && accel < .5*p.landingAccel {
		return engine
	}
	side, threshold := p.compression(m, prev, dt)
	peak := max(side[0], side[1])
	if peak <= 1.18*threshold {
		return engine
	}
	for i, s := range m.Surface {
		if (m.RumbleStrip[i] || max(s, -s) > rough || m.Puddle[i] != 0) && accel < .92*p.landingAccel {
			return engine
		}
	}
	if min(side[0], side[1]) > threshold && peak > 1.25*threshold && accel > .72*p.landingAccel {
		return landingImpact
	}
	if accel >= .45*p.landingAccel {
		return suspensionHit
	}
	return engine
}

func (p *impactPlayback) wall(m, prev Frame, dt time.Duration) bool {
	if prev.SpeedKMH < max(0, p.minSpeed) {
		return false
	}
	drop := max(0, prev.SpeedKMH-m.SpeedKMH)
	minDrop, limit := max(12, p.drop), max(22, p.accel)
	peak := maxMagnitude(m.Acceleration)
	atSpeed := prev.SpeedKMH >= 150 && drop >= max(7.5, minDrop*.6) && peak >= limit*.85
	if drop <= minDrop && peak <= limit && !atSpeed {
		return false
	}
	ax, ay, az := max(m.Acceleration[0], -m.Acceleration[0]), max(m.Acceleration[1], -m.Acceleration[1]), max(m.Acceleration[2], -m.Acceleration[2])
	lateral := ax >= 1.2*limit && ay < 1.25*limit && az < 1.45*limit && drop < 1.75*minDrop
	strong := ay >= 1.25*limit && (drop >= .35*minDrop || peak >= 1.35*limit) || drop >= 1.55*minDrop
	if !atSpeed && (lateral || drop < minDrop && !strong) {
		return false
	}
	if peak >= 1.45*limit && drop <= minDrop && !strong && !atSpeed {
		if side, threshold := p.compression(m, prev, dt); max(side[0], side[1]) > threshold {
			return false
		}
	}
	if drop <= .35*minDrop && peak < 1.45*limit && !strong {
		return false
	}
	braking := m.Brake >= 120 && max(m.Impact[0], -m.Impact[0]) <= p.collisionThreshold && max(ax, az) < 1.2*limit
	if braking && !(drop >= 3.2*minDrop && peak >= 2.1*limit) && !atSpeed {
		return false
	}
	return strong || drop >= 1.1*minDrop || atSpeed
}

func (p *impactPlayback) tick() (out Block) {
	p.ticks--
	gain := min(63, 90*min(1, max(0, float64(p.gain))))
	for i := range out {
		n := p.index
		p.index++
		var wave float64
		switch {
		case n < 28:
			target := -1.
			if n < 11 {
				target = 1
			}
			wave = min(p.previousSample+.58, max(p.previousSample-.58, target))
			p.previousSample = wave
		case n < 96:
			wave = saturate(float64(int(p.bank.Impact[n])-128)/90, .82)
		default:
			t := float64(n-96) / 1000
			env := .74 * math.Exp(-t/.05)
			blend := float32(min(1, max(0, (float64(n-96)/63-.65)/.35)))
			tail := 1 - float64((3-2*blend)*(blend*blend))
			angle := math.Asin(min(.92, max(-.92, saturate(.6, .82)/max(.000001, env))))
			v := min(.8, max(-.8, saturate(env*tail*math.Sin(angle+100*math.Pi*t), .72)))
			wave = saturate(v, .82)
		}
		out[i] = motor(128 + gain*wave)
	}
	return
}

func (p *impactPlayback) recover(left, right *Block, active bool) {
	if !active || p.recovery <= 0 {
		return
	}
	x := 1 - float32(p.recovery)/420
	gain := (3 - 2*x) * (x * x)
	p.recovery = max(0, p.recovery-8)
	for _, block := range []*Block{left, right} {
		for i, v := range block {
			block[i] = motor(float64(128 + gain*float32(int(v)-128)))
		}
	}
}
