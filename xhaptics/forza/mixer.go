// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package forza

import (
	"maps"
	"time"
)

// ModeChange accompanies a tick when the adapter must reconfigure the motors.
type ModeChange uint8

const (
	KeepMode ModeChange = iota
	Realtime
	NativeWater
)

// MotorTick preserves the order of the mode change and optional waveform.
type MotorTick struct {
	Mode    ModeChange
	Send    bool
	Payload [25]byte
}

// Mixer holds the state of one Horizon adapter. Input runs at the game's
// receipt times and the independent output clock advances in 8 ms blocks.
type Mixer struct {
	settings                           map[string]any
	bank                               *Samples
	lastInput                          time.Duration
	pedals                             *Pedals
	grips                              *Grips
	seen, wet, nativeWater, configured bool
	wetChanged, nextTick               time.Duration
}

func NewMixer(settings map[string]any, bank *Samples) (*Mixer, error) {
	// Reset uses the same validated scalar settings after an input timeout.
	settings = maps.Clone(settings)
	p, err := NewPedals(settings, bank)
	if err != nil {
		return nil, err
	}
	g, err := NewGrips(settings, bank)
	if err != nil {
		return nil, err
	}
	return &Mixer{settings: settings, bank: bank, pedals: p, grips: g}, nil
}

func (m *Mixer) Update(f Frame, now time.Duration) {
	m.lastInput = now
	if !m.seen {
		m.seen = true
		m.nextTick = now
	}
	// The passthrough detector in 1fc560 tests all four depths against
	// zero, independently of the threshold used for the splash effect.
	wet := f.Puddle != [4]float32{}
	if m.wet != wet {
		m.wet, m.wetChanged = wet, now
	}
	m.pedals.Update(f, now)
	m.grips.Update(f, now)
}

func (m *Mixer) Step(now time.Duration, linearGrips bool) MotorTick {
	result, _, _ := m.renderAt(now, linearGrips)
	return result
}

// Tick uses the nominal clock for offline callers with no separate tick times.
func (m *Mixer) Tick() (payload [25]byte, send bool) {
	payload, _, _, send = m.render()
	return
}

func (m *Mixer) render() (payload [25]byte, lt, rt Block, send bool) {
	tick, lt, rt := m.renderAt(m.nextTick, true)
	return tick.Payload, lt, rt, tick.Send
}

func (m *Mixer) renderAt(now time.Duration, linearGrips bool) (tick MotorTick, lt, rt Block) {
	m.nextTick = now + Period
	if !m.seen {
		return
	}
	// Timeout resets the adapter once. The receiver retains the game's last
	// sequence number, and the controller receives no command on this tick.
	if now-m.lastInput > inputTimeout {
		reset, _ := NewMixer(m.settings, m.bank)
		*m = *reset
		return
	}
	// 1fa2b0 advances the pedals under native water passthrough. The
	// first tick after the dry hold resets grip playback and returns
	// before advancing either renderer; the following tick can re-arm.
	if m.wet && !m.nativeWater && now-m.wetChanged >= 80*time.Millisecond {
		m.nativeWater = true
		m.configured = false
		m.grips.ResetOutput()
	}
	if !m.wet && m.nativeWater && now-m.wetChanged >= 250*time.Millisecond {
		m.nativeWater = false
		m.configured = false
		m.grips.ResetOutput()
		return
	}
	lt, rt = m.pedals.TickAt(now)
	if m.nativeWater {
		if !m.configured {
			tick.Mode = NativeWater
			m.configured = true
		}
		return
	}
	left, right := m.grips.Tick()
	gripsEnabled := linearGrips && m.grips.active()
	tick.Payload = Output(lt, rt, left, right, gripsEnabled)
	tick.Send = gripsEnabled || m.pedals.active()
	if tick.Send && !m.configured {
		tick.Mode = Realtime
		m.configured = true
	}
	return
}
