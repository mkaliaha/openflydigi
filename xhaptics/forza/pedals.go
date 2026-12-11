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

	shiftEnabled, brakeShift bool
	shift                    []byte
	shiftIndex               int
	shiftLeft, shiftRight    bool
	lastShift                time.Duration
	shifted                  bool

	spinEnabled                                bool
	accelMin, launchAccel, launchSpeed         float32
	launchSlip, spinSlip, launchGain, spinGain float32
	spin                                       *Loop
	spinTarget                                 float32

	revEnabled                   bool
	revRatio, revGain, revHoldMS float32
	revUntil                     time.Duration
	rev                          *Loop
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
		"enable_rev_limiter":      &p.revEnabled,
		"enable_gear_shift":       &p.shiftEnabled,
		"enable_gear_shift_brake": &p.brakeShift,
		"enable_wheelspin_buzz":   &p.spinEnabled,
	} {
		v, ok := settings[key].(bool)
		if !ok {
			return nil, fmt.Errorf("invalid %s", key)
		}
		*dst = v
	}
	for key, dst := range map[string]*float32{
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
	gain, ok := settings["shift_gain_scale"].(float64)
	duration, valid := settings["gear_shift_duration_ms"].(float64)
	if !ok || !valid {
		return nil, fmt.Errorf("invalid shift settings")
	}
	p.shift, err = bank.GearShift(gain, duration)
	if err != nil {
		return nil, err
	}
	p.shiftIndex = len(p.shift)
	return p, nil
}

func (p *Pedals) wheelspin(m Frame) float32 {
	if !p.spinEnabled || float32(m.Accel) < p.accelMin {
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
		return p.launchGain
	}
	if m.SpeedKMH < 5 && rotation >= 30 || m.SpeedKMH >= 5 && slip >= p.spinSlip {
		return p.spinGain
	}
	return 0
}

func (p *Pedals) Update(m Frame, now time.Duration) {
	if m.Race && p.frame.Race && p.frame.Gear != m.Gear && (p.shiftEnabled || p.brakeShift) &&
		(m.Brake > 5 || m.Accel > 5) && (!p.shifted || now-p.lastShift >= 150*time.Millisecond) {
		p.shifted, p.lastShift = true, now
		p.shiftLeft, p.shiftRight = m.Brake > 5, m.Accel > 5
		p.shiftIndex = 0
		if p.shiftLeft && (p.lock.target > 0 || p.lock.release > 0) {
			p.lockPaused = true
		}
		p.rpm.amplitude = 0
	}
	if p.revEnabled && m.Accel > 5 && m.Race {
		if float32(m.RPMRatio) >= p.revRatio {
			p.revUntil = now + time.Duration(p.revHoldMS*float32(time.Millisecond))
		}
		if now < p.revUntil {
			if p.rev == nil {
				p.rev, _ = p.bank.Loop("rev_limiter", p.revGain)
			}
		} else {
			p.rev = nil
		}
	} else {
		p.rev = nil
		p.revUntil = 0
	}
	p.frame = m
	p.updated = true
	p.spinTarget = p.wheelspin(m)
}

func (p *Pedals) updateSpin() {
	if p.spinTarget == 0 {
		if p.spin == nil {
			return
		}
		if p.spin.delay > 0 && p.spin.level <= 1e-6 {
			p.spin = nil
			return
		}
		if p.spin.target > 0 {
			p.spin.target = 0
			p.spin.ramp = 60
			p.spin.releasing = true
		}
		return
	}
	if p.spin == nil {
		p.spin, _ = p.bank.Loop("wheelspin", p.spinTarget)
		return
	}
	p.spin.target = p.spinTarget
	if p.spin.target > p.spin.level {
		p.spin.ramp = 40
		p.spin.releasing = false
	} else if !p.spin.releasing {
		p.spin.ramp = 0
		p.spin.level = p.spin.target
	}
}

func (p *Pedals) Tick() (lt, rt Block) {
	m := p.frame
	shifting := p.shiftIndex < len(p.shift)
	if p.updated {
		if !shifting || !p.shiftLeft {
			// A shift saves the active wheel-lock phase and envelope. They
			// resume only on the next lock request, even after a quiet interval.
			if p.lockPaused && p.lock.strength(m) > 0 {
				p.lockPaused = false
				p.lock.attack, p.lock.release = 25, 0
			}
			if !p.lockPaused {
				p.lock.Update(m)
			}
		}
		if !shifting || !p.shiftRight {
			p.updateSpin()
		}
		p.updated = false
	}
	lt = silence()
	if (!shifting || !p.shiftLeft) && !p.lockPaused {
		lt = p.lock.Tick()
	}
	if !shifting && p.rev != nil {
		p.rpm.Tick(m, true)
		return lt, p.rev.Tick()
	}
	if !shifting && p.spin != nil {
		rt = p.spin.Tick()
		p.rpm.Tick(m, true)
		if p.spin.target == 0 && p.spin.ramp == 0 {
			p.spin = nil
		}
		return
	}
	if !shifting {
		return lt, p.rpm.Tick(m, false)
	}
	effect := silence()
	copy(effect[:], p.shift[p.shiftIndex:])
	if p.shiftLeft {
		lt = effect
	}
	if p.shiftRight {
		rt = effect
	} else {
		rt = silence()
	}
	if p.shiftIndex >= 113 {
		rpm := p.rpm.Tick(m, false)
		for i, v := range rpm {
			rt[i] = byte(min(255, max(0, int(rt[i])+int(v)-128)))
		}
	}
	p.shiftIndex += 8
	return
}
