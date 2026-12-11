// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package xhaptics

import (
	"fmt"
	"math"
)

// FusionConfig matches one fusion_dsp preset. Game-specific mix gains and
// handover durations belong to the motor stage, outside the synthesizer.
type FusionConfig struct {
	Enabled bool

	OutputGainLeft, OutputGainRight, SupplementGain, MismatchRatio float32
	WindowDelayMs                                                  float32

	Window struct {
		AttackLeftMs, ReleaseLeftMs, AttackRightMs, ReleaseRightMs float32
	}
	Target   struct{ Left, Right struct{ Gamma float32 } }
	Carriers struct {
		Left  struct{ LowHz, MidHz float32 }
		Right struct{ MidHz, HighHz float32 }
	}
	Mapper MapperConfig
}

// RumbleSnapshot holds the latest native motor requests at an audio hop.
// Invalid or stale input releases both envelopes through the same delay line.
type RumbleSnapshot struct {
	Left, Right     uint16
	Fresh, Checksum bool
}

// DecodeRumble scans a captured HID report for the two known native rumble
// layouts. ageUS is the difference between hop time and report time in
// microseconds. A recognized bad checksum replaces the previous snapshot.
func DecodeRumble(report []byte, ageUS int64) (RumbleSnapshot, bool) {
	for ; len(report) >= 13; report = report[1:] {
		if report[0] != 0x5a || report[1] != 0xa5 || report[2] != 0xfc {
			continue
		}
		offset := 4
		switch report[3] {
		case 0x0a:
		case 0x0b:
			if len(report) < 14 || report[4] != 0 {
				continue
			}
			offset++
		default:
			continue
		}
		var sum byte
		for _, b := range report[2 : offset+8] {
			sum += b
		}
		return (RumbleSnapshot{Left: uint16(report[offset]) * 257, Right: uint16(report[offset+1]) * 257,
			Fresh: true, Checksum: sum == report[offset+8]}).AtAge(ageUS), true
	}
	return RumbleSnapshot{}, false
}

// AtAge invalidates an expired or future snapshot at a hop boundary.
func (s RumbleSnapshot) AtAge(ageUS int64) RumbleSnapshot {
	s.Fresh = s.Fresh && ageUS >= 0 && ageUS <= 250000
	s.Checksum = s.Checksum && s.Fresh
	return s
}

type fusionSide struct {
	bands                           [2]carrierBand
	gamma                           [129]float32
	attack, release, outputGain     float32
	window, level, gain, supplement float32
}

// Fusion synthesizes stereo grip carriers from audio and a native rumble window.
type Fusion struct {
	sides                [2]fusionSide
	delay                []GripMotorFrame
	pos, carry           int
	mismatch, supplement float32
	started              bool
	last                 uint64
}

