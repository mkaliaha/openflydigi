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

type hpssChannel struct {
	stft      *STFT
	separator *HPSS
	mapper    *Mapper
}

func newHPSSChannel(h HPSSConfig, m MapperConfig) (hpssChannel, error) {
	sep, err := NewHPSS(h)
	if err != nil {
		return hpssChannel{}, err
	}
	mapper, err := NewMapper(m)
	if err != nil {
		return hpssChannel{}, err
	}
	return hpssChannel{NewSTFT(), sep, mapper}, nil
}

func (ch *hpssChannel) reset() {
	ch.stft.Reset()
	ch.separator.Reset()
	ch.mapper.Reset()
}

func (ch *hpssChannel) process(seq uint64, input, left, right *Hop) bool {
	var bins Spectrum
	var separated Hop
	continuous := ch.stft.Analyze(seq, input, &bins)
	if !continuous {
		ch.mapper.Reset()
	}
	ch.separator.Process(seq, &bins)
	ch.stft.Synthesize(&bins, &separated)
	ch.mapper.Process(&separated, left, right)
	return continuous
}

// StereoGrip turns 48 kHz stereo audio into full-rate carriers or 1 kHz grip
// samples. Each side has its own spectral history, envelopes and oscillators.
type StereoGrip struct {
	channels   [2]hpssChannel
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
		ch, err := newHPSSChannel(profile.HPSS, profile.Mapper)
		if err != nil {
			return nil, err
		}
		g.channels[i] = ch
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
	for i := range g.channels {
		g.channels[i].reset()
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
	return g.ProcessMotorWithGain(seq, input, 1)
}

// ProcessMotorWithGain applies voice attenuation to the selected carrier samples.
func (g *StereoGrip) ProcessMotorWithGain(seq uint64, input *[2]Hop, gain float32) GripMotorBlock {
	var carriers [2]Hop
	first, valid := g.processCarriers(seq, input, &carriers)
	block := GripMotorBlock{Valid: valid}
	if valid {
		block.SourceSeq = seq - 1 // overlap-add reconstructs the preceding hop
	}
	for i := first; i < HopSize; i += audioFramesPerMotorFrame {
		block.Samples[block.Count] = GripMotorFrame{Left: float32(carriers[0][i]) * gain, Right: float32(carriers[1][i]) * gain}
		block.Count++
	}
	return block
}

// processCarriers also advances the motor clock and returns the first index
// due in this hop, even when the caller only consumes full-rate carriers.
func (g *StereoGrip) processCarriers(seq uint64, input, output *[2]Hop) (int, bool) {
	var normalized [2]Hop
	if g.gain != nil {
		g.gain.process(seq, input, &normalized, nil)
		input = &normalized
	}
	var unused Hop
	left := g.channels[0].process(seq, &input[0], &output[0], &unused)
	right := g.channels[1].process(seq, &input[1], &unused, &output[1])
	continuous := left && right
	if !continuous {
		g.motorCarry = 0
	}
	first := audioFramesPerMotorFrame - 1 - g.motorCarry
	g.motorCarry = (g.motorCarry + HopSize) % audioFramesPerMotorFrame
	return first, continuous
}
