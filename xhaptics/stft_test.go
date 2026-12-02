// SPDX-FileCopyrightText: 2026 Mikalai Kaliaha
// SPDX-License-Identifier: MIT

package xhaptics

import (
	"encoding/json"
	"math"
	"math/cmplx"
	"os"
	"testing"
)

func TestReconstructionAndDiscontinuities(t *testing.T) {
	stft := NewSTFT()
	var previous, input, output Hop
	var bins Spectrum
	for step, seq := range []uint64{1, 2, 3, 8, 9} {
		for i := range input {
			input[i] = math.Sin(float64(step*HopSize+i) / 7)
		}
		wantOverlap := step != 0 && seq != 8
		if got := stft.Analyze(seq, &input, &bins); got != wantOverlap {
			t.Fatalf("sequence %d: overlap = %v, want %v", seq, got, wantOverlap)
		}
		stft.Synthesize(&bins, &output)
		for i, sample := range output {
			want := 0.0
			if wantOverlap {
				want = previous[i]
			}
			if !(math.Abs(sample-want) <= 1e-12) {
				t.Fatalf("sequence %d, sample %d: got %g, want %g", seq, i, sample, want)
			}
		}
		previous = input
	}
}

// tools/check-xhaptics-stft generates these observations in a temporary file.
func TestFlydigiReference(t *testing.T) {
	path := os.Getenv("XHAPTICS_STFT_REFERENCE")
	if path == "" {
		t.Skip("run tools/check-xhaptics-stft to compare with the Flydigi engine")
	}
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	var frames []struct {
		Seq     uint64
		Samples Hop
		Valid   bool
		Bins    [len(Spectrum{})][2]float64
		Mask    bool
		Output  Hop
	}
	if err := json.Unmarshal(data, &frames); err != nil {
		t.Fatal(err)
	}
	if len(frames) == 0 {
		t.Fatal("reference contains no hops")
	}
	stft := NewSTFT()
	var bins Spectrum
	var output Hop
	var worstBin, worstSample float64
	for index, frame := range frames {
		if stft.Analyze(frame.Seq, &frame.Samples, &bins) != frame.Valid {
			t.Fatalf("hop %d: overlap validity differs", index+1)
		}
		for i, want := range frame.Bins {
			delta := cmplx.Abs(bins[i] - complex(want[0], want[1]))
			if !(delta <= 0.002) {
				t.Fatalf("hop %d, bin %d: error %g", index+1, i, delta)
			}
			worstBin = math.Max(worstBin, delta)
			if frame.Mask && i%3 == 0 {
				bins[i] = 0
			}
		}
		stft.Synthesize(&bins, &output)
		for i, want := range frame.Output {
			delta := math.Abs(output[i] - want)
			if !(delta <= 2e-5) {
				t.Fatalf("hop %d, sample %d: error %g", index+1, i, delta)
			}
			worstSample = math.Max(worstSample, delta)
		}
	}
	t.Logf("%d hops, max complex-bin error %.6g, max PCM error %.6g", len(frames), worstBin, worstSample)
}

func BenchmarkStereoSTFT(b *testing.B) {
	channels := [2]*STFT{NewSTFT(), NewSTFT()}
	var input, output Hop
	var bins Spectrum
	for i := range input {
		input[i] = math.Sin(float64(i) / 7)
	}
	b.ReportAllocs()
	var seq uint64
	for b.Loop() {
		for _, channel := range channels {
			channel.Analyze(seq, &input, &bins)
			channel.Synthesize(&bins, &output)
		}
		seq++
	}
}