// NewFusion initializes the filter and oscillator state for one active preset.
func NewFusion(c FusionConfig) (*Fusion, error) {
	if !c.Enabled || len(c.Mapper.Bands) != 3 || !(c.WindowDelayMs >= 0 && c.WindowDelayMs <= 500) {
		return nil, fmt.Errorf("Fusion needs an enabled three-band preset and a delay in [0,500] ms")
	}
	for _, v := range []float32{c.OutputGainLeft, c.OutputGainRight, c.SupplementGain, c.MismatchRatio} {
		if !(v >= 0 && v <= 100) {
			return nil, fmt.Errorf("invalid Fusion gain or mismatch ratio")
		}
	}
	delay := min(int(c.WindowDelayMs*SampleRate/1000), SampleRate/2-1)
	f := &Fusion{delay: make([]GripMotorFrame, delay), mismatch: c.MismatchRatio, supplement: c.SupplementGain}
	w := c.Window
	hz := [2][2]float32{{c.Carriers.Left.LowHz, c.Carriers.Left.MidHz}, {c.Carriers.Right.MidHz, c.Carriers.Right.HighHz}}
	for i := range f.sides {
		side := &f.sides[i]
		attack, release, gamma := w.AttackLeftMs, w.ReleaseLeftMs, c.Target.Left.Gamma
		side.outputGain = c.OutputGainLeft
		if i == 1 {
			attack, release, gamma = w.AttackRightMs, w.ReleaseRightMs, c.Target.Right.Gamma
			side.outputGain = c.OutputGainRight
		}
		if !(attack > 0 && attack <= math.MaxFloat32 && release > 0 && release <= math.MaxFloat32 && gamma >= 0 && gamma <= math.MaxFloat32) {
			return nil, fmt.Errorf("invalid Fusion envelope on side %d", i)
		}
		side.attack, side.release = envelopeRate(attack), envelopeRate(release)
		for j := range side.gamma {
			side.gamma[j] = float32(math.Pow(float64(j)/128, float64(max(0.1, gamma))))
		}
		// Low and middle bands drive the left grip, middle and high the right.
		for j := range side.bands {
			b := c.Mapper.Bands[i+j]
			if !(b.LowHz > 0 && b.LowHz < b.HighHz && b.HighHz < SampleRate/2 && hz[i][j] > 0 && hz[i][j] < MotorSampleRate/2) ||
				!inRange(b.AttackMs, 0, math.MaxFloat32) || !inRange(b.ReleaseMs, 0, math.MaxFloat32) ||
				!inRange(b.GainDb, -math.MaxFloat32, math.MaxFloat32) || !inRange(b.ThresholdDb, -math.MaxFloat32, math.MaxFloat32) {
				return nil, fmt.Errorf("invalid Fusion band %d or carrier", i+j+1)
			}
			filter, err := bandpass(b.LowHz, b.HighHz)
			if err != nil {
				return nil, err
			}
			side.bands[j] = carrierBand{filter: filter, peakRelease: envelopeRate(4000 / max(1, float32(b.LowHz))),
				attack: envelopeRate(float32(b.AttackMs)), release: envelopeRate(float32(b.ReleaseMs)),
				threshold: float32(math.Pow(10, b.ThresholdDb/20)), gain: float32(math.Pow(10, max(-60, min(60, b.GainDb))/20)),
				phaseStep: hz[i][j] * tau32 / SampleRate}
		}
	}
	f.Reset()
	return f, nil
}

// Reset discards delayed rumble and restarts the filters, phases and motor clock.
func (f *Fusion) Reset() {
	clear(f.delay)
	f.pos, f.carry, f.started = 0, 0, false
	for i := range f.sides {
		s := &f.sides[i]
		s.window, s.level, s.gain, s.supplement = 0, 0, 1, 1
		for j := range s.bands {
			s.bands[j].reset()
		}
	}
}

func smoothFusion(value, target, up, down float32) float32 {
	if target > value {
		return value + up*(target-value)
	}
	return value + down*(target-value)
}

// Fixed native time constants in milliseconds, separate from the preset window.
var (
	levelAttack       = envelopeRate(4)
	levelRelease      = envelopeRate(80)
	gainUp            = envelopeRate(60)
	gainDown          = envelopeRate(5)
	supplementRelease = envelopeRate(25)
)

