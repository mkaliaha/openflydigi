// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package forza

import (
	"fmt"
	"math"
)

// EngineBed produces the continuous combustion or electric motor waveform.
type EngineBed struct {
	duck                          float64
	duckSamples                   int
	curve                         curve
	gain                          float64
	enabled, mutedByImpact        bool
	last                          Frame
	electricMillis                int
	electricMix, electricLevel    float64
	electricPhase                 float64
	initialized                   bool
	ratio, frequency, amplitude   float64
	phase, half, upper, mod       float64
	idle, wobble, flutter, firing float64
}

func NewEngineBed(settings map[string]any) (*EngineBed, error) {
	rpm, err := NewRPM(settings)
	if err != nil {
		return nil, err
	}
	// Both combustion and electric drive read the master gain in v53.
	gain, ok := settings["grip_master_gain"].(float64)
	if !ok || !finite(float64(float32(gain))) {
		return nil, fmt.Errorf("invalid grip master gain")
	}
	immersive, immersiveOK := settings["enable_grip_immersive_beta"].(bool)
	bed, bedOK := settings["enable_grip_engine_bed"].(bool)
	if !immersiveOK || !bedOK {
		return nil, fmt.Errorf("invalid grip engine bed settings")
	}
	return &EngineBed{
		curve: rpm.engine, enabled: immersive && bed, gain: min(2, max(0, float64(float32(gain)))),
		duck: 1, frequency: 48, flutter: 1.7, firing: .9,
	}, nil
}

func ease(x float64) float64 {
	x = min(1, max(0, x))
	return x * x * (3 - 2*x)
}

type harmonics struct {
	sub, second, upper, pulse, drive float64
}

// Idle has its own pitch modulation, firing rate and pulse envelope.
type idleTone struct {
	frequency, amplitude, wobble, flutter, firing float64
	fundamental, pulse, upper, sub                float64
	phaseA, phaseB, base, gainA, gainB, beat      float64
}

func (b *EngineBed) idleSample(t idleTone) float64 {
	a, c := math.Sin(b.wobble), math.Sin(b.flutter)
	phase := b.phase + t.phaseA*a + t.phaseB*c
	v := t.fundamental*math.Sin(phase) + t.pulse*math.Sin(b.firing+1.05) + t.upper*math.Sin(b.half+.35) + t.sub*math.Sin(b.upper+2)
	env := t.base + t.gainA*(.5+.5*a) + t.gainB*(.5+.5*c) + t.beat*(.5+.5*math.Sin(b.wobble-b.flutter+.6))
	return .88 * math.Tanh(v/.88) * env
}

func (b *EngineBed) sample(h harmonics, t idleTone) float64 {
	x := ease((b.ratio - .42) / .53)
	a := (.45 - .01*x)
	blend := ease((.9 - b.idle) / .9)
	weight := func(v float64) float64 { return float64(1 + (float32(v)-1)*float32(blend)) }
	sub := (.38 - .14*x) * weight(h.sub)
	second := (.12 + .1*x) * weight(h.second)
	upper := (.05 + .05*x) * weight(h.upper)
	v := a*math.Sin(b.phase+(.09-.055*x)*math.Sin(b.mod+.8)) +
		sub*math.Sin(b.half+.35) + second*math.Sin(2*b.phase+.18*b.mod+.65) + upper*math.Sin(b.upper+.8)
	v = .82 * math.Tanh(v/(a+sub+second+upper)/.82)
	env := .68 + .1*x + (.34-.24*x)*h.pulse*math.Pow(.5+.5*math.Sin(b.mod+.3), 1.45) +
		(.05-.025*x)*(.5+.5*math.Sin(2*b.mod+1.1))
	v *= env * (1 + .07*x)
	if b.idle > 0 {
		v += (b.idleSample(t) - v) * b.idle
	}
	if b.idle >= .5 || b.electricMix >= .5 {
		return v
	}
	return v + (math.Tanh(1.65*v)/math.Tanh(1.65)-v)*(.44+.18*b.ratio)*(1+(h.drive-1)*blend)
}

type bedRenderMode uint8

const (
	bedEnvelopeOnly bedRenderMode = iota
	bedNormal
	bedShiftTail
)

func (b *EngineBed) Tick(m Frame) Block { return b.advance(m, bedNormal) }

func (b *EngineBed) active() bool { return b.amplitude*127/64*b.duck > .5 }

// Only the combustion driving bed participates in the grip transition fade.
func (b *EngineBed) canFade() bool {
	return b.active() && b.electricMix < .5 && b.idle < .5
}

// Menu packets clear the race flag but preserve the last vehicle and RPM.
// On fresh data the engine can snap the RPM immediately while the bed is quiet.
func (b *EngineBed) update(m Frame) {
	if m.Race {
		b.last = m
		if !b.initialized || b.amplitude*127/64 <= .5 {
			b.ratio, b.initialized = m.RPMRatio, true
		}
	}
}

