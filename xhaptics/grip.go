// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package xhaptics

// GripProfile holds the two DSP objects in a stereo grip HPSS preset.
type GripProfile struct {
	HPSS   HPSSConfig
	Mapper MapperConfig
}

type gripChannel struct {
	stft      *STFT
	separator *HPSS
	mapper    *Mapper
}

// StereoGrip turns two 48 kHz audio channels into unquantized 48 kHz grip
// carriers. Each side has its own spectral history, envelopes and oscillator.
type StereoGrip struct {
	channels [2]gripChannel
}

func NewStereoGrip(profile GripProfile) (*StereoGrip, error) {
	g := new(StereoGrip)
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

// Reset restarts the stream even if the new source continues the sequence.
func (g *StereoGrip) Reset() {
	for _, ch := range g.channels {
		ch.stft.Reset()
		ch.separator.Reset()
		ch.mapper.Reset()
	}
}

// Process fills one stereo hop. Sequence gaps restart all three stages.
func (g *StereoGrip) Process(seq uint64, input, output *[2]Hop) {
	var bins Spectrum
	var separated, unused Hop
	for side, ch := range g.channels {
		if !ch.stft.Analyze(seq, &input[side], &bins) {
			ch.mapper.Reset()
		}
		ch.separator.Process(seq, &bins)
		ch.stft.Synthesize(&bins, &separated)
		if side == 0 {
			ch.mapper.Process(&separated, &output[side], &unused)
		} else {
			ch.mapper.Process(&separated, &unused, &output[side])
		}
	}
}