func (s *fusionSide) sample(input, rumble, mismatch, supplement float32) float32 {
	if math.IsNaN(float64(input)) || math.IsInf(float64(input), 0) {
		input = 0
	}
	releasing := rumble == 0 && s.window > 0.0001
	s.window = smoothFusion(s.window, rumble, s.attack, s.release)
	var target float32
	if s.window > 0.005 {
		x := min(s.window, 1) * 128
		k := min(int(x), 127)
		target = (s.gamma[k] + (x-float32(k))*(s.gamma[k+1]-s.gamma[k])) * s.outputGain
	}
	// Fusion reads the sine before advancing the phase, including during silence.
	var texture, carrier float32
	for j := range s.bands {
		b := &s.bands[j]
		wave := float32(math.Sin(float64(b.phase)))
		texture += b.amplitude(input) * wave
		carrier += wave
		b.phase += b.phaseStep
		if b.phase >= tau32 {
			b.phase -= tau32
		}
	}
	// Track the rectified texture, then adjust its gain toward the rumble
	// target. The supplement fills any remaining shortfall during attack.
	s.level = smoothFusion(s.level, max(texture, -texture), levelAttack, levelRelease)
	var wanted float32
	if target > 0.0001 {
		wanted = min(target/max(s.level, 0.0001), max(1, 3*mismatch))
	}
	s.gain = smoothFusion(s.gain, wanted, gainUp, gainDown)
	if releasing {
		s.supplement += supplementRelease * (0 - s.supplement)
	} else {
		s.supplement = 1
	}
	if target <= 0.0001 {
		return 0
	}
	missing := max(0, target/max(1, mismatch)-s.level*s.gain)
	return texture*s.gain + missing*supplement*(carrier*0.5)*s.supplement
}

// ProcessMotor consumes the same stereo PCM as the HPSS input after any gain
// ramp. It returns the current hop's Fusion samples and end-of-hop activity.
func (f *Fusion) ProcessMotor(seq uint64, input *[2]Hop, report RumbleSnapshot) (GripMotorBlock, bool) {
	return f.process(seq, input, report, nil, nil)
}

func (f *Fusion) process(seq uint64, input *[2]Hop, report RumbleSnapshot, carriers, windows *[2]Hop) (GripMotorBlock, bool) {
	if f.started && seq != f.last+1 {
		f.Reset()
	}
	f.last, f.started = seq, true
	block := GripMotorBlock{SourceSeq: seq, Valid: true}
	var levels GripMotorFrame
	if report.Fresh && report.Checksum {
		levels = GripMotorFrame{float32(report.Left) / 65535, float32(report.Right) / 65535}
	}
	for i := range HopSize {
		delayed := levels
		if len(f.delay) > 0 {
			delayed, f.delay[f.pos] = f.delay[f.pos], levels
			f.pos++
			if f.pos == len(f.delay) {
				f.pos = 0
			}
		}
		l := f.sides[0].sample(float32(input[0][i]), delayed.Left, f.mismatch, f.supplement)
		r := f.sides[1].sample(float32(input[1][i]), delayed.Right, f.mismatch, f.supplement)
		if carriers != nil {
			carriers[0][i], carriers[1][i] = float64(l), float64(r)
		}
		if windows != nil {
			windows[0][i], windows[1][i] = float64(f.sides[0].window), float64(f.sides[1].window)
		}
		f.carry++
		if f.carry == audioFramesPerMotorFrame {
			block.Samples[block.Count] = GripMotorFrame{l, r}
			block.Count++
			f.carry = 0
		}
	}
	return block, max(f.sides[0].window, f.sides[1].window) > 0.0001
}

// FusionHandover gates the audio-only sources before mixing. Its countdowns
// are independent of the router's later grip activity release.
type FusionHandover struct {
	triggerTicks, gripTicks int
	triggerLeft, gripLeft   int
}

// NewFusionHandover converts milliseconds to whole 1 kHz ticks.
func NewFusionHandover(triggerMs, gripMs float32) (*FusionHandover, error) {
	if !(triggerMs >= 0 && triggerMs <= 1000 && gripMs >= 0 && gripMs <= 1000) {
		return nil, fmt.Errorf("invalid Fusion handover duration")
	}
	return &FusionHandover{triggerTicks: int(triggerMs), gripTicks: int(gripMs)}, nil
}

func (h *FusionHandover) Reset() { h.triggerLeft, h.gripLeft = 0, 0 }

