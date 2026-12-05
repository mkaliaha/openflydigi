// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package xhaptics

const (
	MotorSampleRate          = 1000
	audioFramesPerMotorFrame = SampleRate / MotorSampleRate
)

// GripMotorFrame holds one pair of unquantized grip samples at 1 kHz.
type GripMotorFrame struct {
	Left, Right float32
}

// GripMotorBlock contains Samples[:Count] and the source's sequence and
// validity metadata. ProcessMotor marks startup and gaps invalid. On the
// mixed path, MixGripSources marks any nonempty output valid.
type GripMotorBlock struct {
	SourceSeq uint64
	Valid     bool
	Count     int
	Samples   [(HopSize + audioFramesPerMotorFrame - 1) / audioFramesPerMotorFrame]GripMotorFrame
}

// GripProfile combines a stereo grip HPSS preset with optional input normalization.
type GripProfile struct {
	HPSS     HPSSConfig
	Mapper   MapperConfig
	AutoGain *AutoGainConfig `json:"-"`
}

type gripChannel struct {
	stft      *STFT
	separator *HPSS
	mapper    *Mapper
}

// StereoGrip turns 48 kHz stereo audio into full-rate carriers or 1 kHz grip
// samples. Each side has its own spectral history, envelopes and oscillators.
type StereoGrip struct {
	channels   [2]gripChannel
	gain       *autoGain
	motorCarry int // audio frames already consumed in the current group of 48
}

func NewStereoGrip(profile GripProfile) (*StereoGrip, error) {
	g := new(StereoGrip)
	if profile.AutoGain != nil {
		gain, err := newAutoGain(*profile.AutoGain)
		if err != nil {
			return nil, err
		}
		g.gain = gain
	}
	for i := range g.channels {
		s, err := NewHPSS(profile.HPSS)
		if err != nil {
			return nil, err
		}
		m, err := NewMapper(profile.Mapper)
		if err != nil {
			return nil, err
		}
		g.channels[i] = gripChannel{stft: NewSTFT(), separator: s, mapper: m}
	}
	return g, nil
}

// AutoGainDB reports the last stereo ramp endpoint, or false when disabled
// or before the first hop of the stream.
func (g *StereoGrip) AutoGainDB() (float32, bool) {
	if g.gain == nil || g.gain.count == 0 {
		return 0, false
	}
	return g.gain.lastGain, true
}

// Reset restarts the stream even if the new source continues the sequence.
func (g *StereoGrip) Reset() {
	g.motorCarry = 0
	if g.gain != nil {
		g.gain.reset()
	}
	for _, ch := range g.channels {
		ch.stft.Reset()
		ch.separator.Reset()
		ch.mapper.Reset()
	}
}

// Process fills one stereo hop. Sequence gaps restart the per-channel stages.
func (g *StereoGrip) Process(seq uint64, input, output *[2]Hop) {
	g.processCarriers(seq, input, output)
}

// ProcessMotor consumes one audio hop and returns its motor-rate grip output.
// Each 1 kHz frame takes the final sample of a 48-frame group on both sides.
// Process and ProcessMotor share one timeline. Call one of them per input hop.
func (g *StereoGrip) ProcessMotor(seq uint64, input *[2]Hop) GripMotorBlock {
	var carriers [2]Hop
	first, valid := g.processCarriers(seq, input, &carriers)
	block := GripMotorBlock{Valid: valid}
	if valid {
		block.SourceSeq = seq - 1 // overlap-add reconstructs the preceding hop
	}
	for i := first; i < HopSize; i += audioFramesPerMotorFrame {
		block.Samples[block.Count] = GripMotorFrame{Left: float32(carriers[0][i]), Right: float32(carriers[1][i])}
		block.Count++
	}
	return block
}

// processCarriers also advances the motor clock and returns the first index
// due in this hop, even when the caller only consumes full-rate carriers.
func (g *StereoGrip) processCarriers(seq uint64, input, output *[2]Hop) (int, bool) {
	var normalized [2]Hop
	if g.gain != nil {
		g.gain.process(seq, input, &normalized)
		input = &normalized
	}
	var bins Spectrum
	var separated, unused Hop
	continuous := true
	for side, ch := range g.channels {
		if !ch.stft.Analyze(seq, &input[side], &bins) {
			ch.mapper.Reset()
			g.motorCarry = 0
			continuous = false
		}
		ch.separator.Process(seq, &bins)
		ch.stft.Synthesize(&bins, &separated)
		if side == 0 {
			ch.mapper.Process(&separated, &output[side], &unused)
		} else {
			ch.mapper.Process(&separated, &unused, &output[side])
		}
	}
	first := audioFramesPerMotorFrame - 1 - g.motorCarry
	g.motorCarry = (g.motorCarry + HopSize) % audioFramesPerMotorFrame
	return first, continuous
}
