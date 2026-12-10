// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package xhaptics

import (
	"fmt"
	"math"
)

// TriggerProfile selects the mono HPSS mapper independently of the grip preset.
type TriggerProfile struct {
	HPSS   HPSSConfig
	Mapper MapperConfig
}

// TriggerMix uses linear gains and weights, as supplied by the game profile.
type TriggerMix struct {
	AudioGain, FusionGain   float32
	LeftWeight, RightWeight float32
	HandoverMs              float32
}

// TriggerMotorBlock carries one waveform shared by LT and RT before pressure routing.
type TriggerMotorBlock struct {
	SourceSeq uint64
	Valid     bool
	Count     int
	Samples   [(HopSize + audioFramesPerMotorFrame - 1) / audioFramesPerMotorFrame]float32
}

// FusionTrigger consumes normalized audio and its selected stereo Fusion output.
// Both pairs can share the same Fusion processor.
type FusionTrigger struct {
	audio    *hpssChannel
	mix      TriggerMix
	handover *FusionHandover
	clock    triggerClock
	power    float32
}

func NewFusionTrigger(profile TriggerProfile, mix TriggerMix) (*FusionTrigger, error) {
	return NewTriggerMix(&profile, mix)
}

// NewTriggerMix accepts a nil audio preset for a Fusion-only trigger.
func NewTriggerMix(profile *TriggerProfile, mix TriggerMix) (*FusionTrigger, error) {
	for _, v := range []float32{mix.AudioGain, mix.FusionGain, mix.LeftWeight, mix.RightWeight} {
		if !(v >= 0 && v <= math.MaxFloat32) {
			return nil, fmt.Errorf("invalid trigger gain or weight")
		}
	}
	h, err := NewFusionHandover(mix.HandoverMs, 0)
	if err != nil {
		return nil, err
	}
	if profile == nil {
		return &FusionTrigger{mix: mix, handover: h}, nil
	}
	ch, err := newHPSSChannel(profile.HPSS, profile.Mapper)
	if err != nil {
		return nil, err
	}
	return &FusionTrigger{audio: &ch, mix: mix, handover: h}, nil
}

func (t *FusionTrigger) Reset() {
	if t.audio != nil {
		t.audio.reset()
	}
	t.resetMotor()
}

func (t *FusionTrigger) resetMotor() {
	t.handover.Reset()
	t.clock = triggerClock{}
	t.power = 0
}

// Unlike the grips, the trigger keeps the first signed peak of each group,
// including an unfinished group carried across an audio hop.
type triggerClock struct {
	carry int
	peak  float32
}

func (c *triggerClock) reduce(carrier *Hop) (out TriggerMotorBlock) {
	const boost float32 = 1.9952624 // native powf(10, 0.3), +6 dB before reduction
	for _, v := range carrier {
		x := float32(v) * boost
		if math.Abs(float64(x)) > math.Abs(float64(c.peak)) {
			c.peak = x
		}
		c.carry++
		if c.carry == audioFramesPerMotorFrame {
			out.Samples[out.Count] = c.peak
			out.Count++
			c.carry, c.peak = 0, 0
		}
	}
	return out
}

func (t *FusionTrigger) processAudio(seq uint64, input *[2]Hop, gain float32) TriggerMotorBlock {
	var mono, carrier, unused Hop
	for i := range mono {
		mono[i] = float64((float32(input[0][i]) + float32(input[1][i])) * 0.5)
	}
	continuous := t.audio.process(seq, &mono, &carrier, &unused)
	if !continuous {
		t.resetMotor()
	}
	// A peak carried from the previous hop already has that hop's gain.
	if gain != 1 {
		for i, v := range carrier {
			carrier[i] = float64(float32(v) * gain)
		}
	}
	audio := t.clock.reduce(&carrier)
	audio.Valid = continuous
	if continuous {
		audio.SourceSeq = seq - 1
	}
	return audio
}

// ProcessMotor returns the mixed and shaped ticks for MotorRouter.Route.
// Pass both results of Fusion.ProcessMotor for this hop. Reset both processors
// together when changing sources.
func (t *FusionTrigger) ProcessMotor(seq uint64, input *[2]Hop, fusion GripMotorBlock, active bool) TriggerMotorBlock {
	return t.processMotor(seq, input, fusion, active, 1)
}

func (t *FusionTrigger) processMotor(seq uint64, input *[2]Hop, fusion GripMotorBlock, active bool, gain float32) TriggerMotorBlock {
	var audio TriggerMotorBlock
	if t.audio != nil {
		audio = t.processAudio(seq, input, gain)
	}
	t.handover.applyTrigger(audio.Samples[:audio.Count], active)
	out := t.mixSources(audio, fusion)
	for i := range out.Count {
		out.Samples[i] = shapeTrigger(out.Samples[i], &t.power)
	}
	return out
}

func (t *FusionTrigger) mixSources(audio TriggerMotorBlock, fusion GripMotorBlock) TriggerMotorBlock {
	out := TriggerMotorBlock{SourceSeq: audio.SourceSeq, Count: max(audio.Count, fusion.Count)}
	if fusion.Count > 0 {
		out.SourceSeq = fusion.SourceSeq
	}
	out.Valid = out.Count > 0
	for i := range out.Count {
		var f GripMotorFrame
		if i < fusion.Count {
			f = fusion.Samples[i]
		}
		x := (f.Left*t.mix.LeftWeight + f.Right*t.mix.RightWeight) * t.mix.FusionGain
		if i < audio.Count {
			x += audio.Samples[i] * t.mix.AudioGain
		}
		out.Samples[i] = x
	}
	return out
}

// The default native Composer applies RMS control before a symmetric tanh knee.
func shapeTrigger(x float32, power *float32) float32 {
	x = limitRMS(x, power)
	const knee, ceiling float32 = 0.5, 0.8
	mag := float32(math.Abs(float64(x)))
	if mag <= knee {
		return x
	}
	y := knee + (ceiling-knee)*float32(math.Tanh(float64((mag-knee)/(ceiling-knee))))
	return float32(math.Copysign(float64(min(y, ceiling)), float64(x)))
}
