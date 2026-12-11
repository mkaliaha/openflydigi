// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package forza

import (
	"fmt"
	"time"
)

const shiftCooldown = 150 * time.Millisecond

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

	shiftEnabled, brakeShift             bool
	shiftAudible                         bool
	shift                                []byte
	leftCursor, rightCursor              shiftCursor
	guardSamples                         int
	shiftLeft, shiftRight                bool
	lastMotorShift, lastPacketShift      time.Duration
	shiftUntil                           time.Duration
	packetShiftDuration, motorShiftGuard time.Duration
	shiftPending                         bool
	shiftRequested                       bool

	spinEnabled, slipEnabled, launchEnabled    bool
	accelMin, launchAccel, launchSpeed         float32
	launchSlip, spinSlip, launchGain, spinGain float32
	spin                                       *Loop

	revEnabled, revRequested     bool
	revRatio, revGain, revHoldMS float32
	revUntil                     time.Duration
	rev                          *Loop
}

// A side releases its slot at zero and keeps a completed clip at len(clip)
// while the other side can still own the shift.
type shiftCursor int

func (c shiftCursor) live(clip []byte) bool {
	return c > 0 && int(c) < len(clip)
}

func (c *shiftCursor) tick(clip []byte) Block {
	out := silence()
	n := copy(out[:], clip[*c:])
	*c += shiftCursor(n)
	return out
}

