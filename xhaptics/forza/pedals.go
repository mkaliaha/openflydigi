// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package forza

import (
	"fmt"
	"time"
)

// Pedals tracks the racing trigger effects independently of the grip mixer.
// Call Update for every accepted game packet and Tick at the motor rate.
type Pedals struct {
	bank       *Samples
	rpm        *RPM
	lock       *WheelLock
	lockPaused bool
	frame      Frame
	updated    bool
	pending    []pedalTargets
	now        time.Duration
	emit       bool
	targets    pedalTargets

	shiftEnabled, brakeShift bool
	shiftAudible             bool
	shift                    []byte
	shiftIndex               int
	shiftLeft, shiftRight    bool
	lastShift                time.Duration
	shiftUntil, shiftGuard   time.Duration
	shiftCancelled           bool

	spinEnabled, slipEnabled, launchEnabled    bool
	accelMin, launchAccel, launchSpeed         float32
	launchSlip, spinSlip, launchGain, spinGain float32
	spin                                       *Loop
	absEnabled                                 bool
	absBrake, absGain                          float32
	abs                                        *Loop

	revEnabled, revRequested     bool
	revRatio, revGain, revHoldMS float32
	revUntil                     time.Duration
	rev                          *Loop
}

type pedalTargets struct {
	lock, spin float32
	abs        bool
}

func NewPedals(settings map[string]any, bank *Samples) (*Pedals, error) {
	if bank == nil {
		return nil, fmt.Errorf("missing racing samples")
	}
	r, err := NewRPM(settings)
	if err != nil {
		return nil, err
	}
	l, err := NewWheelLock(settings)
	if err != nil {
		return nil, err
	}
	p := &Pedals{bank: bank, rpm: r, lock: l}
	for key, dst := range map[string]*bool{
		"enable_slip_haptics":        &p.slipEnabled,
		"enable_launch_spin_haptics": &p.launchEnabled,
		"enable_abs":                 &p.absEnabled,
		"enable_rev_limiter":         &p.revEnabled,
		"enable_gear_shift":          &p.shiftEnabled,
		"enable_gear_shift_brake":    &p.brakeShift,
		"enable_wheelspin_buzz":      &p.spinEnabled,
	} {
		v, ok := settings[key].(bool)
		if !ok {
			return nil, fmt.Errorf("invalid %s", key)
		}
		*dst = v
	}
	for key, dst := range map[string]*float32{
		"abs_brake_threshold":                 &p.absBrake,
		"abs_gain_scale":                      &p.absGain,
		"redline_ratio":                       &p.revRatio,
		"redline_gain_scale":                  &p.revGain,
		"rev_limit_hold_ms":                   &p.revHoldMS,
		"accel_deadzone":                      &p.accelMin,
		"launch_spin_accel_threshold":         &p.launchAccel,
		"launch_spin_speed_kmh":               &p.launchSpeed,
		"launch_spin_combined_slip_threshold": &p.launchSlip,
		"wheelspin_combined_slip_threshold":   &p.spinSlip,
		"launch_spin_gain_scale":              &p.launchGain,
		"slip_gain_scale":                     &p.spinGain,
	} {
		v, ok := settings[key].(float64)
		if !ok || !finite(float64(float32(v))) {
			return nil, fmt.Errorf("invalid %s", key)
		}
		*dst = float32(v)
	}
	p.absGain = min(2, max(0, p.absGain))
	p.revGain = min(2, max(0, p.revGain))
	p.revRatio = min(1, max(0, p.revRatio))
	p.revHoldMS = max(0, p.revHoldMS)
	gain, ok := settings["shift_gain_scale"].(float64)
	duration, valid := settings["gear_shift_duration_ms"].(float64)
	if !ok || !valid {
		return nil, fmt.Errorf("invalid shift settings")
	}
	p.shiftAudible = gain > 0
	p.shift, err = bank.GearShift(gain, duration)
	if err != nil {
		return nil, err
	}
	p.shiftIndex = len(p.shift)
	p.shiftGuard = time.Duration((max(float32(duration), 88) + 33) * float32(time.Millisecond))
	return p, nil
}