// Apply mutes the active pair for the whole block and then for the configured
// number of motor ticks. Each pair's active flag includes its Fusion enable.
func (h *FusionHandover) Apply(trigger []float32, grips *GripMotorBlock, triggerActive, gripActive bool) {
	h.applyTrigger(trigger, triggerActive)
	if gripActive {
		clear(grips.Samples[:grips.Count])
		h.gripLeft = h.gripTicks
	} else {
		n := min(h.gripLeft, grips.Count)
		clear(grips.Samples[:n])
		h.gripLeft -= n
	}
}

func (h *FusionHandover) applyTrigger(trigger []float32, triggerActive bool) {
	if triggerActive {
		clear(trigger)
		h.triggerLeft = h.triggerTicks
	} else {
		n := min(h.triggerLeft, len(trigger))
		clear(trigger[:n])
		h.triggerLeft -= n
	}
}

// FusionGrip processes both sources on one timeline. Its output precedes the
// Composer limiter. Pass the returned activity to MotorControls.FusionActive.
type FusionGrip struct {
	audio                 *StereoGrip
	fusion, triggerFusion *Fusion
	gain                  *autoGain
	handover              *FusionHandover
	audioGain, fusionGain float32
}

// NewFusionGrip creates a grip mix with both sources enabled.
// The shared gain ramp precedes both the HPSS and Fusion branches.
func NewFusionGrip(profile GripProfile, preset FusionConfig, audioGain, fusionGain, handoverMs float32) (*FusionGrip, error) {
	return NewMotorMix(MotorMix{
		Grip: &profile, AutoGain: profile.AutoGain, GripFusion: &preset, TriggerFusion: &preset,
		AudioGain: audioGain, FusionGain: fusionGain, HandoverMs: handoverMs,
	})
}

// NewTriggerOnlyFusion keeps both native rumble sources for the trigger mix
// without constructing either linear grip channel. Pass a trigger to ProcessMotors.
func NewTriggerOnlyFusion(gain *AutoGainConfig, preset FusionConfig) (*FusionGrip, error) {
	return NewMotorMix(MotorMix{AutoGain: gain, TriggerFusion: &preset})
}

// MotorMix selects each source independently. A nil preset disables the source.
// Point both Fusion fields at the same preset to share its clock and DSP.
// AutoGain is applied once to all enabled paths, including trigger-only sessions.
type MotorMix struct {
	Grip                              *GripProfile
	AutoGain                          *AutoGainConfig
	GripFusion, TriggerFusion         *FusionConfig
	AudioGain, FusionGain, HandoverMs float32
}

func NewMotorMix(m MotorMix) (*FusionGrip, error) {
	if !(m.AudioGain >= 0 && m.AudioGain <= math.MaxFloat32 && m.FusionGain >= 0 && m.FusionGain <= math.MaxFloat32) {
		return nil, fmt.Errorf("invalid grip mix gain")
	}
	handover, err := NewFusionHandover(0, m.HandoverMs)
	if err != nil {
		return nil, err
	}
	g := &FusionGrip{handover: handover, audioGain: m.AudioGain, fusionGain: m.FusionGain}
	if m.AutoGain != nil {
		g.gain, err = newAutoGain(*m.AutoGain)
		if err != nil {
			return nil, err
		}
	}
	if m.Grip != nil {
		profile := *m.Grip
		profile.AutoGain = nil
		g.audio, err = NewStereoGrip(profile)
		if err != nil {
			return nil, err
		}
	}
	if m.GripFusion != nil {
		g.fusion, err = NewFusion(*m.GripFusion)
		if err != nil {
			return nil, err
		}
	}
	if m.TriggerFusion == m.GripFusion {
		g.triggerFusion = g.fusion
	} else if m.TriggerFusion != nil {
		g.triggerFusion, err = NewFusion(*m.TriggerFusion)
		if err != nil {
			return nil, err
		}
	}
	return g, nil
}