func (b *EngineBed) advance(m Frame, mode bedRenderMode) (out Block) {
	enabled := b.enabled && m.Race && !b.mutedByImpact
	if !m.Race {
		m = b.last
	}
	if !b.initialized {
		b.ratio = m.RPMRatio
		b.initialized = true
	}
	b.ratio = min(b.ratio+.064, max(b.ratio-.0132, m.RPMRatio))
	x := b.ratio
	freq := 48 + 12*min(1, max(0, (x-.35)/.65))
	scale := 1.
	h := harmonics{.7, .45, .4, 1, .45}
	tone := idleTone{35, 44, 3.7, 5.1, 26, .64, .24, .08, .04, .1, .06, .68, .1, .07, .03}
	switch {
	case m.Cylinders >= 1 && m.Cylinders <= 4:
		tone = idleTone{34, 0, 5.4, 7.2, 22, .66, .1, .08, .16, .025, .015, .78, .04, .025, .015}
		scale = .7 * (.58 + .42*ease((x-.45)/.15))
		h = harmonics{.5, 1.3, 1.15, .7, 1}
	case m.Cylinders >= 5 && m.Cylinders <= 7:
		tone = idleTone{40, 0, 4.8, 6.4, 30, .7, .17, .07, .06, .04, .025, .76, .06, .04, .02}
		scale = .86 * (1 - .18*ease((x-.65)*4))
		freq++
		h = harmonics{.72, 1.08, .95, .78, 1}
	case m.Cylinders >= 12 && m.Cylinders <= 15:
		tone = idleTone{44, 42, 4.6, 6.2, 35, .68, .16, .08, .08, .05, .03, .74, .06, .04, .02}
	}
	target := min(63*min(1, scale), min(108.813, b.curve.at(x)*106.394/100*b.gain)*scale)
	idleTarget, smoothing := 0., .1
	if enabled && m.Cylinders > 0 && x <= .24 && m.SpeedKMH <= 3 && m.Accel <= 20 {
		freq = tone.frequency
		target = tone.amplitude * 1.1
		if tone.amplitude > 0 {
			idleTarget, smoothing = 1, .28
		}
	}
	target, freq = b.blendElectric(m, target, freq)
	if !enabled {
		target = 0
	}
	b.idle += (idleTarget - b.idle) * (1 - math.Exp(-.008/smoothing))
	b.frequency += (freq - b.frequency) * (1 - math.Exp(-8./60))
	b.amplitude += (target*64/127 - b.amplitude) * (1 - math.Exp(-8./120))
	targetPower := 1.0
	if b.duckSamples > 0 {
		targetPower = .68
		b.duckSamples -= 8
	}
	b.duck += (targetPower - b.duck) * (1 - math.Exp(-8./60))
	amp := b.amplitude * 127 / 64 * b.duck
	// The shift tail renders a full block even below the audible threshold.
	if mode == bedEnvelopeOnly || mode == bedNormal && amp <= .5 {
		return silence()
	}
	const tau = 2 * math.Pi
	wobble := tone.wobble + .25*math.Sin(b.mod*.37+.9)
	flutter := tone.flutter + .3*math.Sin(b.mod*.29+1.4)
	for i := range out {
		sample := b.sample(h, tone)
		sample += (math.Sin(b.electricPhase) - sample) * b.electricMix
		out[i] = motor(128 + amp*sample)
		b.phase = math.Mod(b.phase+b.frequency*tau/1000, tau)
		b.half = math.Mod(b.half+b.frequency*.5*tau/1000, tau)
		b.upper = math.Mod(b.upper+b.frequency*1.37*tau/1000, tau)
		b.wobble = math.Mod(b.wobble+wobble*tau/1000, tau)
		b.flutter = math.Mod(b.flutter+flutter*tau/1000, tau)
		b.firing = math.Mod(b.firing+tone.firing*tau/1000, tau)
		b.mod = math.Mod(b.mod+(2.3+1.9*x)*tau/1000, tau)
		b.electricPhase = math.Mod(b.electricPhase+375*tau/1000, tau)
	}
	return
}

// The v53 engine requires a positive car ordinal before identifying a
// zero-cylinder vehicle. It silences the combustion bed while qualifying the
// car, then crossfades into a fixed 375 Hz motor. On release the last electric
// amplitude is held while the mix decays back to the combustion bed.
func (b *EngineBed) blendElectric(m Frame, target, freq float64) (float64, float64) {
	want, smoothing := 0., .12
	electric := m.Cylinders == 0 && m.Ordinal > 0 && m.MaxRPM >= 1000
	if electric {
		b.electricMillis = min(250, b.electricMillis+8)
		if b.electricMillis == 250 {
			want, smoothing = 1, .18
		}
		b.electricLevel = 0
		if b.ratio > .03 {
			curveGain := .55 + .45*b.curve.at(b.ratio)/100
			b.electricLevel = min(37.12, max(0, 37.12*curveGain*(.25+.75*ease(b.ratio))*b.gain))
		}
	} else {
		b.electricMillis = 0
	}
	b.electricMix += (want - b.electricMix) * (1 - math.Exp(-.008/smoothing))
	if electric && b.electricMix == 0 {
		target = 0
	}
	return min(63, target+(b.electricLevel-target)*b.electricMix), freq + (375-freq)*b.electricMix
}
