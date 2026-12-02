// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

// Package xhaptics processes game audio for Flydigi haptic actuators.
package xhaptics

import (
	"math"

	"gonum.org/v1/gonum/dsp/fourier"
)

const (
	SampleRate = 48000
	HopSize    = 512
	WindowSize = 2 * HopSize
)

type Hop [HopSize]float64
type Spectrum [WindowSize/2 + 1]complex128

// STFT analyzes one channel at a time. Use one instance per audio channel.
type STFT struct {
	fft        *fourier.FFT
	window     [WindowSize]float64
	frame      [WindowSize]float64
	previous   Hop
	tail       Hop
	gain       Hop
	lastSeq    uint64
	started    bool
	continuous bool
}

func NewSTFT() *STFT {
	s := &STFT{fft: fourier.NewFFT(WindowSize)}
	for i := range s.window {
		angle := 2 * math.Pi * float64(i) / (WindowSize - 1)
		s.window[i] = 0.5 - 0.5*math.Cos(angle)
	}
	for i := range s.gain {
		a, b := s.window[i], s.window[i+HopSize]
		// Gonum's inverse is unscaled. Normalize both the FFT and window overlap.
		s.gain[i] = 1 / (WindowSize * (a*a + b*b))
	}
	return s
}

// Reset drops both sides of the overlap, for example when switching games.
func (s *STFT) Reset() {
	clear(s.previous[:])
	clear(s.tail[:])
	s.started = false
	s.continuous = false
}

// Analyze fills bins with the spectrum of the previous and current hops.
// The return value reports whether the previous half contains real input.
func (s *STFT) Analyze(seq uint64, input *Hop, bins *Spectrum) bool {
	if s.started && seq != s.lastSeq+1 {
		s.Reset()
	}
	for i, sample := range input {
		s.frame[i] = s.previous[i] * s.window[i]
		s.frame[i+HopSize] = sample * s.window[i+HopSize]
	}
	s.fft.Coefficients(bins[:], s.frame[:])
	s.previous = *input
	s.continuous = s.started
	s.started = true
	s.lastSeq = seq
	return s.continuous
}

// Synthesize follows each Analyze call in a reconstruction stream. The caller
// may mask bins between the two calls. Output is delayed by one hop.
func (s *STFT) Synthesize(bins *Spectrum, output *Hop) {
	s.fft.Sequence(s.frame[:], bins[:])
	for i := range output {
		head := s.frame[i] * s.window[i]
		output[i] = (s.tail[i] + head) * s.gain[i]
		s.tail[i] = s.frame[i+HopSize] * s.window[i+HopSize]
	}
	if !s.continuous {
		clear(output[:])
	}
}