// AutoGainDB reports the shared input ramp before the two branches.
func (g *FusionGrip) AutoGainDB() (float32, bool) {
	if g.gain == nil || g.gain.count == 0 {
		return 0, false
	}
	return g.gain.lastGain, true
}

func (g *FusionGrip) Reset() {
	if g.audio != nil {
		g.audio.Reset()
	}
	if g.fusion != nil {
		g.fusion.Reset()
	}
	if g.triggerFusion != nil && g.triggerFusion != g.fusion {
		g.triggerFusion.Reset()
	}
	g.handover.Reset()
	if g.gain != nil {
		g.gain.reset()
	}
}

// ProcessMotor advances both branches from one hop and returns the mixed
// grip samples and the Fusion activity flag for the downstream router.
func (g *FusionGrip) ProcessMotor(seq uint64, input *[2]Hop, report RumbleSnapshot) (GripMotorBlock, bool) {
	grips, _, active := g.ProcessMotors(seq, input, report, nil)
	return grips, active
}

// ProcessMotors runs both mixes with one input level estimate.
// Reset the optional trigger alongside the grips on an explicit source change.
func (g *FusionGrip) ProcessMotors(seq uint64, input *[2]Hop, report RumbleSnapshot, trigger *FusionTrigger) (GripMotorBlock, TriggerMotorBlock, bool) {
	return g.ProcessMotorsWithVoice(seq, input, report, trigger, VoiceGains{1, 1})
}

// ProcessMotorsWithVoice leaves the rumble-driven Fusion branch at full gain.
func (g *FusionGrip) ProcessMotorsWithVoice(seq uint64, input *[2]Hop, report RumbleSnapshot, trigger *FusionTrigger, voice VoiceGains) (GripMotorBlock, TriggerMotorBlock, bool) {
	if g.fusion != nil && g.fusion.started && seq != g.fusion.last+1 {
		g.handover.Reset()
	}
	if trigger != nil && trigger.audio == nil && g.triggerFusion != nil && g.triggerFusion.started && seq != g.triggerFusion.last+1 {
		// With no HPSS channel there is no audio clock to reset the limiter.
		trigger.resetMotor()
	}
	var mono Hop
	var triggerMono *Hop
	if trigger != nil && trigger.audio != nil {
		triggerMono = &mono
	}
	var normalized [2]Hop
	if g.gain != nil {
		g.gain.process(seq, input, &normalized, triggerMono)
		input = &normalized
	} else if triggerMono != nil {
		mono = stereoMono(input)
	}
	fusion := GripMotorBlock{SourceSeq: seq}
	var active bool
	if g.fusion != nil {
		fusion, active = g.fusion.ProcessMotor(seq, input, report)
	}
	var t TriggerMotorBlock
	if trigger != nil {
		tf, ta := fusion, active
		if g.triggerFusion != g.fusion {
			tf, ta = GripMotorBlock{}, false
			if g.triggerFusion != nil {
				tf, ta = g.triggerFusion.ProcessMotor(seq, input, report)
			}
		}
		t = trigger.processMotor(seq, triggerMono, tf, ta, voice.Trigger)
	}
	if g.audio == nil && g.fusion == nil {
		return GripMotorBlock{SourceSeq: seq, Count: t.Count, Valid: t.Valid}, t, false
	}
	var audio GripMotorBlock
	if g.audio != nil {
		// The live engine adds 3 dB to grip audio before motor-rate mixing.
		// Fusion rumble has its own gain and bypasses this stage.
		const gripBoost float32 = 1.4125376 // powf(10, 0.15)
		audio = g.audio.ProcessMotorWithGain(seq, input, voice.Grip)
		for i := range audio.Count {
			audio.Samples[i].Left *= gripBoost
			audio.Samples[i].Right *= gripBoost
		}
		g.handover.Apply(nil, &audio, false, active)
	}
	return MixGripSources(audio, fusion, g.audioGain, g.fusionGain), t, active
}