func (p *Pedals) wheelspin(m Frame) float32 {
	if !m.Race || !p.spinEnabled || !p.slipEnabled || float32(m.Accel) < p.accelMin {
		return 0
	}
	var slip, rotation float32
	for i, v := range m.CombinedSlip {
		if m.Drive == 0 && i >= 2 || m.Drive == 1 && i < 2 {
			continue
		}
		surface := max(m.Surface[i], -m.Surface[i])
		if m.Puddle[i] != 0 || surface > .1 && !m.RumbleStrip[i] && (surface < .22 || surface > .28) {
			return 0
		}
		slip = max(slip, v, -v)
		rotation = max(rotation, m.Rotation[i], -m.Rotation[i])
	}
	if m.SpeedKMH <= p.launchSpeed && float32(m.Accel) >= p.launchAccel && (slip >= p.launchSlip || m.SpeedKMH < 10 && rotation >= 30) {
		if p.launchEnabled {
			return min(2, max(0, p.launchGain))
		}
		return 0
	}
	if m.SpeedKMH < 5 && rotation >= 30 || m.SpeedKMH >= 5 && slip >= p.spinSlip {
		return min(2, max(0, p.spinGain))
	}
	return 0
}

func (p *Pedals) Update(m Frame, now time.Duration) {
	if m.Race && p.frame.Race && p.frame.Gear != m.Gear && (p.shiftEnabled || p.brakeShift) &&
		(m.Brake > 5 || m.Accel > 5) && (p.lastShift == 0 || now-p.lastShift >= 150*time.Millisecond) {
		p.lastShift = now
		p.shiftLeft, p.shiftRight = m.Brake > 5, m.Accel > 5
		p.shiftIndex, p.shiftCancelled = 0, false
		p.shiftUntil = now + p.shiftGuard
		if p.shiftAudible && p.shiftLeft && (p.lock.target > 0 || p.lock.release > 0) {
			p.lockPaused = true
		}
		p.rpm.amplitude, p.rpm.quietTicks = 0, 0
	}
	if m.Race {
		p.rpm.targetFrequency = 40 + 40*m.RPMRatio
	}
	if p.revEnabled && m.Accel > 5 && m.Race {
		atLimit := float32(m.RPMRatio) >= p.revRatio
		if atLimit {
			p.revUntil = max(p.revUntil, now+time.Duration(p.revHoldMS*float32(time.Millisecond)))
		}
		p.revRequested = atLimit || now < p.revUntil
	} else {
		p.revUntil = 0
		p.revRequested = false
	}
	if !p.revRequested {
		p.rev = nil
	}
	if p.updated {
		p.pending = append(p.pending, p.targets)
	}
	p.frame = m
	if now > p.now {
		p.now = now
	}
	p.updated = true
	p.targets = pedalTargets{lock: p.lock.strength(m), spin: p.wheelspin(m)}
	if p.targets.lock == 0 && p.absEnabled && m.Race && float32(m.Brake) >= max(1, p.absBrake) && m.SpeedKMH >= p.lock.minimum {
		for i, ratio := range m.SlipRatio {
			combined := m.CombinedSlip[i]
			if max(ratio, -ratio) >= p.lock.slip || max(combined, -combined) >= p.lock.combined {
				p.targets.abs = p.absGain > 0
				break
			}
		}
	}
	if p.lock.gain == 0 {
		p.targets.lock = 0
	}
}

func (p *Pedals) updateSpin(target float32) {
	if target == 0 {
		if p.spin == nil {
			return
		}
		if p.spin.delay > 0 && p.spin.level <= 1e-6 {
			p.spin = nil
			return
		}
		if p.spin.target > 0 {
			p.spin.target = 0
			p.spin.attack, p.spin.release = 0, 60
		}
		return
	}
	if p.spin == nil {
		p.spin, _ = p.bank.Loop("wheelspin", target)
		return
	}
	p.spin.target = target
	if p.spin.target > p.spin.level {
		p.spin.attack = max(40, p.spin.attack)
		p.spin.release = 0
	}
}

func (p *Pedals) Tick() (lt, rt Block) {
	return p.TickAt(p.now)
}

func (p *Pedals) active() bool {
	return p.emit || p.frame.Race && p.rpm.enabled || p.rpm.amplitude*127/64 > .5 || p.rpm.quietTicks > 0
}

