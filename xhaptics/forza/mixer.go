// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package forza

import "time"

// Mixer renders one continuous driving session for a linear-grip controller.
type Mixer struct {
	pedals *Pedals
	grips  *Grips
}

func NewMixer(settings map[string]any, bank *Samples) (*Mixer, error) {
	p, err := NewPedals(settings, bank)
	if err != nil {
		return nil, err
	}
	g, err := NewGrips(settings)
	if err != nil {
		return nil, err
	}
	return &Mixer{pedals: p, grips: g}, nil
}

func (m *Mixer) Update(f Frame, now time.Duration) {
	m.pedals.Update(f, now)
	m.grips.Update(f, now)
}

// Tick advances both engines even on quiet ticks. An inactive engine can
// omit a report. A waveform crossing zero still needs its neutral samples.
func (m *Mixer) Tick() (payload [25]byte, send bool) {
	payload, _, _, send = m.render()
	return
}

func (m *Mixer) render() (payload [25]byte, lt, rt Block, send bool) {
	lt, rt = m.pedals.Tick()
	left, right := m.grips.Tick()
	payload = Output(lt, rt, left, right, true)
	send = m.grips.active() || payload[0]&4 != 0
	return
}