type pedalTargets struct {
	lock, spin float32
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
	p := &Pedals{bank: bank, rpm: r, lock: l, lastPacketShift: -shiftCooldown}
	for key, dst := range map[string]*bool{
		"enable_slip_haptics":        &p.slipEnabled,
		"enable_launch_spin_haptics": &p.launchEnabled,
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
	p.packetShiftDuration = time.Duration(float32(duration)) * time.Millisecond
	p.motorShiftGuard = time.Duration((max(float32(duration), 88) + 33) * float32(time.Millisecond))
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

func (p *Pedals) updateShift(m Frame, now time.Duration) {
	if !m.Race {
		// Returning to the menu resets the packet classifier's debounce.
		// The separate motor guard retains the last accepted gear change.
		p.lastPacketShift, p.shiftRequested = -shiftCooldown, false
		return
	}
	if !(p.shiftEnabled || p.brakeShift) {
		return
	}
	if p.frame.Race && p.frame.Gear != m.Gear {
		pressed := m.Brake > 5 || m.Accel > 5
		p.shiftRequested = pressed && now-p.lastPacketShift >= shiftCooldown
		if p.shiftRequested {
			p.lastPacketShift = now
		}
		// The motor adapter treats a change recorded at time zero as its
		// initial state, even on a second packet with a different gear.
		if pressed && (p.lastMotorShift == 0 || now-p.lastMotorShift >= shiftCooldown) {
			p.lastMotorShift = now
			p.shiftLeft, p.shiftRight = m.Brake > 5, m.Accel > 5
			p.guardSamples = 0
			p.shiftPending = p.shiftAudible
			p.shiftUntil = now + p.motorShiftGuard
			p.rpm.amplitude = 0
		}
	}
	// The packet classifier drops the shift request at its configured
	// duration. The motor guard lasts longer and can outlive that packet.
	p.shiftRequested = p.shiftRequested && now-p.lastPacketShift < p.packetShiftDuration
}

func (p *Pedals) Update(m Frame, now time.Duration) {
	p.updateShift(m, now)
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
	return p.emit || p.frame.Race && p.rpm.enabled || p.rpm.amplitude*127/64 > .5
}

// TickAt uses the adapter's motor clock for the shift guard. It runs one
// output block even if delayed, without replaying missed samples.
func (p *Pedals) TickAt(now time.Duration) (lt, rt Block) {
	p.now = now + Period
	m := p.frame
	guard := now < p.shiftUntil
	// The guard forces the original gear-change decision while the sample
	// plays. After the deadline, either live slot allows the latest pedal
	// requests to keep, release or restart each side independently.
	live := p.leftCursor.live(p.shift) || p.rightCursor.live(p.shift)
	reserved := guard && m.Race && (p.shiftPending || live)
	retained := !guard && m.Race && live && p.shiftRequested
	shiftLT := p.shiftLeft && (reserved || retained && p.brakeShift && m.Brake > 5 && p.targets.lock == 0)
	shiftRT := p.shiftRight && (reserved || retained && p.shiftEnabled && m.Accel > 5 && p.targets.spin == 0)
	shifting := shiftLT || shiftRT
	reselect := p.leftCursor != 0 && !shiftLT || p.rightCursor != 0 && !shiftRT || p.guardSamples > 0 && !guard
	interruptedRT := p.rightCursor.live(p.shift) && !shiftRT
	if p.shiftPending {
		// The previous slots take part in selection until this motor tick.
		// A newly selected shift then starts at the beginning of its clip.
		p.leftCursor, p.rightCursor = 0, 0
		p.shiftPending = false
	}
	if p.updated || reselect {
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
			}
		}
		p.pending = p.pending[:0]
		if shiftLT && (p.lock.target > 0 || p.lock.release > 0) {
			p.lockPaused = true
		}
		if !reserved && !shiftLT {
			// A shift saves the active wheel-lock phase and envelope. They
			// resume only on the next lock request, even after a quiet interval.
			if p.lockPaused && p.targets.lock > 0 {
				p.lockPaused = false
				p.lock.attack, p.lock.release = 25, 0
			}
			if !p.lockPaused {
				p.lock.setTarget(p.targets.lock)
			}
		} else if !shiftLT && !p.lockPaused {
			p.lock.Update(Frame{})
		}
		if interruptedRT && p.spin != nil {
			// A direct return from an unfinished shift restores wheelspin
			// with eight samples of delay. Other requests drop the saved loop.
			if p.targets.spin > 0 {
				p.spin.delay = max(8, p.spin.delay)
				p.spin.target = p.targets.spin
			} else {
				p.spin = nil
			}
		} else if !reserved && !shiftRT {
			p.updateSpin(p.targets.spin)
		} else {
			if p.spin != nil {
				p.updateSpin(p.targets.spin)
				if p.spin != nil && shiftRT && p.rightCursor == 0 {
					// The shift saves the cursor after applying the latest
					// drive-wheel request. Its envelope restarts from zero.
					p.spin.delay, p.spin.level = 0, 0
					p.spin.attack, p.spin.release = 60, 0
				}
			}
			if !shiftRT {
				p.updateSpin(0)
			}
		}
		p.updated = false
	}
	lt, rt = silence(), silence()
	p.emit = shifting
	if !shiftLT && !p.lockPaused {
		p.emit = p.emit || p.lock.target > 0 || p.lock.release > 0
		lt = p.lock.Tick()
	}

	rightLoop := false
	if !shiftRT {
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
	if !guard || p.guardSamples >= 113 {
		// During a brake-only shift RPM continues under a secondary RT
		// effect. An ordinary loop suppresses its amplitude target.
		brakeShiftOnly := p.shiftLeft && !p.shiftRight
		suppress := (rightLoop || shiftLT && !shiftRT) && !(guard && brakeShiftOnly)
		rpm = p.rpm.Tick(m, suppress)
	}
	if !rightLoop {
		rt = rpm
	}
	if shiftLT {
		lt = p.leftCursor.tick(p.shift)
	} else {
		p.leftCursor = 0
	}
	if shiftRT {
		effect := p.rightCursor.tick(p.shift)
		if guard {
			for i, v := range effect {
				rt[i] = byte(min(255, max(0, int(v)+int(rpm[i])-128)))
			}
		} else if effect != silence() {
			rt = effect
		}
	} else {
		p.rightCursor = 0
	}
	if guard {
		p.guardSamples += 8
	} else {
		p.guardSamples = 0
	}
	return
}