// TickAt uses the adapter's motor clock for the shift guard. It runs one
// output block even if delayed, without replaying missed samples.
func (p *Pedals) TickAt(now time.Duration) (lt, rt Block) {
	p.now = now + Period
	m := p.frame
	guard := now < p.shiftUntil
	if !m.Race {
		p.shiftCancelled = true
	}
	shifting := guard && p.shiftAudible && !p.shiftCancelled && p.shiftIndex < len(p.shift)
	if p.updated {
		// In between motor ticks, intermediate packets may update or
		// release an existing loop. Only the final decision starts a loop.
		if !guard {
			for _, target := range p.pending {
				if !p.lockPaused && (p.lock.target > 0 || p.lock.release > 0) {
					p.lock.setTarget(target.lock)
				}
				if p.spin != nil {
					p.updateSpin(target.spin)
				}
				if !target.abs {
					p.abs = nil
				}
			}
		}
		p.pending = p.pending[:0]
		if !p.targets.abs {
			p.abs = nil
		}
		if !shifting {
			// A shift saves the active wheel-lock phase and envelope. They
			// resume only on the next lock request, even after a quiet interval.
			if p.lockPaused && p.targets.lock > 0 {
				p.lockPaused = false
				p.lock.attack, p.lock.release = 25, 0
			}
			if !p.lockPaused {
				p.lock.setTarget(p.targets.lock)
			}
			p.updateSpin(p.targets.spin)
		} else {
			// Both pedal selectors are reserved for the shift. On a side
			// without the shift waveform, an existing loop fades out.
			if !p.shiftLeft && !p.lockPaused {
				p.lock.Update(Frame{})
			}
			if p.spin != nil {
				p.updateSpin(p.targets.spin)
				if p.spin != nil && p.shiftRight && p.shiftIndex == 0 {
					// The shift saves the cursor after applying the latest
					// drive-wheel request. Its envelope restarts from zero.
					p.spin.delay, p.spin.level = 0, 0
					p.spin.attack, p.spin.release = 60, 0
				}
			}
			if !p.shiftRight {
				p.updateSpin(0)
			}
		}
		p.updated = false
	}
	lt, rt = silence(), silence()
	p.emit = shifting
	if !(shifting && p.shiftLeft) {
		if !shifting && p.targets.abs {
			if p.abs == nil {
				p.abs, _ = p.bank.Loop("abs", p.absGain)
				if !p.lockPaused {
					p.lock.clear()
				}
			}
			lt = p.abs.Tick()
			p.emit = true
		} else {
			p.abs = nil
			if !p.lockPaused {
				p.emit = p.emit || p.lock.target > 0 || p.lock.release > 0
				lt = p.lock.Tick()
			}
		}
	}

	rightLoop := false
	if !(shifting && p.shiftRight) {
		switch {
		case p.spin != nil:
			if p.spin.target == 0 && p.spin.level <= 1e-6 {
				p.spin.attack = 0
			}
			rt = p.spin.Tick()
			if p.spin.target == 0 && p.spin.release == 0 && p.spin.attack == 0 && p.spin.level <= 1e-6 {
				p.spin = nil
			}
			rightLoop = true
		case p.revRequested && p.revGain > 0:
			if p.rev == nil {
				p.rev, _ = p.bank.Loop("rev_limiter", p.revGain)
			}
			rt = p.rev.Tick()
			rightLoop = true
		}
	}
	p.emit = p.emit || rightLoop
	rpm := silence()
	if !guard || p.shiftIndex >= 113 {
		// During a brake-only shift RPM continues under a secondary RT
		// effect. An ordinary loop suppresses its amplitude target.
		rpm = p.rpm.Tick(m, rightLoop && !(guard && p.shiftLeft && !p.shiftRight))
	}
	if !rightLoop {
		rt = rpm
	}
	if shifting {
		effect := silence()
		copy(effect[:], p.shift[p.shiftIndex:])
		if p.shiftLeft {
			lt = effect
		}
		if p.shiftRight {
			for i, v := range effect {
				rt[i] = byte(min(255, max(0, int(v)+int(rpm[i])-128)))
			}
		}
	}
	if guard {
		if p.shiftIndex < len(p.shift) && p.shiftIndex+8 >= len(p.shift) && len(p.shift) <= 113 {
			p.rpm.quietTicks = 18
		}
		p.shiftIndex += 8
	}
	return
}
